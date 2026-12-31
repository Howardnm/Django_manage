import os
from django.conf import settings
from django.db import models

from collections import defaultdict

# ==========================================
# 1. 材料类型库
# ==========================================
class MaterialType(models.Model):
    CLASSIFICATION_CHOICES = [
        ('COMMODITY', '通用塑料 (PP, PE, PVC...)'),
        ('ENGINEERING', '工程塑料 (PA, PC, POM...)'),
        ('SPECIAL', '特种工程塑料 (PEEK, LCP, PPS...)'),
        ('FLUORINE', '氟塑料 (PTFE, PVDF...)'),
        ('ELASTOMER', '热塑性弹性体 (TPE, TPU...)'),
        ('BIO', '生物降解塑料 (PLA, PBAT...)'),
        ('ALLOY', '塑料合金 (PC/ABS...)'),
        ('OTHER', '其他'),
    ]
    name = models.CharField("类型名称", max_length=50, unique=True)
    classification = models.CharField("塑料归类", max_length=20, choices=CLASSIFICATION_CHOICES, default='ENGINEERING')
    description = models.TextField("描述", blank=True)

    def __str__(self): return self.name
    class Meta:
        verbose_name = "材料类型"
        verbose_name_plural = "材料类型库"
        ordering = ['name']

# ==========================================
# 2. 材料特征属性
# ==========================================
class MaterialCharacteristic(models.Model):
    """材料特征属性主数据"""
    name = models.CharField("特征名称", max_length=50, unique=True)
    description = models.TextField("特征描述", blank=True)

    def __str__(self): return self.name
    class Meta:
        verbose_name = "材料特征"
        verbose_name_plural = "材料特征库"
        ordering = ['name']

# ==========================================
# 3. 应用场景库
# ==========================================
class ApplicationScenario(models.Model):
    name = models.CharField("场景名称", max_length=100, unique=True)
    requirements = models.TextField("场景技术要求", blank=True)
    def __str__(self): return self.name
    class Meta:
        verbose_name = "应用场景"
        verbose_name_plural = "应用场景库"
        ordering = ['name']

# ==========================================
# 4. 指标分类
# ==========================================
class MetricCategory(models.Model):
    name = models.CharField("分类名称", max_length=50)
    order = models.PositiveIntegerField("排序权重", default=0)
    def __str__(self): return self.name
    class Meta:
        ordering = ['order']
        verbose_name = "指标分类"
        verbose_name_plural = verbose_name

# ==========================================
# 5. 测试配置项
# ==========================================
class TestConfig(models.Model):
    category = models.ForeignKey(MetricCategory, on_delete=models.CASCADE, verbose_name="所属分类")
    name = models.CharField("指标名称", max_length=100)
    name_en = models.CharField("英文名称", max_length=200, blank=True, help_text="有英文则物性表导出中英文，为空则只显示中文")
    standard = models.CharField("测试标准", max_length=50)
    condition = models.CharField("测试条件", max_length=50, blank=True)
    unit = models.CharField("单位", max_length=20, blank=True)
    order = models.PositiveIntegerField("排序权重", default=0)
    DATA_TYPE_CHOICES = [('NUMBER', '数值 (Number)'), ('TEXT', '文本 (Text)'), ('SELECT', '选择 (Select)')]
    data_type = models.CharField("数据类型", max_length=20, choices=DATA_TYPE_CHOICES, default='NUMBER')
    options_config = models.TextField("选项配置", blank=True)

    def __str__(self):
        cond_str = f" ({self.condition})" if self.condition else ""
        unit_str = f" ({self.unit})" if self.unit else ""
        return f"[{self.category.name}] {self.name} - {self.standard}{cond_str}{unit_str}"

    def get_options_list(self):
        if not self.options_config: return []
        return [opt.strip() for opt in self.options_config.split(',') if opt.strip()]

    class Meta:
        verbose_name = "测试配置项"
        verbose_name_plural = verbose_name
        ordering = ['category__order', 'order']


