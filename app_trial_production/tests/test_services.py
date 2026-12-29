"""ProductionOrderService tests."""
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.contrib.auth import get_user_model
from common_utils.state_machine import InvalidStateTransition, StateMachine
from app_formula.models import LabFormula
from app_material.models import MaterialType, MetricCategory, TestConfig
from app_trial_production.models import ExtrusionTask, ProductionOrder, ProductionOrderFormulaDetail
from app_trial_production.services import ExtrusionTaskService, ProductionOrderService
from app_trial_production.workflow_handlers import handle_production_order_callback
from app_workflow.models import WorkflowDefinition, WorkflowInstance

User = get_user_model()


class StateMachineTransitionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', email='testuser@trial.dev', password='test')

    def test_valid_transition(self):
        """合法状态转换"""
        order = ProductionOrder.objects.create(creator=self.user)
        StateMachine.transition(order, ProductionOrder.Status.WORKFLOW_RUNNING, self.user)
        self.assertEqual(order.status, ProductionOrder.Status.WORKFLOW_RUNNING)

    def test_invalid_transition_raises(self):
        """非法状态转换抛出异常"""
        order = ProductionOrder.objects.create(creator=self.user)
        order.status = ProductionOrder.Status.DRAFT
        with self.assertRaises(InvalidStateTransition):
            StateMachine.transition(order, ProductionOrder.Status.COMPLETED)

    def test_timestamp_set_on_complete(self):
        """COMPLETED 转换时设置 completed_at"""
        order = ProductionOrder.objects.create(creator=self.user)
        order.extrusion_scheduled_date = None
        StateMachine.transition(order, ProductionOrder.Status.WORKFLOW_RUNNING, self.user)

        # 手动推进到完成来测试时间戳
        order.status = ProductionOrder.Status.TESTING
        order.save()
        # 注册 EXTRUDING → COMPLETED 简化为直接转换以便测试
        from common_utils.state_machine import StateMachine as SM
        transitions = SM._TRANSITIONS_MAP.get('ProductionOrder', {})
        transitions[ProductionOrder.Status.EXTRUDING] = [
            ProductionOrder.Status.INJECTION_MOLDING,
            ProductionOrder.Status.COMPLETED,
        ]
        transitions[ProductionOrder.Status.TESTING] = [
            ProductionOrder.Status.COMPLETED,
        ]
        self.assertIsNone(order.completed_at)
        StateMachine.transition(order, ProductionOrder.Status.COMPLETED)
        order.refresh_from_db()
        self.assertIsNotNone(order.completed_at)


