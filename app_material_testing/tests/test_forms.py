"""TestResultMatrixForm validation tests."""
from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.test import TestCase

from app_formula.models import LabFormula
from app_material.models import MaterialType, MetricCategory, TestConfig
from app_material_testing.forms import TestResultMatrixForm
from app_material_testing.models import TestingTask
from app_project.models import Project, ProjectNode
from app_trial_production.models import ProductionOrder

User = get_user_model()


class TestResultMatrixFormTests(TestCase):
    def test_form_requires_testing_task(self):
        """无 testing_task 时表单应拒绝"""
        form = TestResultMatrixForm({})
        self.assertFalse(form.is_valid())


class AddedTestConfigFormTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='tester', email='tester@test.local', password='x')
        self.mt = MaterialType.objects.create(name='PA66')
        self.cat = MetricCategory.objects.create(name='力学', order=1)
        self.tc = TestConfig.objects.create(
            category=self.cat, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        self.extra = TestConfig.objects.create(
            category=self.cat, name='弯曲强度', standard='ISO 178',
            data_type='NUMBER', unit='MPa', order=2)
        mgr = User.objects.create_user(
            username='mgr', email='mgr@test.local', password='x')
        self.project = Project.objects.create(name='项目A', manager=mgr)
        self.node = ProjectNode.objects.create(
            project=self.project, stage='RND', round=1, order=0, status='DOING')
        self.formula = LabFormula.objects.create(
            code='TRIAL-003', name='配方', material_type=self.mt,
            project=self.project, project_node=self.node, creator=self.user, version=1)
        self.order = ProductionOrder.objects.create(
            creator=self.user, code='PO-TEST-003', trial_code='TRIAL-003',
            status=ProductionOrder.Status.EXTRUDING, project=self.project)
        self.task = TestingTask.objects.create(
            production_order=self.order, status=TestingTask.Status.PENDING)
        self.task.test_items.set([self.tc])

    def _data(self):
        return QueryDict(mutable=True)

    def test_new_item_accepted_even_when_cells_empty(self):
        data = self._data()
        data.appendlist('added_test_config', str(self.extra.pk))
        form = TestResultMatrixForm(data, testing_task=self.task)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['added_test_config_ids'], [self.extra.pk])
        self.assertEqual(form.cleaned_data['results_matrix'], [])

    def test_new_item_cell_is_parsed(self):
        data = self._data()
        data.appendlist('added_test_config', str(self.extra.pk))
        data[f'value_{self.extra.pk}_{self.formula.pk}'] = '12.5'
        form = TestResultMatrixForm(data, testing_task=self.task)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['results_matrix'][0]['test_config_id'], self.extra.pk)
        self.assertEqual(form.cleaned_data['results_matrix'][0]['value'], '12.5')

    def test_unknown_id_rejected(self):
        data = self._data()
        data.appendlist('added_test_config', '999999')
        form = TestResultMatrixForm(data, testing_task=self.task)
        self.assertFalse(form.is_valid())
        self.assertIn('999999', str(form.errors))

    def test_item_already_on_task_rejected(self):
        data = self._data()
        data.appendlist('added_test_config', str(self.tc.pk))
        form = TestResultMatrixForm(data, testing_task=self.task)
        self.assertFalse(form.is_valid())
        self.assertIn('已在当前测试任务中', str(form.errors))