# ==========================================
# 5.1 测试项目预选组合包
# ==========================================
class TestConfigPackage(models.Model):
    """一组可复用的测试项目。全员共享，创建人只作记录。"""
    name = models.CharField("组合包名称", max_length=100, unique=True)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="test_config_packages", verbose_name="创建人")
    test_configs = models.ManyToManyField(TestConfig, blank=True, related_name="packages", verbose_name="测试项目")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    def __str__(self):
        return self.name

    def test_config_ids_csv(self):
        """已加载的测试项目 id，逗号分隔。调用前 prefetch test_configs。"""
        return ",".join(str(item.pk) for item in self.test_configs.all())

    class Meta:
        verbose_name = "测试组合包"
        verbose_name_plural = verbose_name
        ordering = ['name']


# ==========================================
# 6. 材料主表 (Material Library)
# ==========================================
class MaterialLibrary(models.Model):
    # 牌号 + 色号联合唯一（色号为空也算一种组合）。同一牌号的不同色号可以并存。
    # SAP 码仍全局唯一。
    grade_name = models.CharField("材料牌号", max_length=100, db_index=True)
    material_color_code = models.CharField("材料色号", max_length=50, blank=True, help_text="厂内色号，例如：BK001")
    manufacturer = models.CharField("生产基地", max_length=100, blank=True)
    sap_material_code = models.CharField("SAP物料号", max_length=50, unique=True,help_text="对应SAP系统的物料编码，用于排产样品分拨时自动预填")
    category = models.ForeignKey(MaterialType, on_delete=models.PROTECT, verbose_name="所属类型")
    scenarios = models.ManyToManyField(ApplicationScenario, blank=True, verbose_name="适用场景", related_name="materials")
    characteristics = models.ManyToManyField(MaterialCharacteristic, blank=True, verbose_name="特征属性", related_name="materials")
    
    # 新增：对外发布开关 (用于控制电子手册是否显示)
    is_published = models.BooleanField("对外发布", default=False, help_text="勾选后，该材料将同步并显示在电子手册系统中。")

    flammability = models.CharField("阻燃等级", max_length=20, blank=True, choices=[('HB', 'HB'), ('V-2', 'V-2'), ('V-0', 'V-0'), ('5VB', '5VB'), ('5VA', '5VA')])

    # 材料颜色信息
    material_color_name = models.CharField("材料颜色名称", max_length=100, blank=True, help_text="例如：哑光黑、亮白、透明蓝")
    pantone_code = models.CharField("潘通色彩编号", max_length=50, blank=True, help_text="例如：PANTONE 19-4052 Classic Blue")
    rgb_value = models.CharField("RGB色值", max_length=7, blank=True, help_text="十六进制颜色值，例如 #FF5733")

    description = models.TextField("特性描述", blank=True)
    created_at = models.DateTimeField("录入时间", auto_now_add=True)

    # 创建人：创建该材料的用户；存量数据可能为空（L4/L5 隔离与编辑归属依赖此字段）
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, verbose_name="创建人",
        help_text="创建该材料的用户；存量数据可能为空",
    )

    def __str__(self):
        if self.sap_material_code:
            return f"{self.grade_name}（{self.sap_material_code}）"
        return self.grade_name

    def get_grouped_properties(self):
        grouped = defaultdict(list)
        points = self.properties.select_related('test_config', 'test_config__category').order_by(
            'test_config__category__order', 'test_config__order'
        )
        for point in points:
            cat_name = point.test_config.category.name
            val = point.value_text if point.test_config.data_type != 'NUMBER' else point.value
            grouped[cat_name].append({
                'name': point.test_config.name,
                'name_en': point.test_config.name_en,
                'value': val,
                'unit': point.test_config.unit,
                'standard': point.test_config.standard,
                'condition': point.test_config.condition,
                'data_type': point.test_config.data_type,
                'min_value': point.min_value,
                'max_value': point.max_value,
                'min_value_text': point.min_value_text,
                'max_value_text': point.max_value_text,
            })
        result = []
        seen_cats = set()
        for point in points:
            cat_name = point.test_config.category.name
            if cat_name not in seen_cats:
                result.append({'category_name': cat_name, 'items': grouped[cat_name]})
                seen_cats.add(cat_name)
        return result

    class Meta:
        indexes = [models.Index(fields=['-created_at']), models.Index(fields=['category'])]
        constraints = [
            models.UniqueConstraint(
                fields=['grade_name', 'material_color_code'],
                name='uniq_material_grade_color',
                violation_error_message='该材料牌号与色号的组合已存在。',
            ),
        ]
        ordering = ['-created_at']
        verbose_name = "材料库"
        verbose_name_plural = verbose_name


