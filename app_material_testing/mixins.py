from django.core.exceptions import PermissionDenied

from app_user.mixins import UnifiedAccessMixin


class TestingAccessMixin(UnifiedAccessMixin):
    """材料测试中心基础准入管控。

    测试中心人员（命中 material_testing.team）看全部任务。
    其余走研发项目视野：项目负责人或成员，无项目的工单只留给创建者。
    """

    module_code = 'material_testing'
    module_name = '材料测试中心'
    module_description = '材料测试中心（含列表/详情/写操作）。测试中心人员看全部；研发按项目负责人/成员隔离。'
    user_link_fields = ['assigned_to']

    def apply_isolation(self, qs):
        user = self.request.user
        if user.is_superuser or TestingTeamAccessMixin.user_has_access(user):
            return qs
        from app_material_testing.models import TestingTask
        from app_trial_production.mixins import RndAccessMixin
        if qs.model is TestingTask:
            return qs.filter(RndAccessMixin.order_visibility_q(
                user,
                project_prefix='production_order__project__',
                creator_field='production_order__creator',
            )).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        user = self.request.user
        if user.is_superuser or TestingTeamAccessMixin.user_has_access(user):
            return True
        order = getattr(obj, 'production_order', None)
        if order is not None:
            from app_trial_production.mixins import RndAccessMixin
            if order.project_id:
                RndAccessMixin.check_project_ownership(order.project, user)
                return True
            if order.creator_id == user.pk:
                return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")


class TestingTeamAccessMixin(TestingAccessMixin):
    """测试中心人员身份标识 — 只注册 module_code，视图禁止继承。"""

    module_code = 'material_testing.team'
    module_name = '材料测试中心-团队成员'
    module_description = '测试中心人员身份标识（仅识别跳过项目视野，不被视图继承）。仅配「测试中心人员」角色组。'


class TestingTaskAccessMixin(TestingAccessMixin):
    """测试任务列表/详情页。只改 module_code，视野继承 TestingAccessMixin。"""

    module_code = 'material_testing.task'
    module_name = '材料测试中心-测试任务'
    module_description = '测试任务列表/详情页。测试中心人员看全部；研发按项目负责人/成员隔离。'
