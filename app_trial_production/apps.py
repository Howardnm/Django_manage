from django.apps import AppConfig


class AppTrialProductionConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_trial_production'
    verbose_name = '试验排产'

    def ready(self):
        # 声明式接入通知：注册排产工单状态类型 + 绑定 state_changed（import 即完成）
        import app_trial_production.notifications

        # 注册关联对象路由器 — 审批流程中可跳转回工单详情
        from django.urls import reverse
        from app_workflow.utils import related_object_router
        from app_trial_production.models import ProductionOrder

        def _order_display_name(obj):
            # 项目可空（SET_NULL）；无关联项目时仍只显示工单号
            if obj.linked_project_name:
                return f"{obj.code} · {obj.linked_project_name}"
            return obj.code

        related_object_router.register(
            ProductionOrder,
            url_resolver=lambda obj: reverse('trial_order_detail', kwargs={'pk': obj.pk}),
            display_name_resolver=_order_display_name,
            person_resolver=lambda obj: obj.creator,
        )

        # 注册工作流功能 — 排产工单审批不支持退回操作
        from app_workflow.utils import workflow_feature_registry
        workflow_feature_registry.register(ProductionOrder, allow_return=False)

        # 注册状态机转换规则
        self._register_state_machines()

    def _register_state_machines(self):
        from common_utils.state_machine import StateMachine
        from app_trial_production.models import (
            ProductionOrder, ExtrusionTask,
        )

        # ProductionOrder：正常链是挤出 → 注塑 → 测试 → 完成。
        # 没有模具或没有测试项时，check_and_advance / accept_order 会跳过该工序，
        # 所以 EXTRUDING 可以直接到 TESTING/COMPLETED，INJECTION_MOLDING 可以直接到 COMPLETED。
        # ACCEPTED 的 TESTING/COMPLETED 只给竞品单（skip_extrusion）用。
        StateMachine.register(ProductionOrder, {
            'DRAFT': ['WORKFLOW_RUNNING', 'CANCELED'],
            'WORKFLOW_RUNNING': ['ACCEPTED', 'DRAFT', 'CANCELED'],
            # 旧数据：取消流程曾把工单写成 CANCELED。允许直接重新提交。
            'CANCELED': ['WORKFLOW_RUNNING'],
            'ACCEPTED': ['EXTRUDING', 'INJECTION_MOLDING', 'TESTING', 'COMPLETED'],
            'EXTRUDING': ['INJECTION_MOLDING', 'TESTING', 'COMPLETED'],
            'INJECTION_MOLDING': ['TESTING', 'COMPLETED'],
            'TESTING': ['COMPLETED'],
            'COMPLETED': [],
            'CANCELED': [],
        })

        # ExtrusionTask: 3 状态 → 2 条规则
        StateMachine.register(ExtrusionTask, {
            'PENDING': ['IN_PROGRESS'],
            'IN_PROGRESS': ['COMPLETED'],
            'COMPLETED': [],
        })

        # InjectionTask 状态机已迁移至 app_mold_injection.apps
