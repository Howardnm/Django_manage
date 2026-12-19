from django.db.models import Q

from app_user.member_share import MemberShare
from app_user.mixins import UnifiedAccessMixin


class ColorCenterAccessMixin(UnifiedAccessMixin):
    """配色中心准入管控（读侧与写侧共用）。

    配色中心人员（命中 color_center 的 bypass_role_groups）看全部。
    其余走研发项目视野：项目负责人或成员，无项目的工单只留给创建者。

    项目视野受 L4/L5 门控：两者都关闭时对准入成员完全开放。

    读写共用一个 module_code：写侧靠视图层的 L3 权限码
    （view_colormatchingtask / change_colormatchingtask）区分，
    原本的 ColorCenterWriteMixin 配置与读侧逐字段相同，已删除。
    """

    module_code = 'color_center'
    module_name = '材料配色中心'
    module_description = (
        '材料配色中心（读写共用）。控制配色任务列表、产品项目与基础研究项目列表、'
        '两类项目配色页与色粉 BOM 保存。研发按项目成员隔离。'
    )
    module_notes = """
【视图】8 个（app_color_center/views.py）
  · 配色任务列表（TaskListView，按排产工单聚合）
  · 产品项目列表（ProjectListPageView，按商业项目聚合）
  · 基础研究项目列表（ResearchProjectListPageView，按研究项目聚合）
  · 产品项目配色页 GET（ProjectColorView，配方侧栏 + 色粉 BOM 展示/填写 + 对比模式）
  · 产品项目配色页 POST（ProjectColorSaveView，保存 BOM / 批量复制 / 推进配色任务）
  · 基础研究配色页 GET（ResearchColorView，按研究阶段分组，不看其他项目配方）
  · 基础研究配色页 POST（ResearchColorSaveView，保存校验与任务推进同产品项目）
  · 粘贴识别 SAP/名称/G-25KG（ColorBomPasteRecognizeView，只读不写库）

【非视图消费点】
  · 配色页填写/编辑按钮显隐（views.py:440 的 user_can → fill.html:130,193 的 can_write）
  · 同成品材料下其他项目配方的可见范围（views.py:116 的 user_has_bypass
    —— 配色团队特权，研发只看当前项目）
  · 菜单：顶级「材料配色中心」+ 3 个子项（配色任务 / 产品项目 / 基础研究）
  · 跨模块：mixins.py:35,38,40,50,52,56 复用 TrialProductionAccessMixin 的项目视野判定器

【覆写方法】
  · share_style='replace'。share_read 打开且 L4/L5 分层时，只认项目负责人或协同/销售成员，
    不认同部门。share_read 关掉则回到基类 L4/L5（所有者路径是项目负责人）
  · member_share_for：Project 用 members/sales_members；ProductionOrder 用 project__ 前缀。
    没有项目的工单留给 creator

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 配色工程师组 + 研发工程师组 + 研发管理层组
  L4=开  L5=开  所有者隔离=关  edit_mode=open
  bypass_role_groups = 配色工程师组
  无 l4/l5_bypass_min_level

【注意】
  · 所有者路径是项目负责人（manager / project__manager），不再用 operator。
    edit_mode 仍须 open：配色员不是项目负责人，owner 档会让保存 BOM 全拒
  · 🔴 原 ColorCenterWriteMixin（module_code='color_center.write'）已删除，
    读写共用本 code，靠视图层 L3 权限码区分（view_ / change_colormatchingtask）
  · ProjectColorSaveView.post 有 check_edit_permission（views.py:533），
    内部已强制先调 check_object_permission
"""
    share_style = 'replace'
    user_link_fields = ['manager']

    def _isolation_field_name(self, model):
        from app_project.models import Project
        from app_trial_production.models import ProductionOrder
        if model is Project:
            return 'manager'
        if model is ProductionOrder:
            return 'project__manager'
        return super()._isolation_field_name(model)

    def _resolve_owner(self, obj):
        from app_project.models import Project
        from app_trial_production.models import ProductionOrder
        if isinstance(obj, Project):
            return obj.manager
        if isinstance(obj, ProductionOrder):
            if obj.project_id:
                return obj.project.manager
            return None
        return super()._resolve_owner(obj)

    def member_share_for(self, model):
        from app_project.models import Project
        from app_trial_production.models import ProductionOrder
        if model is Project:
            return MemberShare('members__user', 'sales_members__user')
        if model is ProductionOrder:
            return MemberShare(
                'project__members__user',
                'project__sales_members__user',
                extra_q=lambda user, prefix='': Q(project__isnull=True, creator=user),
                extra_match=lambda obj, user: (
                    obj.project_id is None and obj.creator_id == user.pk
                ),
            )
        return None
