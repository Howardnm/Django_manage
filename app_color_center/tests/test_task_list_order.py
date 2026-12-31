"""配色任务列表：默认待配色在前，同状态按工单创建时间正序。"""
from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app_color_center.models import ColorMatchingTask
from app_formula.models import LabFormula
from app_material.models import MaterialLibrary, MaterialType
from app_project.models import Project, ProjectNode
from app_trial_production.models import ProductionOrder, ProductionOrderFormulaDetail
from app_user.models import Subsidiary

User = get_user_model()


def _aware(value):
    return timezone.make_aware(value)


class ColorTaskListOrderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='color-list', email='color-list@test.dev', password='x',
        )
        self.client.force_login(self.user)
        self.base = Subsidiary.objects.create(name='配色基地甲')

        material_type = MaterialType.objects.create(name='配色列表基材')
        material = MaterialLibrary.objects.create(
            grade_name='CC-LIST', sap_material_code='SAP-CC-LIST', category=material_type,
        )
        project = Project.objects.create(
            code='CC-LIST', name='配色列表项目', manager=self.user, material=material,
        )
        node = ProjectNode.objects.create(
            project=project, stage='RND', round=1, order=0, status='DOING',
        )
        self.formula = LabFormula.objects.create(
            code='CC-LIST-F', name='配色列表配方', material_type=material_type,
            project=project, project_node=node, creator=self.user,
        )
        self.project = project

        # 默认顺序：待配色按创建时间正序，其后是配色中、已完成、无需配色。
        self._order('LATE', ColorMatchingTask.Status.PENDING, datetime(2026, 1, 6, 8))
        self._order(
            'EARLY', ColorMatchingTask.Status.PENDING, datetime(2026, 1, 4, 8),
            production_base=self.base,
        )
        self._order('RUN', ColorMatchingTask.Status.IN_PROGRESS, datetime(2026, 1, 3, 8))
        self._order('DONE', ColorMatchingTask.Status.COMPLETED, datetime(2026, 1, 2, 8))
        self._order('SKIP', ColorMatchingTask.Status.NOT_REQUIRED, datetime(2026, 1, 1, 8))

    def _order(self, code, status, created, production_base=None,
               order_status=ProductionOrder.Status.EXTRUDING):
        order = ProductionOrder.objects.create(
            creator=self.user,
            code=f'CC-O-{code}',
            trial_code=self.formula.code,
            status=order_status,
            project=self.project,
            production_base=production_base,
        )
        ProductionOrderFormulaDetail.objects.create(
            production_order=order, formula=self.formula,
            planned_quantity=10, needs_color_matching=True,
        )
        ColorMatchingTask.objects.create(production_order=order, status=status)
        ProductionOrder.objects.filter(pk=order.pk).update(created_at=_aware(created))
        return order

    def _codes(self, response):
        return [order.code for order in response.context['orders']]

    def test_default_order_is_pending_then_created_asc(self):
        response = self.client.get(reverse('color_center:list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['CC-O-EARLY', 'CC-O-LATE', 'CC-O-RUN', 'CC-O-DONE', 'CC-O-SKIP'],
        )
        self.assertContains(response, '生产基地')
        self.assertContains(response, '配色基地甲')

    def test_completed_order_stays_visible(self):
        self._order(
            'CLOSED', ColorMatchingTask.Status.COMPLETED, datetime(2026, 1, 7, 8),
            order_status=ProductionOrder.Status.COMPLETED,
        )
        response = self.client.get(reverse('color_center:list'))
        self.assertIn('CC-O-CLOSED', self._codes(response))

        response = self.client.get(reverse('color_center:list'), {'status': 'COMPLETED'})
        self.assertIn('CC-O-CLOSED', self._codes(response))

    def test_draft_workflow_and_canceled_orders_are_hidden(self):
        for code, order_status in (
            ('DRAFT', ProductionOrder.Status.DRAFT),
            ('FLOW', ProductionOrder.Status.WORKFLOW_RUNNING),
            ('ISSUED', ProductionOrder.Status.ACCEPTED),
            ('CANCEL', ProductionOrder.Status.CANCELED),
        ):
            self._order(
                code, ColorMatchingTask.Status.PENDING, datetime(2026, 1, 8, 8),
                order_status=order_status,
            )
        codes = self._codes(self.client.get(reverse('color_center:list')))
        self.assertNotIn('CC-O-DRAFT', codes)
        self.assertNotIn('CC-O-FLOW', codes)
        self.assertNotIn('CC-O-ISSUED', codes)
        self.assertNotIn('CC-O-CANCEL', codes)

    def test_column_sort_overrides_default_order(self):
        response = self.client.get(reverse('color_center:list'), {'sort': 'created_at'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['CC-O-SKIP', 'CC-O-DONE', 'CC-O-RUN', 'CC-O-EARLY', 'CC-O-LATE'],
        )