# ==========================================
# 6.1 典型加工条件 (TDS 导出加工条件表数据源)
# ==========================================
class MaterialProcessingCondition(models.Model):
    """材料典型加工条件（TDS docx 导出 Table 1 的数据源，与材料一对一）。

    每行对应模板「典型值 | 范围」两列，值直接存显示文本，
    如 220℃、210℃ - 230℃、低速到中速、80~90℃, 3h。
    """
    material = models.OneToOneField(MaterialLibrary, on_delete=models.CASCADE,
                                    related_name='processing_condition', verbose_name="材料")

    # 熔体温度
    melt_temp_value = models.CharField("熔体温度", max_length=60, blank=True)
    melt_temp_range = models.CharField("熔体温度范围", max_length=60, blank=True)
    # 料筒温度 - 后段 / 中段 / 前段
    barrel_rear_value = models.CharField("料筒温度-后段", max_length=60, blank=True)
    barrel_rear_range = models.CharField("料筒温度-后段范围", max_length=60, blank=True)
    barrel_center_value = models.CharField("料筒温度-中段", max_length=60, blank=True)
    barrel_center_range = models.CharField("料筒温度-中段范围", max_length=60, blank=True)
    barrel_front_value = models.CharField("料筒温度-前段", max_length=60, blank=True)
    barrel_front_range = models.CharField("料筒温度-前段范围", max_length=60, blank=True)
    # 模具温度
    mold_temp_value = models.CharField("模具温度", max_length=60, blank=True)
    mold_temp_range = models.CharField("模具温度范围", max_length=60, blank=True)
    # 加工温度上限
    temp_limit_value = models.CharField("加工温度上限", max_length=60, blank=True)
    temp_limit_range = models.CharField("加工温度上限范围", max_length=60, blank=True)
    # 注塑速度（文本）
    injection_speed_value = models.CharField("注塑速度", max_length=60, blank=True)
    injection_speed_range = models.CharField("注塑速度范围", max_length=60, blank=True)
    # 预干燥（文本）
    pre_dry_value = models.CharField("预干燥", max_length=60, blank=True)
    pre_dry_range = models.CharField("预干燥范围", max_length=60, blank=True)

    class Meta:
        verbose_name = "典型加工条件"
        verbose_name_plural = "典型加工条件"

    def __str__(self):
        return f"{self.material.grade_name} 加工条件" if self.material_id else "加工条件"

# ==========================================
# 7. 性能数据子表
# ==========================================
class MaterialDataPoint(models.Model):
    material = models.ForeignKey(MaterialLibrary, on_delete=models.CASCADE, related_name='properties')
    test_config = models.ForeignKey(TestConfig, on_delete=models.PROTECT, verbose_name="测试项目")
    value = models.DecimalField("测试数值", max_digits=11, decimal_places=4, null=True, blank=True)
    value_text = models.CharField("文本结果", max_length=50, blank=True)
    min_value = models.DecimalField("最小值", max_digits=11, decimal_places=4, null=True, blank=True,
                                    help_text="允许范围下限（含），数值类型使用")
    max_value = models.DecimalField("最大值", max_digits=11, decimal_places=4, null=True, blank=True,
                                    help_text="允许范围上限（含），数值类型使用")
    min_value_text = models.CharField("最小值(文本)", max_length=50, blank=True,
                                      help_text="文本/选择类型的最小值")
    max_value_text = models.CharField("最大值(文本)", max_length=50, blank=True,
                                      help_text="文本/选择类型的最大值")
    remark = models.CharField("备注", max_length=50, blank=True)

    @property
    def in_range(self):
        """实测值是否在允许范围内。返回 True/False/None"""
        if self.value is None:
            return None
        lo, hi = self.min_value, self.max_value
        if lo is None and hi is None:
            return None
        return (lo is None or self.value >= lo) and (hi is None or self.value <= hi)

    class Meta:
        verbose_name = "性能数据"
        unique_together = ('material', 'test_config')
        ordering = ['test_config__category__order', 'test_config__order']
