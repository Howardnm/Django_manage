"""测试工单列表：默认待测试在前，同状态按创建时间正序。"""
from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app_material_testing.models import TestingTask
from app_trial_production.models import ProductionOrder
from app_user.models import Subsidiary

User = get_user_model()


def _aware(value):
    return timezone.make_aware(value)


class TestingTaskListOrderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='testing-list', email='testing-list@test.dev', password='x',
        )
        self.client.force_login(self.user)
        self.base = Subsidiary.objects.create(name='测试基地甲')

        # 默认顺序：待测试按创建时间正序，其后是测试中、已填写、已回写。
        self._task('LATE', TestingTask.Status.PENDING, datetime(2026, 1, 6, 8))
        self._task(
            'EARLY', TestingTask.Status.PENDING, datetime(2026, 1, 4, 8),
            production_base=self.base, quantity_planned='37.50',
        )
        self._task('RUN', TestingTask.Status.IN_PROGRESS, datetime(2026, 1, 3, 8))
        self._task('DONE', TestingTask.Status.COMPLETED, datetime(2026, 1, 2, 8))
        self._task('BACK', TestingTask.Status.RESULTS_WRITTEN_BACK, datetime(2026, 1, 1, 8))

    def _task(self, code, status, created, production_base=None, quantity_planned='25.00'):
        order = ProductionOrder.objects.create(
            creator=self.user,
            code=f'PO-TEST-{code}',
            status=ProductionOrder.Status.TESTING,
            production_base=production_base,
            quantity_planned=quantity_planned,
        )
        task = TestingTask.objects.create(production_order=order, status=status)
        TestingTask.objects.filter(pk=task.pk).update(created_at=_aware(created))
        return task

    def _codes(self, response):
        return [task.production_order.code for task in response.context['testing_tasks']]

    def test_default_order_is_pending_then_created_asc(self):
        response = self.client.get(reverse('material_testing:list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['PO-TEST-EARLY', 'PO-TEST-LATE', 'PO-TEST-RUN', 'PO-TEST-DONE', 'PO-TEST-BACK'],
        )
        self.assertContains(response, '配方数量 / 计划产量')
        self.assertContains(response, '生产基地')
        self.assertContains(response, '测试基地甲')
        self.assertContains(response, '37.50 kg')

    def test_column_sort_overrides_default_order(self):
        response = self.client.get(reverse('material_testing:list'), {'sort': 'created_at'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['PO-TEST-BACK', 'PO-TEST-DONE', 'PO-TEST-RUN', 'PO-TEST-EARLY', 'PO-TEST-LATE'],
        )
