from django.core.exceptions import PermissionDenied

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
        '材料配色中心（读写共用）。控制配色任务列表、配色项目列表、'
        '项目配色页与色粉 BOM 保存。研发按项目成员隔离。'
    )
    module_notes = """
【视图】5 个（app_color_center/views.py）
  · 配色任务列表（TaskListView，按排产工单聚合）
  · 配色项目列表（ProjectListPageView，按项目聚合）
  · 项目配色页 GET（ProjectColorView，配方侧栏 + 色粉 BOM 展示/填写 + 对比模式）
  · 项目配色页 POST（ProjectColorSaveView，保存 BOM / 批量复制 / 推进配色任务）
  · 粘贴识别 SAP/名称/G-25KG（ColorBomPasteRecognizeView，只读不写库）

【非视图消费点】
  · 配色页填写/编辑按钮显隐（views.py:440 的 user_can → fill.html:130,193 的 can_write）
  · 同成品材料下其他项目配方的可见范围（views.py:116 的 user_has_bypass
    —— 配色团队特权，研发只看当前项目）
  · 菜单：顶级「材料配色中心」+ 2 个子项
  · 跨模块：mixins.py:35,38,40,50,52,56 复用 TrialProductionAccessMixin 的项目视野判定器

【覆写方法】
  · apply_isolation()：非 LAYERED → 基类；LAYERED → Project 走
    TrialProductionAccessMixin.project_visibility_q，ProductionOrder 走 order_visibility_q
  · check_object_permission()：非 LAYERED → 基类；LAYERED → Project 走
    check_project_ownership；有 project 属性走项目归属；否则 creator_id == user.pk

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 配色工程师组 + 研发工程师组 + 研发管理层组
  L4=开  L5=开  所有者隔离=关  edit_mode=open
  bypass_role_groups = 配色工程师组
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 user_link_fields=['operator'] 对 Project 探测不到 owner → edit_mode
    配 owner/dept/group 会让保存 BOM 全模块 403，必须用 open
  · 🔴 原 ColorCenterWriteMixin（module_code='color_center.write'）已删除，
    读写共用本 code，靠视图层 L3 权限码区分（view_ / change_colormatchingtask）
  · ProjectColorSaveView.post 有 check_edit_permission（views.py:533），
    内部已强制先调 check_object_permission
"""
    user_link_fields = ['operator']

    def apply_isolation(self, qs):
        """bypass / 门控关闭 → 基类；门控开启 → 项目视野。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().apply_isolation(qs)

        user = self.request.user
        from app_project.models import Project
        from app_trial_production.mixins import TrialProductionAccessMixin
        from app_trial_production.models import ProductionOrder
        if qs.model is Project:
            return qs.filter(TrialProductionAccessMixin.project_visibility_q(user)).distinct()
        if qs.model is ProductionOrder:
            return qs.filter(TrialProductionAccessMixin.order_visibility_q(user)).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        """bypass / 门控关闭 → 基类；门控开启 → 项目归属。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().check_object_permission(obj)

        user = self.request.user
        from app_project.models import Project
        from app_trial_production.mixins import TrialProductionAccessMixin
        if isinstance(obj, Project):
            TrialProductionAccessMixin.check_project_ownership(obj, user)
            return True
        project = getattr(obj, 'project', None)
        if project is not None:
            TrialProductionAccessMixin.check_project_ownership(project, user)
            return True
        if getattr(obj, 'creator_id', None) == user.pk:
            return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")
