"""配色任务的操作员在完成时写入，开始时不写。"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from app_color_center.models import ColorMatchingTask
from app_color_center.services import ColorMatchingTaskService
from app_trial_production.models import ProductionOrder

User = get_user_model()


class ColorOperatorTests(TestCase):
    def setUp(self):
        self.starter = User.objects.create_user(
            username='color_starter', email='color-starter@test.dev', password='x')
        self.finisher = User.objects.create_user(
            username='color_finisher', email='color-finisher@test.dev', password='x')
        self.order = ProductionOrder.objects.create(
            creator=self.starter, code='CC-OP', trial_code='CC-OP',
            status=ProductionOrder.Status.EXTRUDING)
        self.task = ColorMatchingTask.objects.create(
            production_order=self.order, status=ColorMatchingTask.Status.PENDING)

    def test_start_does_not_assign_operator(self):
        ColorMatchingTaskService.start_task(self.task, self.starter)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, ColorMatchingTask.Status.IN_PROGRESS)
        self.assertIsNone(self.task.operator_id)

    def test_complete_records_finisher_even_if_someone_else_started(self):
        ColorMatchingTaskService.start_task(self.task, self.starter)
        self.task.operator = self.starter
        self.task.save(update_fields=['operator'])

        ColorMatchingTaskService.complete_task(self.task, self.finisher)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, ColorMatchingTask.Status.COMPLETED)
        self.assertEqual(self.task.operator_id, self.finisher.pk)
