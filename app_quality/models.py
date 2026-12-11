from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class StandardType(models.TextChoices):
    INTERNAL = 'INTERNAL', '内部标准'
    CUSTOMER = 'CUSTOMER', '客户标准'


class VersionStatus(models.TextChoices):
    DRAFT = 'DRAFT', '草稿'
    PENDING = 'PENDING', '审批中'
    CURRENT = 'CURRENT', '现行'
    SUPERSEDED = 'SUPERSEDED', '已替代'
    REJECTED = 'REJECTED', '已驳回'


class FieldDataType(models.TextChoices):
    NUMBER = 'NUMBER', '数值'
    TEXT = 'TEXT', '文本'
    SELECT = 'SELECT', '选择'


class FieldAppliesTo(models.TextChoices):
    BOTH = 'BOTH', '内部和客户'
    INTERNAL = 'INTERNAL', '仅内部标准'
    CUSTOMER = 'CUSTOMER', '仅客户标准'


class QualityConfig(models.Model):
    """质量标准模块配置。只保留一行，审批流程在 Admin 里指定。"""

    approval_workflow = models.ForeignKey('app_workflow.WorkflowDefinition', on_delete=models.SET_NULL, null=True, blank=True, related_name='quality_configs', verbose_name="标准变更审批流程")

    class Meta:
        verbose_name = "质量标准配置"
        verbose_name_plural = verbose_name

    def __str__(self):
        return "质量标准配置"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class QualityStandard(models.Model):
    """一份标准的身份。指标和补充字段都在版本上，不在这里。"""

    material = models.ForeignKey('app_material.MaterialLibrary', on_delete=models.PROTECT, related_name='quality_standards', verbose_name="成品")
    standard_type = models.CharField("标准类型", max_length=20, choices=StandardType.choices)
    customer = models.ForeignKey('app_repository.Customer', on_delete=models.PROTECT, null=True, blank=True, related_name='quality_standards', verbose_name="客户")
    current_version = models.ForeignKey('QualityStandardVersion', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name="现行版本")
    workflow_instance = models.ForeignKey('app_workflow.WorkflowInstance', on_delete=models.SET_NULL, null=True, blank=True, related_name='quality_standards', verbose_name="进行中的审批")
    identity_key = models.CharField("身份键", max_length=40, unique=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='created_quality_standards', verbose_name="创建人")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "成品质量标准"
        verbose_name_plural = verbose_name
        ordering = ['-updated_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(standard_type=StandardType.INTERNAL, customer__isnull=True) | Q(standard_type=StandardType.CUSTOMER, customer__isnull=False),
                name='quality_standard_customer_matches_type',
            ),
        ]
        indexes = [
            models.Index(fields=['-updated_at']),
            models.Index(fields=['standard_type']),
        ]

    def __str__(self):
        label = self.material.grade_name
        if self.standard_type == StandardType.CUSTOMER and self.customer_id:
            return f'{label} / {self.customer}'
        return f'{label} / 内部标准'

    def clean(self):
        if self.standard_type == StandardType.INTERNAL and self.customer_id:
            raise ValidationError({'customer': '内部标准不能指定客户。'})
        if self.standard_type == StandardType.CUSTOMER and not self.customer_id:
            raise ValidationError({'customer': '客户标准必须指定客户。'})

    def save(self, *args, **kwargs):
        # MySQL 不支持带条件的唯一约束，用身份键保证一份成品只有一条内部标准、每个客户一条。
        if self.standard_type == StandardType.INTERNAL:
            self.identity_key = f'I:{self.material_id}'
        else:
            self.identity_key = f'C:{self.material_id}:{self.customer_id or 0}'
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | {'identity_key'}
        super().save(*args, **kwargs)

    @property
    def is_locked(self):
        return bool(self.workflow_instance_id)

    @property
    def approval_label(self):
        if self.is_locked:
            return '审批中'
        if self.current_version_id:
            return f'现行 V{self.current_version.version_no}'
        return '未生效'

    @property
    def approval_css_class(self):
        if self.is_locked:
            return 'bg-yellow'
        if self.current_version_id:
            return 'bg-green'
        return 'bg-secondary'