class StartWorkflowResubmitTests(TestCase):
    """驳回或取消后再次提交，沿用原流程实例。"""

    def setUp(self):
        self.user = User.objects.create_user(
            username='resubmit_user', email='resubmit@trial.dev', password='test')
        self.definition = WorkflowDefinition.objects.create(
            name='试产审批', bpmn_xml='<xml/>', created_by=self.user)
        self.order = ProductionOrder.objects.create(
            code='TP-RESUBMIT', creator=self.user)

    def _attach_instance(self, status):
        instance = WorkflowInstance.objects.create(
            definition=self.definition,
            status=status,
            started_by=self.user,
            callback_config={
                'handler': 'app_trial_production.workflow_handlers.handle_production_order_callback',
                'args': {'order_pk': self.order.pk},
            },
        )
        self.order.workflow_instance = instance
        self.order.save(update_fields=['workflow_instance'])
        return instance

    @patch('app_workflow.services.WorkflowService.restart')
    @patch('app_workflow.services.WorkflowService.start')
    def test_rejected_draft_restarts_same_instance(self, start, restart):
        """驳回后的草稿再次提交，重启原实例，不新建。"""
        instance = self._attach_instance('REJECTED')

        result = ProductionOrderService.start_workflow(
            self.order, self.definition, self.user)

        start.assert_not_called()
        restart.assert_called_once()
        self.assertIs(restart.call_args.kwargs['instance'], instance)
        self.assertEqual(result.pk, instance.pk)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrder.Status.WORKFLOW_RUNNING)
        self.assertEqual(self.order.workflow_instance_id, instance.pk)

    @patch('app_workflow.services.WorkflowService.restart')
    @patch('app_workflow.services.WorkflowService.start')
    def test_canceled_instance_restarts_same_instance(self, start, restart):
        """取消后的实例再次提交，同样重启原实例。"""
        instance = self._attach_instance('CANCELED')

        ProductionOrderService.start_workflow(self.order, self.definition, self.user)

        start.assert_not_called()
        restart.assert_called_once()
        self.assertIs(restart.call_args.kwargs['instance'], instance)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrder.Status.WORKFLOW_RUNNING)

    @patch('app_workflow.services.WorkflowService.start')
    def test_first_submit_starts_new_instance(self, start):
        """首次提交没有实例，走新建。"""
        created = WorkflowInstance.objects.create(
            definition=self.definition, status='RUNNING', started_by=self.user)
        start.return_value = created

        result = ProductionOrderService.start_workflow(
            self.order, self.definition, self.user)

        start.assert_called_once()
        self.assertEqual(result.pk, created.pk)
        self.order.refresh_from_db()
        self.assertEqual(self.order.workflow_instance_id, created.pk)
        self.assertEqual(self.order.status, ProductionOrder.Status.WORKFLOW_RUNNING)

    @patch('app_workflow.services.WorkflowService.restart')
    def test_running_instance_cannot_be_submitted_again(self, restart):
        """流程仍在进行时再次提交，抛异常，工单状态不变。"""
        self._attach_instance('RUNNING')

        with self.assertRaises(InvalidStateTransition):
            ProductionOrderService.start_workflow(
                self.order, self.definition, self.user)

        restart.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrder.Status.DRAFT)

    def test_cancel_callback_returns_order_to_draft(self):
        """取消回调把流程中的工单改回草稿，不写成已取消。"""
        StateMachine.transition(self.order, ProductionOrder.Status.WORKFLOW_RUNNING)

        handle_production_order_callback(
            instance=None, target_status='CANCELED', order_pk=self.order.pk)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrder.Status.DRAFT)

    def test_canceled_order_can_start_workflow(self):
        """历史已取消工单仍可重新提交。"""
        self.order.status = ProductionOrder.Status.CANCELED
        self.order.save(update_fields=['status'])
        self.assertTrue(self.order.can_start_workflow)


class RecordActualQuantityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='yield_writer', email='yield@trial.dev', password='test')
        self.mt = MaterialType.objects.create(name='PA66-YIELD')
        self.v1 = LabFormula.objects.create(
            code='T-YIELD', name='配方v1', material_type=self.mt,
            creator=self.user, version=1)
        self.v2 = LabFormula.objects.create(
            code='T-YIELD', name='配方v2', material_type=self.mt,
            creator=self.user, version=2)
        self.order = ProductionOrder.objects.create(
            code='TP-YIELD', trial_code='T-YIELD', creator=self.user)

    def test_sums_finished_and_specimen_across_versions(self):
        """多版本成品颗粒与样条颗粒之和写入实际产量。"""
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.v1,
            finished_pellet_kg=Decimal('10.50'), specimen_pellet_kg=Decimal('1.25'))
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.v2,
            finished_pellet_kg=Decimal('3.00'), specimen_pellet_kg=Decimal('0.25'))

        ProductionOrderService.record_actual_quantity(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.quantity_actual, Decimal('15.00'))

    def test_all_zero_writes_zero_not_null(self):
        """明细都是 0 时实际产量写成 0，而不是留空。"""
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.v1)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.v2)

        ProductionOrderService.record_actual_quantity(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.quantity_actual, Decimal('0'))


class ExtrusionOperatorTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='extruder', email='extruder@trial.dev', password='test')
        self.order = ProductionOrder.objects.create(
            code='TP-OP', trial_code='T-OP', creator=self.user,
            status=ProductionOrder.Status.ACCEPTED)
        self.task = ExtrusionTask.objects.create(
            production_order=self.order, status=ExtrusionTask.Status.PENDING)

    def test_start_task_does_not_assign_operator(self):
        ExtrusionTaskService.start_task(self.task, self.user)

        self.task.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.task.status, ExtrusionTask.Status.IN_PROGRESS)
        self.assertIsNone(self.task.operator_id)
        self.assertIsNone(self.order.extruder_operator_id)

    def test_start_extrusion_does_not_assign_operator(self):
        ProductionOrderService.start_extrusion(self.order, self.user)

        self.task.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.task.status, ExtrusionTask.Status.IN_PROGRESS)
        self.assertIsNone(self.task.operator_id)
        self.assertIsNone(self.order.extruder_operator_id)

    def test_complete_assigns_task_and_order_operator(self):
        self.task.status = ExtrusionTask.Status.IN_PROGRESS
        self.task.save(update_fields=['status'])
        self.order.status = ProductionOrder.Status.EXTRUDING
        self.order.save(update_fields=['status'])

        ExtrusionTaskService.complete_task(self.task, self.user)

        self.task.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.task.operator_id, self.user.pk)
        self.assertEqual(self.order.extruder_operator_id, self.user.pk)

    def test_finisher_overwrites_operator(self):
        """开工的人不是完成的人。完成挤出的人写成操作员。"""
        starter = self.user
        finisher = User.objects.create_user(
            username='finisher', email='finisher@trial.dev', password='test')
        ExtrusionTaskService.start_task(self.task, starter)
        ExtrusionTaskService.complete_task(self.task, finisher)

        self.task.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.task.operator_id, finisher.pk)
        self.assertEqual(self.order.extruder_operator_id, finisher.pk)

    def test_complete_without_mold_but_with_tests_advances_to_testing(self):
        """挤出完成、没有模具、有测试项：工单跳过注塑，进入测试。"""
        self.task.status = ExtrusionTask.Status.IN_PROGRESS
        self.task.save(update_fields=['status'])
        self.order.status = ProductionOrder.Status.EXTRUDING
        self.order.save(update_fields=['status'])
        category = MetricCategory.objects.create(name='力学-挤出', order=1)
        test_config = TestConfig.objects.create(
            category=category, name='冲击强度', standard='ISO 179',
            data_type='NUMBER', unit='kJ/m2', order=1)
        self.order.test_items.add(test_config)

        ExtrusionTaskService.complete_task(self.task, self.user)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, ProductionOrder.Status.TESTING)
        self.assertTrue(self.order.testing_tasks.filter(status='PENDING').exists())


class SkipExtrusionAcceptTests(TestCase):
    """竞品单审批通过后按模具/测试项跳工序。"""

    def setUp(self):
        self.user = User.objects.create_user(
            username='skip_owner', email='skip@trial.dev', password='test')

    def _accepted_competitor_order(self, code):
        return ProductionOrder.objects.create(
            code=code, trial_code=code, creator=self.user,
            status=ProductionOrder.Status.WORKFLOW_RUNNING,
            skip_extrusion=True,
        )

    def test_no_mold_and_no_tests_completes(self):
        order = self._accepted_competitor_order('TP-SKIP-DONE')

        ProductionOrderService.accept_order(order, self.user)

        order.refresh_from_db()
        self.assertEqual(order.status, ProductionOrder.Status.COMPLETED)
        self.assertIsNotNone(order.completed_at)

    def test_no_mold_with_tests_goes_to_testing(self):
        order = self._accepted_competitor_order('TP-SKIP-TEST')
        category = MetricCategory.objects.create(name='力学-竞品', order=1)
        test_config = TestConfig.objects.create(
            category=category, name='弯曲模量', standard='ISO 178',
            data_type='NUMBER', unit='MPa', order=1)
        order.test_items.add(test_config)

        ProductionOrderService.accept_order(order, self.user)

        order.refresh_from_db()
        self.assertEqual(order.status, ProductionOrder.Status.TESTING)
        self.assertEqual(order.testing_tasks.get().test_items.get(), test_config)
