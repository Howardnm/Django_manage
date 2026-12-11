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
        '材料测试中心（含列表/详情/写操作）。测试中心人员（bypass_role_groups）看全部；'
        '研发按项目负责人/成员隔离。L4 与 L5 都关闭时对准入成员完全开放。'
    )
    user_link_fields = ['assigned_to']

    def apply_isolation(self, qs):
        """bypass / 门控关闭 → 基类；门控开启 → 沿工单的项目视野。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().apply_isolation(qs)

        user = self.request.user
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
        """bypass / 门控关闭 → 基类；门控开启 → 沿工单的项目归属。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().check_object_permission(obj)

        user = self.request.user
        order = getattr(obj, 'production_order', None)
        if order is not None:
            from app_trial_production.mixins import RndAccessMixin
            if order.project_id:
                RndAccessMixin.check_project_ownership(order.project, user)
                return True
            if order.creator_id == user.pk:
                return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")
