"""注塑任务列表：默认未注塑在前，同状态按创建时间正序。"""
from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app_mold_injection.models import InjectionTask
from app_trial_production.models import ProductionOrder
from app_user.models import Subsidiary

User = get_user_model()


def _aware(value):
    return timezone.make_aware(value)


class InjectionTaskListOrderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='injection-list', email='injection-list@test.dev', password='x',
        )
        self.client.force_login(self.user)
        self.base = Subsidiary.objects.create(name='注塑基地甲')

        # 默认顺序：未注塑按创建时间正序，已完成即使更早也排在后面。
        self._task('LATE', InjectionTask.Status.PENDING, datetime(2026, 1, 5, 8))
        self._task(
            'EARLY', InjectionTask.Status.PENDING, datetime(2026, 1, 3, 8),
            production_base=self.base, quantity_planned='37.50',
            injection_temperature=220,
            injection_pretreatment='80℃烘干 4h',
        )
        self._task('DONE', InjectionTask.Status.COMPLETED, datetime(2026, 1, 1, 8))

    def _task(self, code, status, created, production_base=None, quantity_planned='25.00',
              injection_temperature=None, injection_pretreatment=''):
        order = ProductionOrder.objects.create(
            creator=self.user,
            code=f'PO-INJ-{code}',
            status=ProductionOrder.Status.INJECTION_MOLDING,
            production_base=production_base,
            quantity_planned=quantity_planned,
            injection_temperature=injection_temperature,
            injection_pretreatment=injection_pretreatment,
        )
        task = InjectionTask.objects.create(production_order=order, status=status)
        InjectionTask.objects.filter(pk=task.pk).update(created_at=_aware(created))
        return task

    def _codes(self, response):
        return [task.production_order.code for task in response.context['injection_tasks']]

    def test_default_order_is_pending_then_created_asc(self):
        response = self.client.get(reverse('mold_injection:task_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['PO-INJ-EARLY', 'PO-INJ-LATE', 'PO-INJ-DONE'],
        )
        self.assertContains(response, '配方数量 / 计划产量')
        self.assertContains(response, '生产基地')
        self.assertContains(response, '注塑基地甲')
        self.assertContains(response, '37.50 kg')
        self.assertContains(response, '注塑温度')
        self.assertContains(response, '注塑前处理')
        self.assertContains(response, '220℃')
        self.assertContains(response, '80℃烘干 4h')

    def test_column_sort_overrides_default_order(self):
        response = self.client.get(reverse('mold_injection:task_list'), {'sort': 'created_at'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self._codes(response),
            ['PO-INJ-DONE', 'PO-INJ-EARLY', 'PO-INJ-LATE'],
        )
