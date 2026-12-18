from django.db.models import Q

from app_user.member_share import MemberShare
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
  · share_style='replace'。share_read 打开且分层时，只认工单所属项目的负责人或协同/销售成员。
    没有项目的工单留给 production_order.creator。share_read 关掉则走基类 L4/L5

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
    share_style = 'replace'
    user_link_fields = ['manager']

    def _isolation_field_name(self, model):
        from app_material_testing.models import TestingTask
        if model is TestingTask:
            return 'production_order__project__manager'
        return super()._isolation_field_name(model)

    def _resolve_owner(self, obj):
        order = getattr(obj, 'production_order', None)
        if order is not None and order.project_id:
            return order.project.manager
        return None

    def member_share_for(self, model):
        from app_material_testing.models import TestingTask
        if model is not TestingTask:
            return None
        return MemberShare(
            'production_order__project__members__user',
            'production_order__project__sales_members__user',
            extra_q=lambda user, prefix='': Q(
                production_order__project__isnull=True,
                production_order__creator=user,
            ),
            extra_match=lambda obj, user: (
                getattr(obj, 'production_order_id', None)
                and obj.production_order.project_id is None
                and obj.production_order.creator_id == user.pk
            ),
        )
