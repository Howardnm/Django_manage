from django.db import models
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils.functional import cached_property
from django.utils import timezone


class ResearchCategory(models.Model):
    """基础研究分类。每个分类下面维护自己的一套阶段。"""

    name = models.CharField("分类名称", max_length=100, unique=True)
    order = models.PositiveIntegerField("排序", default=0)
    description = models.TextField("描述", blank=True)
    is_active = models.BooleanField("启用", default=True, help_text="关闭后不再用它新建项目")

    class Meta:
        verbose_name = "基础研究分类"
        verbose_name_plural = "基础研究分类"
        ordering = ['order', 'name']

    def __str__(self):
        return self.name


class ResearchStage(models.Model):
    """阶段定义。挂在分类下，后台可增删改。"""

    category = models.ForeignKey(ResearchCategory, on_delete=models.CASCADE, related_name='stages', verbose_name="所属分类")
    name = models.CharField("阶段名称", max_length=100)
    order = models.PositiveIntegerField("排序", default=0)
    description = models.TextField("描述", blank=True)
    is_active = models.BooleanField("启用", default=True, help_text="关闭后不再出现在新建项目中")
    allows_iteration = models.BooleanField("允许迭代", default=False, help_text="失败后自动插入同一阶段的下一轮")
    counts_progress = models.BooleanField("计入进度", default=True, help_text="是否计入项目进度分母")
    allows_formula = models.BooleanField("允许配方", default=False, help_text="出现在配方过程页，并能从该节点新建配方")

    class Meta:
        verbose_name = "基础研究阶段"
        verbose_name_plural = "基础研究阶段"
        ordering = ['category', 'order']

    def __str__(self):
        return self.name


class ResearchGrade(models.Model):
    """基础研究项目等级。后台可增删改。"""

    name = models.CharField("等级名称", max_length=50, unique=True)
    factor = models.DecimalField("等级因子", max_digits=5, decimal_places=2, default=1.00)
    order = models.PositiveIntegerField("排序", default=0)
    description = models.TextField("说明", blank=True)
    is_active = models.BooleanField("启用", default=True, help_text="关闭后不再出现在新建和编辑的选项里")

    class Meta:
        verbose_name = "基础研究项目等级"
        verbose_name_plural = verbose_name
        ordering = ['order', 'name']

    def __str__(self):
        return self.name


class ResearchProject(models.Model):
    """基础研究项目。"""

    name = models.CharField("项目名称", max_length=100)
    code = models.CharField("项目编号", max_length=50, unique=True, blank=True, help_text="自动生成，如：RP20231001-01")
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, verbose_name="项目负责人")
    description = models.TextField("项目背景/描述", blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    category = models.ForeignKey(ResearchCategory, on_delete=models.PROTECT, related_name='projects', verbose_name="基础研究分类", help_text="创建后不可修改")
    grade = models.ForeignKey(ResearchGrade, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects', verbose_name="项目等级")

    current_stage = models.ForeignKey(ResearchStage, on_delete=models.SET_NULL, null=True, blank=True, related_name='current_projects', verbose_name="当前阶段", help_text="由节点信号自动回写")
    progress_percent = models.PositiveIntegerField("进度百分比", default=0)
    is_terminated = models.BooleanField("是否终止", default=False)
    latest_remark = models.CharField("最新进展", max_length=200, blank=True, help_text="自动同步当前活跃节点的备注")

    class Meta:
        verbose_name = "基础研究项目"
        verbose_name_plural = "基础研究项目管理"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['-created_at']),
            models.Index(fields=['category']),
            models.Index(fields=['current_stage']),
            models.Index(fields=['manager']),
            models.Index(fields=['name']),
        ]

    def __str__(self):
        return f"{self.code} {self.name}" if self.code else self.name

    def save(self, *args, **kwargs):
        if not self.code:
            today_str = timezone.now().strftime('%Y%m%d')
            prefix = f"RP{today_str}"
            last_obj = ResearchProject.objects.filter(
                code__startswith=prefix,
            ).order_by('code').last()
            if last_obj:
                try:
                    new_seq = int(last_obj.code.split('-')[-1]) + 1
                except ValueError:
                    new_seq = 1
            else:
                new_seq = 1
            self.code = f"{prefix}-{new_seq:02d}"
        super().save(*args, **kwargs)

    @cached_property
    def cached_nodes(self):
        return sorted(self.nodes.all(), key=lambda x: x.order)

    @property
    def current_node_paused(self):
        node = next(
            (n for n in self.cached_nodes if n.status in ('PENDING', 'DOING', 'PAUSED')),
            None,
        )
        return bool(node and node.status == 'PAUSED')

    @property
    def progress_bar_css_class(self):
        if self.is_terminated:
            return 'bg-danger'
        if self.progress_percent == 100:
            return 'bg-success'
        if self.current_node_paused:
            return 'bg-warning'
        return 'bg-primary'

    @property
    def status_css_class(self):
        if self.is_terminated:
            return 'badge bg-red-lt'
        if self.progress_percent == 100:
            return 'badge bg-green-lt'
        if self.current_node_paused:
            return 'badge bg-warning-lt'
        return 'text-blue small fw-bold'

    @property
    def status_label(self):
        if self.is_terminated:
            return '已终止'
        if self.progress_percent == 100:
            return '已完成'
        if self.current_node_paused:
            return '暂停中'
        return self.current_stage.name if self.current_stage_id else '—'

    def add_iteration_node(self, stage, after_node_order):
        """在指定排序号之后插入同一阶段的下一轮节点。"""
        with transaction.atomic():
            self.nodes.filter(order__gt=after_node_order).update(order=F('order') + 1)
            current_count = self.nodes.filter(stage=stage).count()
            ResearchProjectNode.objects.create(
                project=self,
                stage=stage,
                order=after_node_order + 1,
                round=current_count + 1,
                status='PENDING',
                remark=f"第 {current_count + 1} 轮实验/调整：\n",
            )


