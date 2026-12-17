"""挤出任务列表默认排序：状态、排期、客户交期、创建时间。"""
from datetime import datetime, date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app_trial_production.models import ExtrusionTask, ProductionOrder
from app_user.models import Subsidiary

User = get_user_model()


def _aware(value):
    return timezone.make_aware(value)


class ExtrusionTaskListOrderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='extrusion-list', email='extrusion-list@test.dev', password='x',
        )
        self.client.force_login(self.user)
        self.base = Subsidiary.objects.create(name='列表基地甲')

        # 期望顺序：同为待生产时，排期早的在前；排期相同按交期（空交期最后），再按创建时间。
        # 挤出中、已完成即使排期更早，也排在待生产之后。
        self.tasks = {
            'D': self._task(
                'D', ExtrusionTask.Status.PENDING, datetime(2026, 3, 1, 8), date(2026, 4, 1), datetime(2026, 1, 1, 8),
                production_base=self.base, quantity_planned='37.50',
            ),
            'C': self._task('C', ExtrusionTask.Status.PENDING, datetime(2026, 3, 1, 8), date(2026, 4, 1), datetime(2026, 1, 5, 8)),
            'B': self._task('B', ExtrusionTask.Status.PENDING, datetime(2026, 3, 1, 8), date(2026, 4, 10), datetime(2026, 1, 3, 8)),
            'A': self._task('A', ExtrusionTask.Status.PENDING, datetime(2026, 3, 2, 8), date(2026, 4, 1), datetime(2026, 1, 2, 8)),
            'E': self._task('E', ExtrusionTask.Status.PENDING, datetime(2026, 3, 1, 8), None, datetime(2026, 1, 4, 8)),
            'F': self._task('F', ExtrusionTask.Status.IN_PROGRESS, datetime(2026, 1, 1, 8), date(2026, 1, 1), datetime(2026, 1, 7, 8)),
            'G': self._task('G', ExtrusionTask.Status.COMPLETED, datetime(2026, 1, 1, 8), date(2026, 1, 1), datetime(2026, 1, 6, 8)),
        }

    def _task(self, code, status, scheduled, due, created, production_base=None, quantity_planned='25.00'):
        order = ProductionOrder.objects.create(
            creator=self.user,
            code=f'TP-LIST-{code}',
            status=ProductionOrder.Status.ACCEPTED,
            extrusion_scheduled_date=_aware(scheduled),
            customer_due_date=due,
            production_base=production_base,
            quantity_planned=quantity_planned,
        )
        task = ExtrusionTask.objects.create(production_order=order, status=status)
        ExtrusionTask.objects.filter(pk=task.pk).update(created_at=_aware(created))
        return task

    def _codes(self, response):
        return [task.production_order.code for task in response.context['tasks']]

    def test_default_order_is_status_then_schedule_then_due_then_created(self):
        response = self.client.get(reverse('trial_extrusion_task_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['TP-LIST-D', 'TP-LIST-C', 'TP-LIST-B', 'TP-LIST-E', 'TP-LIST-A', 'TP-LIST-F', 'TP-LIST-G'],
        )
        self.assertContains(response, '排期')
        self.assertContains(response, '2026-03-01 08:00')
        self.assertNotContains(response, '开始时间')
        self.assertContains(response, '配方数量 / 计划产量')
        self.assertContains(response, '生产基地')
        self.assertContains(response, '列表基地甲')
        self.assertContains(response, '37.50 kg')
        self.assertNotContains(response, '完成时间')

    def test_column_sort_overrides_default_order(self):
        response = self.client.get(reverse('trial_extrusion_task_list'), {'sort': 'created_at'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['TP-LIST-D', 'TP-LIST-A', 'TP-LIST-B', 'TP-LIST-E', 'TP-LIST-C', 'TP-LIST-G', 'TP-LIST-F'],
        )
