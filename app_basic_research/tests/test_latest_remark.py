from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from app_basic_research.models import (
    ResearchCategory,
    ResearchProject,
    ResearchProjectNode,
    ResearchStage,
)

User = get_user_model()


class LatestRemarkFallbackTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(
            username='research_mgr', email='research_mgr@test.local', password='x',
        )
        self.category = ResearchCategory.objects.create(name='配方研究')
        self.stage_a = ResearchStage.objects.create(
            category=self.category, name='立项', order=1,
        )
        self.stage_b = ResearchStage.objects.create(
            category=self.category, name='实验', order=2,
        )

    def _project(self, name):
        return ResearchProject.objects.create(
            name=name, manager=self.manager, category=self.category,
        )

    def _two_nodes(self, project, first_remark='', first_status='DOING'):
        first = ResearchProjectNode.objects.create(
            project=project, stage=self.stage_a, order=1,
            status=first_status, remark=first_remark,
        )
        second = ResearchProjectNode.objects.create(
            project=project, stage=self.stage_b, order=2, status='PENDING',
        )
        return first, second

    def test_done_with_remark_keeps_previous_node_text(self):
        project = self._project('完成带回备注')
        first, second = self._two_nodes(project, first_remark='立项说明')
        first.status = 'DONE'
        first.save()

        project.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse((second.remark or '').strip())
        self.assertEqual(project.current_stage_id, self.stage_b.pk)
        self.assertEqual(project.latest_remark, '立项说明')

    def test_current_remark_wins_over_previous(self):
        project = self._project('当前备注优先')
        first, second = self._two_nodes(project, first_remark='立项说明')
        first.status = 'DONE'
        first.save()
        second.remark = '实验进展'
        second.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '实验进展')

    def test_blank_current_remark_uses_previous(self):
        project = self._project('空白回退')
        first, second = self._two_nodes(project, first_remark='立项说明')
        first.status = 'DONE'
        first.save()
        second.remark = '   '
        second.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '立项说明')

    def test_both_empty_keeps_existing_latest_remark(self):
        project = self._project('空则保留')
        first, second = self._two_nodes(project, first_remark='')
        first.status = 'DONE'
        first.save()
        ResearchProject.objects.filter(pk=project.pk).update(latest_remark='旧进展')
        second.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '旧进展')

    def test_backfill_command_writes_previous_and_dry_run_does_not(self):
        project = self._project('命令回填')
        first, _second = self._two_nodes(project, first_remark='立项说明')
        first.status = 'DONE'
        first.save()
        ResearchProject.objects.filter(pk=project.pk).update(latest_remark='')

        call_command('backfill_research_latest_remark', '--dry-run')
        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '')

        call_command('backfill_research_latest_remark')
        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '立项说明')