class ResearchProjectNode(models.Model):
    """进度节点。阶段存外键，不再存枚举 code。"""

    STATUS_CHOICES = [
        ('PENDING', '未开始'),
        ('DOING', '进行中'),
        ('PAUSED', '已暂停'),
        ('DONE', '已完成'),
        ('FAILED', '实验调整/迭代'),
        ('TERMINATED', '已终止'),
    ]
    INACTIVE_STATUSES = ('DONE', 'PAUSED', 'TERMINATED', 'FAILED')

    project = models.ForeignKey(ResearchProject, on_delete=models.CASCADE, related_name='nodes')
    stage = models.ForeignKey(ResearchStage, on_delete=models.PROTECT, related_name='nodes', verbose_name="阶段")
    round = models.PositiveIntegerField("轮次", default=1)
    order = models.IntegerField("排序权重", default=0)
    status = models.CharField("状态", max_length=10, choices=STATUS_CHOICES, default='PENDING')
    updated_at = models.DateTimeField("更新时间", auto_now=True)
    remark = models.TextField("备注/批注", blank=True, null=True)

    class Meta:
        verbose_name = "基础研究进度节点"
        verbose_name_plural = verbose_name
        ordering = ['order']

    def __str__(self):
        return f"{self.project.name} - {self.stage}"

    @property
    def is_active(self):
        return self.status not in self.INACTIVE_STATUSES

    @property
    def can_update_status(self):
        return self.status != 'TERMINATED'

    @property
    def can_report_failure(self):
        return self.is_active and self.stage.allows_iteration

    @property
    def can_add_formula(self):
        """当前节点、允许配方、且没有停下来时才能新建配方和排产。"""
        if not self.stage.allows_formula or not self.is_active:
            return False
        current = next(
            (n for n in self.project.cached_nodes
             if n.status in ('PENDING', 'DOING', 'PAUSED')),
            None,
        )
        return current is not None and current.pk == self.pk

    @property
    def can_manage_content(self):
        """当前节点是否允许新增表单。终态隐藏，暂停中的当前节点仍允许。"""
        current = next(
            (n for n in self.project.cached_nodes
             if n.status in ('PENDING', 'DOING', 'PAUSED')),
            None,
        )
        is_current = current is not None and current.pk == self.pk
        return is_current and self.status not in ('DONE', 'TERMINATED', 'FAILED')

    @property
    def status_css_class(self):
        return {
            'PENDING': 'bg-secondary-lt',
            'DOING': 'bg-blue-lt',
            'PAUSED': 'bg-orange-lt',
            'DONE': 'bg-green-lt',
            'FAILED': 'bg-yellow-lt',
            'TERMINATED': 'bg-red text-white',
        }.get(self.status, 'bg-secondary-lt')

    @property
    def row_active_class(self):
        if self.status not in ('DONE', 'FAILED'):
            return "active"
        return ""

    def perform_failure_logic(self, reason):
        """申报不合格。阶段允许迭代时，插入同一阶段的下一轮。"""
        with transaction.atomic():
            self.status = 'FAILED'
            self.remark = reason
            self.save()
            if self.stage.allows_iteration:
                self.project.add_iteration_node(self.stage, self.order)
