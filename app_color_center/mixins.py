from django.core.exceptions import PermissionDenied

from app_user.mixins import UnifiedAccessMixin


class ColorCenterAccessMixin(UnifiedAccessMixin):
    """配色中心基础准入管控。

    配色中心人员（命中 color_center.team）看全部。
    其余走研发项目视野：项目负责人或成员，无项目的工单只留给创建者。
    """

    module_code = 'color_center'
    module_name = '材料配色中心'
    module_description = '配色中心读侧。配色中心人员看全部；研发按项目负责人/成员隔离，需 view_colormatchingtask。'
    user_link_fields = ['operator']

    def apply_isolation(self, qs):
        user = self.request.user
        if user.is_superuser or ColorCenterTeamAccessMixin.user_has_access(user):
            return qs
        from app_project.models import Project
        from app_trial_production.mixins import RndAccessMixin
        from app_trial_production.models import ProductionOrder
        if qs.model is Project:
            return qs.filter(RndAccessMixin.project_visibility_q(user)).distinct()
        if qs.model is ProductionOrder:
            return qs.filter(RndAccessMixin.order_visibility_q(user)).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        user = self.request.user
        if user.is_superuser or ColorCenterTeamAccessMixin.user_has_access(user):
            return True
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


class ColorCenterTeamAccessMixin(ColorCenterAccessMixin):
    """配色中心人员身份标识 — 只注册 module_code，视图禁止继承。"""

    module_code = 'color_center.team'
    module_name = '材料配色中心-团队成员'
    module_description = '配色中心人员身份标识（仅识别跳过项目视野，不被视图继承）。仅配「配色中心人员」角色组。'


class ColorCenterWriteMixin(ColorCenterAccessMixin):
    """配色中心写侧准入 — 视野与读侧相同，module_code 独立注册。"""

    module_code = 'color_center.write'
    module_name = '材料配色中心-填写'
    module_description = '配色中心写侧。保存 BOM 需 change_colormatchingtask，视野同读侧。'
