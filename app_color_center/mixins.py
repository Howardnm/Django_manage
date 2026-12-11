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
        '配色中心（读写共用）。配色中心人员（bypass_role_groups）看全部；'
        '研发按项目负责人/成员隔离。读需 view_colormatchingtask，'
        '写需 change_colormatchingtask。L4 与 L5 都关闭时对准入成员完全开放。'
    )
    user_link_fields = ['operator']

    def apply_isolation(self, qs):
        """bypass / 门控关闭 → 基类；门控开启 → 项目视野。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().apply_isolation(qs)

        user = self.request.user
        from app_project.models import Project
        from app_trial_production.mixins import RndAccessMixin
        from app_trial_production.models import ProductionOrder
        if qs.model is Project:
            return qs.filter(RndAccessMixin.project_visibility_q(user)).distinct()
        if qs.model is ProductionOrder:
            return qs.filter(RndAccessMixin.order_visibility_q(user)).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        """bypass / 门控关闭 → 基类；门控开启 → 项目归属。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().check_object_permission(obj)

        user = self.request.user
        from app_project.models import Project
        from app_trial_production.mixins import RndAccessMixin
        if isinstance(obj, Project):
            RndAccessMixin.check_project_ownership(obj, user)
            return True
        project = getattr(obj, 'project', None)
        if project is not None:
            RndAccessMixin.check_project_ownership(project, user)
            return True
        if getattr(obj, 'creator_id', None) == user.pk:
            return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")