class QualityStandardVersion(models.Model):
    standard = models.ForeignKey(QualityStandard, on_delete=models.CASCADE, related_name='versions', verbose_name="所属标准")
    version_no = models.PositiveIntegerField("版本号")
    status = models.CharField("状态", max_length=20, choices=VersionStatus.choices, default=VersionStatus.DRAFT)
    change_reason = models.TextField("变更原因", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='quality_standard_versions', verbose_name="创建人")
    workflow_instance = models.ForeignKey('app_workflow.WorkflowInstance', on_delete=models.SET_NULL, null=True, blank=True, related_name='quality_standard_versions', verbose_name="审批流程")
    open_key = models.PositiveBigIntegerField("未完结键", null=True, blank=True, unique=True, editable=False)
    current_key = models.PositiveBigIntegerField("现行键", null=True, blank=True, unique=True, editable=False)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "质量标准版本"
        verbose_name_plural = verbose_name
        ordering = ['-version_no']
        constraints = [
            models.UniqueConstraint(fields=['standard', 'version_no'], name='uniq_quality_version_no'),
        ]

    def __str__(self):
        return f'{self.standard} V{self.version_no}'

    def save(self, *args, **kwargs):
        # 草稿和审批中占一个键，现行版另占一个键。MySQL 允许多个 NULL，已结束的版本不占键。
        self.open_key = self.standard_id if self.status in (VersionStatus.DRAFT, VersionStatus.PENDING) else None
        self.current_key = self.standard_id if self.status == VersionStatus.CURRENT else None
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | {'open_key', 'current_key'}
        super().save(*args, **kwargs)

    @property
    def status_css_class(self):
        return {
            VersionStatus.DRAFT: 'bg-secondary',
            VersionStatus.PENDING: 'bg-yellow',
            VersionStatus.CURRENT: 'bg-green',
            VersionStatus.SUPERSEDED: 'bg-blue',
            VersionStatus.REJECTED: 'bg-red',
        }.get(self.status, 'bg-secondary')

    def grouped_items(self):
        """按测试项分类分组，供详情页展示。"""
        grouped = {}
        order = []
        items = self.items.select_related('test_config', 'test_config__category').order_by(
            'test_config__category__order', 'test_config__order')
        for item in items:
            category_name = item.test_config.category.name
            if category_name not in grouped:
                grouped[category_name] = []
                order.append(category_name)
            grouped[category_name].append(item)
        return [{'category_name': name, 'items': grouped[name]} for name in order]


class QualityStandardItem(models.Model):
    """某一版上的一条控制指标。只存控制值，测试项定义仍在材料库。"""

    version = models.ForeignKey(QualityStandardVersion, on_delete=models.CASCADE, related_name='items', verbose_name="版本")
    test_config = models.ForeignKey('app_material.TestConfig', on_delete=models.PROTECT, related_name='quality_standard_items', verbose_name="测试项目")
    target_value = models.DecimalField("目标值", max_digits=10, decimal_places=3, null=True, blank=True)
    min_value = models.DecimalField("下限", max_digits=10, decimal_places=3, null=True, blank=True)
    max_value = models.DecimalField("上限", max_digits=10, decimal_places=3, null=True, blank=True)
    target_value_text = models.CharField("目标值(文本)", max_length=50, blank=True)
    min_value_text = models.CharField("下限(文本)", max_length=50, blank=True)
    max_value_text = models.CharField("上限(文本)", max_length=50, blank=True)
    remark = models.CharField("备注", max_length=50, blank=True)

    class Meta:
        verbose_name = "质量标准指标"
        verbose_name_plural = verbose_name
        constraints = [
            models.UniqueConstraint(fields=['version', 'test_config'], name='uniq_quality_item_config'),
        ]
        ordering = ['test_config__category__order', 'test_config__order']

    def __str__(self):
        return f'{self.test_config}'

    def _show(self, number, text):
        if self.test_config.data_type == 'NUMBER':
            return '' if number is None else number
        return text

    @property
    def display_target(self):
        return self._show(self.target_value, self.target_value_text)

    @property
    def display_min(self):
        return self._show(self.min_value, self.min_value_text)

    @property
    def display_max(self):
        return self._show(self.max_value, self.max_value_text)


class QualityFieldDefinition(models.Model):
    """补充字段目录。值在版本上，目录本身不进版本。"""

    name = models.CharField("字段名称", max_length=50)
    code = models.CharField("字段编码", max_length=40, unique=True, help_text="小写字母开头，只含小写字母、数字和下划线。被版本引用后不可改。")
    data_type = models.CharField("数据类型", max_length=20, choices=FieldDataType.choices, default=FieldDataType.TEXT)
    options = models.TextField("选项", blank=True, help_text="选择类型用，英文逗号分隔。")
    unit = models.CharField("单位", max_length=20, blank=True)
    order = models.PositiveIntegerField("排序", default=0)
    is_required = models.BooleanField("提交时必填", default=False)
    is_active = models.BooleanField("启用", default=True)
    applies_to = models.CharField("适用范围", max_length=20, choices=FieldAppliesTo.choices, default=FieldAppliesTo.BOTH)

    class Meta:
        verbose_name = "标准补充字段"
        verbose_name_plural = verbose_name
        ordering = ['order', 'pk']

    def __str__(self):
        return self.name

    def get_options_list(self):
        if not self.options:
            return []
        return [opt.strip() for opt in self.options.split(',') if opt.strip()]

    @property
    def is_referenced(self):
        return self.values.exists()


class QualityStandardFieldValue(models.Model):
    version = models.ForeignKey(QualityStandardVersion, on_delete=models.CASCADE, related_name='field_values', verbose_name="版本")
    field = models.ForeignKey(QualityFieldDefinition, on_delete=models.PROTECT, related_name='values', verbose_name="字段")
    value_number = models.DecimalField("数值", max_digits=10, decimal_places=3, null=True, blank=True)
    value_text = models.CharField("文本值", max_length=200, blank=True)

    class Meta:
        verbose_name = "标准补充字段值"
        verbose_name_plural = verbose_name
        constraints = [
            models.UniqueConstraint(fields=['version', 'field'], name='uniq_quality_field_value'),
        ]
        ordering = ['field__order', 'field__pk']

    def __str__(self):
        return f'{self.field.name}'

    @property
    def display_value(self):
        if self.field.data_type == FieldDataType.NUMBER:
            return '' if self.value_number is None else self.value_number
        return self.value_text
