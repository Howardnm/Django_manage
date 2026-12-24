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


class ReleaseType(models.TextChoices):
    FORMAL = 'FORMAL', '正式'
    TEMPORARY = 'TEMPORARY', '临时'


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
    """一份标准的身份。产品标准字段和指标都在版本上，不在这里。"""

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
                condition=Q(standard_type=StandardType.INTERNAL) | Q(standard_type=StandardType.CUSTOMER, customer__isnull=False),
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
        if self.customer_id:
            return f'{label} / 内部标准 / {self.customer}'
        return f'{label} / 内部标准'

    def clean(self):
        if self.standard_type == StandardType.CUSTOMER and not self.customer_id:
            raise ValidationError({'customer': '客户标准必须指定客户。'})

    def save(self, *args, **kwargs):
        # MySQL 不支持带条件的唯一约束。不带客户的内部标准一份成品一条；带客户的按客户分开。
        prefix = 'I' if self.standard_type == StandardType.INTERNAL else 'C'
        if self.standard_type == StandardType.INTERNAL and not self.customer_id:
            self.identity_key = f'{prefix}:{self.material_id}'
        else:
            self.identity_key = f'{prefix}:{self.material_id}:{self.customer_id or 0}'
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

    @property
    def list_status_label(self):
        """列表徽章。锁定优先，不带版本号。"""
        if self.is_locked:
            return '审批中'
        if self.current_version_id:
            return '现行'
        return '未生效'

    @property
    def list_status_css_class(self):
        if self.is_locked:
            return 'bg-yellow-lt'
        if self.current_version_id:
            return 'bg-green-lt'
        return 'bg-secondary-lt'


class QualityStandardVersion(models.Model):
    """某一版的产品标准快照。表头、工艺标准、其他标准、包装标识全部在这里留历史。"""

    ROHS_STANDARD_DEFAULT = '《ST（质）-027 ROHS管控规范》'
    REACH_STANDARD_DEFAULT = '《ST（质)-040-B3 REACH法规标准》'
    APPEARANCE_REQUIREMENT_DEFAULT = '均匀、光滑、无连粒、杂质'
    INJECTION_REQUIREMENT_DEFAULT = '特殊要求：样条放置8h后测试，首检除外'
    OTHER_PROCESS_REQUIREMENT_DEFAULT = '如客户有其他要求，按客户要求执行'

    standard = models.ForeignKey(QualityStandard, on_delete=models.CASCADE, related_name='versions', verbose_name="所属标准")
    version_no = models.PositiveIntegerField("版本号")
    status = models.CharField("状态", max_length=20, choices=VersionStatus.choices, default=VersionStatus.DRAFT)
    change_reason = models.TextField("变更原因", blank=True)

    # 表头。产品类别是这一版手填的文字，不跟材料类型关联。
    product_category = models.CharField("产品类别", max_length=100, blank=True, default='')
    technical_code = models.CharField("技术编号", max_length=50, blank=True, default='')
    k3_code = models.CharField("K3 编码", max_length=50, blank=True, default='')
    release_type = models.CharField("正式/临时", max_length=20, choices=ReleaseType.choices, default=ReleaseType.FORMAL)

    # 工艺标准
    drying_condition = models.TextField("烘料条件", blank=True, default='')
    injection_requirement = models.TextField("注塑要求", blank=True, default='')
    other_process_requirement = models.TextField("其它", blank=True, default='')

    # 其他标准
    appearance_requirement = models.TextField("粒径、外观等", blank=True, default='')
    black_spot_grade = models.CharField("黑点等级", max_length=50, blank=True, default='')
    color_plate_requirement = models.CharField("色板要求", max_length=100, blank=True, default='')
    deodorization_required = models.BooleanField("烘料除味", default=False)
    color_visual_check = models.BooleanField("颜色要求-目测", default=False)
    color_instrument_check = models.BooleanField("颜色要求-机测", default=False)
    color_compare_previous_batch = models.BooleanField("颜色要求-对比上一批次", default=False)
    rohs_required = models.BooleanField("RoHS 要求", default=False)
    rohs_standard = models.CharField("RoHS 引用标准", max_length=100, blank=True, default='')
    reach_required = models.BooleanField("REACH 要求", default=False)
    reach_standard = models.CharField("REACH 引用标准", max_length=100, blank=True, default='')

    # 包装、标识。包装袋是打印页上那行红字，如「参考包装确认书；赛特 PP 蓝字包装袋」。
    package_bag = models.CharField("包装袋", max_length=200, blank=True, default='')
    inner_bag_used = models.BooleanField("内膜袋使用", default=False)
    package_product_name = models.CharField("产品名称", max_length=100, blank=True, default='')
    package_customer_name = models.CharField("客户名称", max_length=100, blank=True, default='')
    package_color = models.CharField("颜色", max_length=100, blank=True, default='')
    package_customer_code = models.CharField("客户编码", max_length=50, blank=True, default='')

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
            VersionStatus.DRAFT: 'bg-secondary-lt',
            VersionStatus.PENDING: 'bg-yellow-lt',
            VersionStatus.CURRENT: 'bg-green-lt',
            VersionStatus.SUPERSEDED: 'bg-blue-lt',
            VersionStatus.REJECTED: 'bg-red-lt',
        }.get(self.status, 'bg-secondary-lt')

    @property
    def color_requirements_summary(self):
        names = []
        if self.color_visual_check:
            names.append('目测')
        if self.color_instrument_check:
            names.append('机测')
        if self.color_compare_previous_batch:
            names.append('对比上一批次')
        return '、'.join(names)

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
    """某一版上的一条性能标准。测试项目、单位和测试方法引用材料库 TestConfig，测试条件手填。"""

    version = models.ForeignKey(QualityStandardVersion, on_delete=models.CASCADE, related_name='items', verbose_name="版本")
    test_config = models.ForeignKey('app_material.TestConfig', on_delete=models.PROTECT, related_name='quality_standard_items', verbose_name="测试项目")
    value = models.DecimalField("数值", max_digits=10, decimal_places=3, null=True, blank=True)
    value_text = models.CharField("文本结果", max_length=50, blank=True)
    min_value = models.DecimalField("最小值", max_digits=10, decimal_places=3, null=True, blank=True)
    max_value = models.DecimalField("最大值", max_digits=10, decimal_places=3, null=True, blank=True)
    min_value_text = models.CharField("最小值(文本)", max_length=50, blank=True)
    max_value_text = models.CharField("最大值(文本)", max_length=50, blank=True)
    condition = models.CharField("测试条件/要求", max_length=100, blank=True, default='')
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
    def display_value(self):
        return self._show(self.value, self.value_text)

    @property
    def display_min(self):
        return self._show(self.min_value, self.min_value_text)

    @property
    def display_max(self):
        return self._show(self.max_value, self.max_value_text)

    @property
    def standard_display(self):
        """图片里的「标准」列，例如 ≥18、1.05~1.08、报告值。"""
        if self.test_config.data_type != 'NUMBER':
            text = (self.value_text or '').strip()
            return text or self.display_min or self.display_max or ''
        lo, hi, value = self.min_value, self.max_value, self.value
        if lo is not None and hi is not None:
            return f'{lo}~{hi}'
        if lo is not None:
            return f'≥{lo}'
        if hi is not None:
            return f'≤{hi}'
        return '' if value is None else str(value)
