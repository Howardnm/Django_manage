from django.core.exceptions import PermissionDenied

from app_user.mixins import UnifiedAccessMixin


class TestingAccessMixin(UnifiedAccessMixin):
    """材料测试中心基础准入管控。

    测试中心人员（命中 material_testing 的 bypass_role_groups）看全部任务。
    其余走研发项目视野：项目负责人或成员，无项目的工单只留给创建者。

    项目视野受 L4/L5 门控：两者都关闭时对准入成员完全开放。
    """

    module_code = 'material_testing'
    module_name = '材料测试中心'
    module_description = (
        '材料测试中心（读写共用）。控制测试任务列表/详情、结果填写、回写、强制完成。'
        '研发沿工单的项目成员隔离。'
    )
    module_notes = """
【视图】5 个（app_material_testing/views.py）
  · 测试任务列表（TestingTaskListView）
  · 测试任务详情（TestingTaskDetailView）
  · 填写测试结果矩阵（FillResultsView）
  · 测试结果回写（WriteBackView）
  · 数据缺失时强制完成并回写（ForceCompleteWriteBackView）
  · 三个写视图有 check_edit_permission（views.py:212/247/271）

【非视图消费点】
  · 附件：TestingTask（apps.py:30，分类 REPORT/OTHER）
  · 菜单：顶级「材料测试中心」+ 1 个子项
  · 跨模块：mixins.py:30,32,47,49 复用 TrialProductionAccessMixin 的项目视野判定器

【覆写方法】
  · apply_isolation()：非 LAYERED → 基类；LAYERED 且 qs.model is TestingTask →
    TrialProductionAccessMixin.order_visibility_q(project_prefix='production_order__project__',
    creator_field='production_order__creator') —— 跨两层关系
  · check_object_permission()：非 LAYERED → 基类；LAYERED → 沿 obj.production_order
    判项目归属（order.project_id → check_project_ownership；否则 order.creator_id）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组 + 测试工程师组
  L4=开  L5=开  所有者隔离=关  edit_mode=open
  bypass_role_groups = 测试工程师组
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 TestingTask.assigned_to 实测 12/13 为空（92%）→ edit_mode 配 owner
    会让这些任务无人可编辑，必须用 open
  · 🔴 原 TestingTaskAccessMixin（module_code='material_testing.task'）已删除，
    读写共用本 code。它与本 code 的唯一差异是 L5（写侧 True / 读侧 False），
    而 apply_isolation 对 TestingTask 走自定义项目视野、不读基类 L5 → 该差异是死配置
  · TrialTestResult 只被 views.py:183 用 .objects.filter 直查，不经过 mixin
  · app_user/checks.py 的 REQUIRES_GATE 监控本 code 的 L4/L5 是否全关
"""
    user_link_fields = ['assigned_to']

    def apply_isolation(self, qs):
        """bypass / 门控关闭 → 基类；门控开启 → 沿工单的项目视野。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().apply_isolation(qs)

        user = self.request.user
        from app_material_testing.models import TestingTask
        from app_trial_production.mixins import TrialProductionAccessMixin
        if qs.model is TestingTask:
            return qs.filter(TrialProductionAccessMixin.order_visibility_q(
                user,
                project_prefix='production_order__project__',
                creator_field='production_order__creator',
            )).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        """bypass / 门控关闭 → 基类；门控开启 → 沿工单的项目归属。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().check_object_permission(obj)

        user = self.request.user
        order = getattr(obj, 'production_order', None)
        if order is not None:
            from app_trial_production.mixins import TrialProductionAccessMixin
            if order.project_id:
                TrialProductionAccessMixin.check_project_ownership(order.project, user)
                return True
            if order.creator_id == user.pk:
                return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")
