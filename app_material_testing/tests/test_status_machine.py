"""app_material_testing 测试任务状态机语义回归测试。

覆盖本轮重构的核心契约：
1. 状态机放宽：COMPLETED 可退回 IN_PROGRESS、可到 RESULTS_WRITTEN_BACK。
2. 完整性判定 _is_complete：满/部分/空矩阵。
3. fill_results：部分→IN_PROGRESS；填满→COMPLETED；再改空→退回 IN_PROGRESS。
4. write_back_results：未完整可回写覆盖且状态不变、可反复回写；完整后回写→终态；
   终态后再次回写→幂等返回 0、不再覆盖。
5. force_complete_and_writeback：数据缺失也回写已填结果、直达终态、可推进工单。
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from common_utils.state_machine import StateMachine
from app_material.models import MaterialType, MetricCategory, TestConfig
from app_formula.models import LabFormula, FormulaTestResult
from app_project.models import Project, ProjectNode
from app_trial_production.models import ProductionOrder, ProductionOrderFormulaDetail
from app_material_testing.models import TestingTask, TrialTestResult
from app_material_testing.services import TestingTaskService

User = get_user_model()


def _make_user(username):
    return User.objects.create_user(username=username, email=f'{username}@test.local', password='x')


class TestingTaskStatusMachineTests(TestCase):
    """status machine + 完整性 + 服务层状态推进回归。"""

    def setUp(self):
        self.user = _make_user('tester')

        # 基材类型 + 测试配置项
        self.mt = MaterialType.objects.create(name='PA66')
        self.cat = MetricCategory.objects.create(name='力学', order=1)
        self.tc1 = TestConfig.objects.create(
            category=self.cat, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        self.tc2 = TestConfig.objects.create(
            category=self.cat, name='断裂伸长率', standard='ISO 527',
            data_type='NUMBER', unit='%', order=2)

        # 项目 + 阶段节点
        mgr = _make_user('mgr')
        self.project = Project.objects.create(name='项目A', manager=mgr)
        self.node = ProjectNode.objects.create(
            project=self.project, stage='RND', round=1, order=0, status='DOING')

        # 两个配方版本
        self.f1 = LabFormula.objects.create(
            code='TRIAL-001', name='配方v1', material_type=self.mt,
            project=self.project, project_node=self.node, creator=self.user, version=1)
        self.f2 = LabFormula.objects.create(
            code='TRIAL-001', name='配方v2', material_type=self.mt,
            project=self.project, project_node=self.node, creator=self.user, version=2)

        # 工单 + 配方明细 + 测试任务
        self.order = ProductionOrder.objects.create(
            creator=self.user, code='PO-TEST-001', trial_code='TRIAL-001',
            status=ProductionOrder.Status.EXTRUDING, project=self.project)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.f1, planned_quantity=100)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.f2, planned_quantity=100)

        self.task = TestingTask.objects.create(
            production_order=self.order, assigned_to=self.user,
            status=TestingTask.Status.PENDING)
        self.task.test_items.set([self.tc1, self.tc2])

    # ── 状态机注册 ──

    def test_state_machine_allows_rollback_and_writeback(self):
        allowed = StateMachine.get_allowed_transitions(self.task)
        # PENDING 只到 IN_PROGRESS
        self.assertEqual(allowed, [TestingTask.Status.IN_PROGRESS])

        self.task.status = TestingTask.Status.COMPLETED
        allowed = StateMachine.get_allowed_transitions(self.task)
        self.assertIn(TestingTask.Status.IN_PROGRESS, allowed)
        self.assertIn(TestingTask.Status.RESULTS_WRITTEN_BACK, allowed)

        self.task.status = TestingTask.Status.RESULTS_WRITTEN_BACK
        allowed = StateMachine.get_allowed_transitions(self.task)
        self.assertEqual(allowed, [TestingTask.Status.IN_PROGRESS])

    # ── 完整性判定 ──

    def test_is_complete_empty_matrix(self):
        """空矩阵（无填写）→ 未完整"""
        self.assertFalse(TestingTaskService._is_complete(self.task))

    def test_is_complete_partial(self):
        self._fill_cell(self.tc1, self.f1, '10.5')
        self.assertFalse(TestingTaskService._is_complete(self.task))

    def test_is_complete_full(self):
        self._fill_cell(self.tc1, self.f1, '10.5')
        self._fill_cell(self.tc2, self.f1, '3.2')
        self._fill_cell(self.tc1, self.f2, '11.0')
        self._fill_cell(self.tc2, self.f2, '3.5')
        self.assertTrue(TestingTaskService._is_complete(self.task))

    # ── fill_results 状态推进 ──

    def test_fill_partial_stays_in_progress(self):
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)

    def test_fill_partial_assigns_tester(self):
        self.task.assigned_to = None
        self.task.save(update_fields=['assigned_to'])
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, self.user.pk)

    def test_fill_full_assigns_tester(self):
        """保存完整矩阵时记下提交人，不必等到回写。"""
        self.task.assigned_to = None
        self.task.save(update_fields=['assigned_to'])
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, self.user.pk)

    def test_fill_overwrites_tester(self):
        other = _make_user('filler')
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '11.0'),
        ], other)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, other.pk)

    def test_fill_without_user_keeps_existing_tester(self):
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], None)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, self.user.pk)

    def test_fill_full_reaches_completed(self):
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.COMPLETED)

    def test_fill_full_then_blank_rolls_back(self):
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.COMPLETED)

        # 再次填写：其中一个 cell 变空 → 退回 IN_PROGRESS
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, ''),   # 清空该 cell
            self._mat(self.tc2, self.f1, '3.2'),
            self._mat(self.tc1, self.f2, '11.0'),
            self._mat(self.tc2, self.f2, '3.5'),
        ], self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)

    # ── write_back_results 覆盖 + 网关 ──

    def test_writeback_incomplete_overwrites_but_does_not_advance(self):
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)

        written = TestingTaskService.write_back_results(self.task)
        self.assertEqual(written, 1)
        self.task.refresh_from_db()
        # 未完整 → 状态保持不变（仍 IN_PROGRESS）
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)
        # 已有结果被写入配方库
        self.assertEqual(
            FormulaTestResult.objects.get(
                formula=self.f1, test_config=self.tc1, production_order=self.order,
            ).value,
            Decimal('10.500'))

    def test_writeback_includes_test_item_added_after_task_created(self):
        """任务上后加的测试项，有值时同样写入配方结果。"""
        extra = TestConfig.objects.create(
            category=self.cat, name='弯曲模量', standard='ISO 178',
            data_type='NUMBER', unit='MPa', order=3)
        self.task.test_items.add(extra)
        TestingTaskService.fill_results(self.task, [
            self._mat(extra, self.f1, '1.25'),
        ], self.user)
        written = TestingTaskService.write_back_results(self.task)
        self.assertEqual(written, 1)
        self.assertEqual(
            FormulaTestResult.objects.get(
                formula=self.f1, test_config=extra, production_order=self.order,
            ).value,
            Decimal('1.250'))

    def test_writeback_fills_manual_mean_when_formula_has_none(self):
        """没有手动测试结果时，回写同时写入各工单结果的均值，且之后不再刷新。"""
        other = ProductionOrder.objects.create(
            creator=self.user, code='PO-TEST-001B', trial_code='TRIAL-001',
            status=ProductionOrder.Status.EXTRUDING, project=self.project)
        FormulaTestResult.objects.create(
            formula=self.f1, test_config=self.tc1, production_order=other,
            value=Decimal('20.500'))
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
            self._mat(self.tc1, self.f2, '10.5'),
        ], self.user)
        TestingTaskService.write_back_results(self.task)

        single = FormulaTestResult.objects.get(
            formula=self.f2, test_config=self.tc1, production_order__isnull=True)
        self.assertEqual(single.value, Decimal('10.500'))
        self.assertEqual(single.remark, '')
        self.assertIsNone(single.test_date)

        averaged = FormulaTestResult.objects.get(
            formula=self.f1, test_config=self.tc1, production_order__isnull=True)
        self.assertEqual(averaged.value, Decimal('15.500'))

        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '30.0'),
        ], self.user)
        TestingTaskService.write_back_results(self.task)
        averaged.refresh_from_db()
        self.assertEqual(averaged.value, Decimal('15.500'))
        self.assertEqual(
            FormulaTestResult.objects.get(
                formula=self.f1, test_config=self.tc1, production_order=self.order,
            ).value,
            Decimal('30.000'))

    def test_writeback_skips_mean_when_manual_exists(self):
        FormulaTestResult.objects.create(
            formula=self.f1, test_config=self.tc2, production_order=None,
            value=Decimal('1.000'), value_text='keep')
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)
        TestingTaskService.write_back_results(self.task)
        self.assertFalse(FormulaTestResult.objects.filter(
            formula=self.f1, test_config=self.tc1, production_order__isnull=True,
        ).exists())
        kept = FormulaTestResult.objects.get(
            formula=self.f1, test_config=self.tc2, production_order__isnull=True)
        self.assertEqual(kept.value, Decimal('1.000'))
        self.assertEqual(kept.value_text, 'keep')

    def test_writeback_manual_mean_uses_text_mode(self):
        text = TestConfig.objects.create(
            category=self.cat, name='阻燃', standard='UL94',
            data_type='TEXT', order=4)
        self.task.test_items.add(text)
        for code, label in (('PO-MODE-A', 'V-0'), ('PO-MODE-B', 'V-0')):
            order = ProductionOrder.objects.create(
                creator=self.user, code=code, trial_code='TRIAL-001',
                status=ProductionOrder.Status.EXTRUDING, project=self.project)
            FormulaTestResult.objects.create(
                formula=self.f1, test_config=text, production_order=order,
                value_text=label)
        TestingTaskService.fill_results(self.task, [{
            'test_config_id': text.pk,
            'formula_id': self.f1.pk,
            'value': None,
            'value_text': 'V-1',
            'test_date': None,
            'remark': '',
        }], self.user)
        TestingTaskService.write_back_results(self.task)
        manual = FormulaTestResult.objects.get(
            formula=self.f1, test_config=text, production_order__isnull=True)
        self.assertEqual(manual.value_text, 'V-0')
        self.assertIsNone(manual.value)

    def test_manual_mean_skips_order_results_without_a_value(self):
        FormulaTestResult.objects.create(
            formula=self.f1, test_config=self.tc1, production_order=self.order,
            value=None, value_text='')
        from app_formula.services.test_result_service import write_manual_means_if_empty
        self.assertEqual(write_manual_means_if_empty([self.f1.pk]), 0)
        self.assertFalse(FormulaTestResult.objects.filter(
            formula=self.f1, test_config=self.tc1, production_order__isnull=True,
        ).exists())

    def test_writeback_incomplete_can_repeat_and_overwrite(self):
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)

        TestingTaskService.write_back_results(self.task)
        # 修改值后再次回写 → 覆盖
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '20.0'),
        ], self.user)
        TestingTaskService.write_back_results(self.task)

        self.assertEqual(
            FormulaTestResult.objects.get(
                formula=self.f1, test_config=self.tc1, production_order=self.order,
            ).value,
            Decimal('20.000'))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)

    def test_writeback_complete_reaches_terminal(self):
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        written = TestingTaskService.write_back_results(self.task)
        self.assertEqual(written, 4)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    def test_writeback_overwrites_tester(self):
        other = _make_user('writer')
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        TestingTaskService.write_back_results(self.task, other)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, other.pk)

    def test_writeback_after_terminal_is_noop(self):
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        TestingTaskService.write_back_results(self.task)

        written = TestingTaskService.write_back_results(self.task)
        self.assertEqual(written, 0)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    # ── force_complete_and_writeback ──

    def test_force_complete_incomplete_reaches_terminal(self):
        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)

        written = TestingTaskService.force_complete_and_writeback(self.task)
        self.assertEqual(written, 1)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)
        # 已填结果被覆盖回写
        self.assertEqual(
            FormulaTestResult.objects.get(
                formula=self.f1, test_config=self.tc1, production_order=self.order,
            ).value,
            Decimal('10.500'))

    def test_force_complete_from_pending(self):
        """完全未填也允许手动过掉 → 直达终态，written=0。"""
        written = TestingTaskService.force_complete_and_writeback(self.task)
        self.assertEqual(written, 0)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    def test_force_complete_assigns_tester(self):
        other = _make_user('forcer')
        self.task.assigned_to = None
        self.task.save(update_fields=['assigned_to'])
        TestingTaskService.force_complete_and_writeback(self.task, other)
        self.task.refresh_from_db()
        self.assertEqual(self.task.assigned_to_id, other.pk)

    # ── 测试退回 ──

    def test_return_rejects_pending_and_in_progress(self):
        with self.assertRaises(ValueError):
            TestingTaskService.return_to_in_progress(self.task, self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.PENDING)

        TestingTaskService.fill_results(self.task, [
            self._mat(self.tc1, self.f1, '10.5'),
        ], self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)
        with self.assertRaises(ValueError):
            TestingTaskService.return_to_in_progress(self.task, self.user)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)

    def test_return_from_written_back_keeps_data_and_allows_refill(self):
        TestingTaskService.fill_results(self.task, self._full_matrix(), self.user)
        TestingTaskService.write_back_results(self.task)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)
        self.assertIsNotNone(self.task.completed_at)

        trial = TrialTestResult.objects.get(
            testing_task=self.task, test_config=self.tc1, formula=self.f1)
        self.assertTrue(trial.is_written_back)
        formula_result = FormulaTestResult.objects.get(
            formula=self.f1, test_config=self.tc1, production_order=self.order)
        self.assertEqual(formula_result.value, Decimal('10.500'))

        self.order.status = ProductionOrder.Status.COMPLETED
        self.order.save(update_fields=['status'])

        TestingTaskService.return_to_in_progress(self.task, self.user)
        self.task.refresh_from_db()
        trial.refresh_from_db()
        formula_result.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)
        self.assertIsNone(self.task.completed_at)
        self.assertFalse(trial.is_written_back)
        self.assertEqual(trial.value, Decimal('10.500'))
        self.assertEqual(formula_result.value, Decimal('10.500'))

        revised = self._full_matrix()
        revised[0] = self._mat(self.tc1, self.f1, '99.0')
        TestingTaskService.fill_results(self.task, revised, self.user)
        self.task.refresh_from_db()
        trial.refresh_from_db()
        formula_result.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.COMPLETED)
        self.assertEqual(trial.value, Decimal('99.000'))
        self.assertEqual(formula_result.value, Decimal('10.500'))

        written = TestingTaskService.write_back_results(self.task)
        self.assertEqual(written, 4)
        self.task.refresh_from_db()
        self.order.refresh_from_db()
        formula_result.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)
        self.assertEqual(self.order.status, ProductionOrder.Status.COMPLETED)
        self.assertEqual(formula_result.value, Decimal('99.000'))

    # ── 辅助 ──

    def _fill_cell(self, tc, formula, value):
        result, _ = TrialTestResult.objects.get_or_create(
            testing_task=self.task, test_config=tc, formula=formula)
        result.value = value if value else None
        result.save()

    def _mat(self, tc, formula, value):
        return {
            'test_config_id': tc.pk,
            'formula_id': formula.pk,
            'value': value or None,
            'value_text': '',
            'test_date': None,
            'remark': '',
        }

    def _full_matrix(self):
        return [
            self._mat(self.tc1, self.f1, '10.5'),
            self._mat(self.tc2, self.f1, '3.2'),
            self._mat(self.tc1, self.f2, '11.0'),
            self._mat(self.tc2, self.f2, '3.5'),
        ]


class ForceCompleteViewTests(TestCase):
    """手动完成并回写 视图端到端（超管绕过 RBAC，验证端点与跳转）。"""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='admin', email='admin@test.local', password='x')
        creator = _make_user('creator')
        self.mt = MaterialType.objects.create(name='PA66')
        self.cat = MetricCategory.objects.create(name='力学', order=1)
        self.tc = TestConfig.objects.create(
            category=self.cat, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)

        mgr = _make_user('mgr')
        self.project = Project.objects.create(name='项目A', manager=mgr)
        self.node = ProjectNode.objects.create(
            project=self.project, stage='RND', round=1, order=0, status='DOING')
        self.formula = LabFormula.objects.create(
            code='TRIAL-002', name='配方', material_type=self.mt,
            project=self.project, project_node=self.node, creator=creator, version=1)
        self.order = ProductionOrder.objects.create(
            creator=creator, code='PO-TEST-002', trial_code='TRIAL-002',
            status=ProductionOrder.Status.EXTRUDING, project=self.project)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.formula, planned_quantity=100)
        self.task = TestingTask.objects.create(
            production_order=self.order, assigned_to=creator,
            status=TestingTask.Status.PENDING)
        self.task.test_items.set([self.tc])

    def test_force_complete_endpoint_redirects_and_completes(self):
        self.client.force_login(self.admin)
        url = reverse('material_testing:force_complete', args=[self.task.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    def test_force_complete_url_resolves(self):
        self.assertEqual(
            reverse('material_testing:force_complete', args=[1]),
            '/material-testing/1/force-complete/',
        )


class FillResultsAddItemTests(TestCase):
    """录入页新增测试项：写入任务和工单，失败时行还在。"""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='fill-admin', email='fill-admin@test.local', password='x')
        creator = _make_user('fill-creator')
        self.mt = MaterialType.objects.create(name='PA66-fill')
        self.cat = MetricCategory.objects.create(name='力学-fill', order=1)
        self.tc = TestConfig.objects.create(
            category=self.cat, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        self.extra = TestConfig.objects.create(
            category=self.cat, name='弯曲强度', standard='ISO 178',
            data_type='NUMBER', unit='MPa', order=2)
        mgr = _make_user('fill-mgr')
        self.project = Project.objects.create(name='项目Fill', manager=mgr)
        self.node = ProjectNode.objects.create(
            project=self.project, stage='RND', round=1, order=0, status='DOING')
        self.formula = LabFormula.objects.create(
            code='TRIAL-FILL', name='配方', material_type=self.mt,
            project=self.project, project_node=self.node, creator=creator, version=1)
        self.order = ProductionOrder.objects.create(
            creator=creator, code='PO-FILL', trial_code='TRIAL-FILL',
            status=ProductionOrder.Status.EXTRUDING, project=self.project)
        self.order.test_items.add(self.tc)
        self.task = TestingTask.objects.create(
            production_order=self.order, status=TestingTask.Status.PENDING)
        self.task.test_items.set([self.tc])
        self.client.force_login(self.admin)
        self.url = reverse('material_testing:fill', args=[self.task.pk])

    def test_save_adds_item_to_task_and_order(self):
        resp = self.client.post(self.url, {
            'added_test_config': str(self.extra.pk),
            f'value_{self.extra.pk}_{self.formula.pk}': '8.5',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn(self.extra, self.task.test_items.all())
        self.assertIn(self.tc, self.task.test_items.all())
        self.assertIn(self.extra, self.order.test_items.all())
        self.assertIn(self.tc, self.order.test_items.all())
        saved = TrialTestResult.objects.get(
            testing_task=self.task, test_config=self.extra, formula=self.formula)
        self.assertEqual(saved.value, Decimal('8.500'))

    def test_duplicate_item_stays_on_page(self):
        resp = self.client.post(self.url, {'added_test_config': str(self.tc.pk)})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '已在当前任务中')
        self.assertContains(resp, f'name="added_test_config" value="{self.tc.pk}"')
        self.assertEqual(self.task.test_items.count(), 1)

    def test_unknown_id_keeps_row_and_does_not_save(self):
        resp = self.client.post(self.url, {'added_test_config': '999999'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="added_test_config" value="999999"')
        self.assertEqual(list(self.task.test_items.all()), [self.tc])
        self.assertEqual(list(self.order.test_items.all()), [self.tc])

    def test_written_back_hides_add_button_and_rejects_post(self):
        self.task.status = TestingTask.Status.RESULTS_WRITTEN_BACK
        self.task.save(update_fields=['status'])
        page = self.client.get(self.url)
        self.assertNotContains(page, 'id="add-test-item"')
        resp = self.client.post(self.url, {'added_test_config': str(self.extra.pk)})
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(self.extra, self.task.test_items.all())