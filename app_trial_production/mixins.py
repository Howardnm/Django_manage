from django.core.exceptions import PermissionDenied
from django.db.models import Q

from app_user.mixins import UnifiedAccessMixin


class TrialProductionAccessMixin(UnifiedAccessMixin):
    """试验排产模块 — 基础权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    根上不写视野。项目视野在 RndAccessMixin，车间共享在 ExtrusionTaskAccessMixin。
    视图里只有自动补全直接继承根：总览、挤出列表、项目竞品页三处共用。
    """

    module_code = 'trial_production'
    module_name = '试验排产中心'
    module_description = '试验排产中心基础（子模块继承的默认隔离，creator/操作员等所有者维度）。'
    user_link_fields = ['creator', 'extruder_operator', 'operator',
                        'assigned_to', 'recorded_by']


class RndAccessMixin(TrialProductionAccessMixin):
    """排产发起/审批 — 仅研发工程师，按项目负责人或成员隔离。

    项目视野只定义在这里。总览和工单详情继承本类，只改 module_code。
    无项目的工单只留给创建者。
    """

    module_code = 'trial_production.rnd'
    module_name = '排产发起/审批'
    module_description = '排产发起/审批。仅研发工程师，按项目负责人/成员隔离。'
    user_link_fields = ['manager']

    @staticmethod
    def project_visibility_q(user, prefix=''):
        """项目负责人或成员。prefix 为空过滤 Project，工单用 'project__'。"""
        if user.is_superuser:
            return Q()
        return (
            Q(**{f'{prefix}manager': user})
            | Q(**{f'{prefix}members__user': user})
        )

    @staticmethod
    def order_visibility_q(user, project_prefix='project__', creator_field='creator'):
        """项目视野，再加上「没有项目、创建者是自己」。"""
        if user.is_superuser:
            return Q()
        return (
            RndAccessMixin.project_visibility_q(user, project_prefix)
            | Q(**{f'{project_prefix}isnull': True, creator_field: user})
        )

    def apply_isolation(self, qs):
        user = self.request.user
        if user.is_superuser:
            return qs
        from app_project.models import Project
        from app_trial_production.models import ProductionOrder
        if qs.model is Project:
            return qs.filter(self.project_visibility_q(user)).distinct()
        if qs.model is ProductionOrder:
            return qs.filter(self.order_visibility_q(user)).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        user = self.request.user
        if user.is_superuser:
            return True
        from app_project.models import Project
        if isinstance(obj, Project):
            self.check_project_ownership(obj, user)
            return True
        project = getattr(obj, 'project', None)
        if project is not None:
            self.check_project_ownership(project, user)
            return True
        if getattr(obj, 'creator_id', None) == user.pk:
            return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")

    @staticmethod
    def check_project_ownership(project, user):
        """验证用户是否属于该项目（负责人或成员），无权时抛出 PermissionDenied"""
        if user.is_superuser:
            return
        if project.manager_id == user.pk:
            return
        if project.members.filter(user=user).exists():
            return
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")


class DashboardAccessMixin(RndAccessMixin):
    """排产总览 — 仅研发工程师。视野继承 RndAccessMixin。"""

    module_code = 'trial_production.dashboard'
    module_name = '排产总览'
    module_description = '排产总览。仅研发工程师，按项目负责人/成员隔离。'


class ExtrusionTaskAccessMixin(TrialProductionAccessMixin):
    """挤出任务 — 车间共享。

    L1–L3 通过后看全部工单，不按部门或项目收窄。
    已指定操作员的开工和产量登记另走 check_assigned_operator。
    """

    module_code = 'trial_production.extrusion_task'
    module_name = '挤出任务'
    module_description = '挤出任务。挤出工程师共享全部工单；开工和产量登记在已指定操作员时仅本人。'

    def apply_isolation(self, qs):
        return qs

    def check_object_permission(self, obj):
        return True

    @staticmethod
    def check_assigned_operator(task, user):
        """已指定操作员时仅本人或超管。未指定则同角色任何人可做。"""
        if user.is_superuser:
            return
        if task.operator_id and task.operator_id != user.pk:
            raise PermissionDenied("您不是该任务分配的挤出操作员")


class OrderManageAccessMixin(RndAccessMixin):
    """工单管理 — 详情/打印。

    研发走父类的项目视野；挤出工程师（extrusion_task 角色组）看全部工单。
    删除工单仍由 RndAccessMixin 单独控制。
    """

    module_code = 'trial_production.order_manage'
    module_name = '工单管理'
    module_description = '工单管理详情/打印。研发按项目负责人/成员隔离；挤出工程师看全部。'

    def has_permission(self):
        """准入：order_manage 角色组放行；挤出工程师通过 extrusion_task 角色组放行。"""
        if super().has_permission():
            return True
        return ExtrusionTaskAccessMixin.user_has_access(self.request.user)

    def check_object_permission(self, obj):
        """挤出工程师看全部工单；研发走父类的项目视野。"""
        if ExtrusionTaskAccessMixin.user_has_access(self.request.user):
            return True
        return super().check_object_permission(obj)
