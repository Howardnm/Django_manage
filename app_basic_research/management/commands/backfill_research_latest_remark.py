from django.core.management.base import BaseCommand

from app_basic_research.models import ResearchProject
from app_basic_research.utils.signals import resolve_latest_remark, select_progress_anchor


class Command(BaseCommand):
    help = '回填基础研究最新进展：当前节点备注为空时用上一节点，两边都空则跳过'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='只统计将更新的项目，不写库',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        seen = 0
        updated = 0

        for project in ResearchProject.objects.all().iterator():
            seen += 1
            nodes = list(project.nodes.select_related('stage').order_by('order'))
            remark = resolve_latest_remark(nodes, select_progress_anchor(nodes))
            if remark is None or project.latest_remark == remark:
                continue
            updated += 1
            if not dry_run:
                ResearchProject.objects.filter(pk=project.pk).update(latest_remark=remark)

        verb = '将更新' if dry_run else '已更新'
        self.stdout.write(self.style.SUCCESS(
            f'回填完成！共处理 {seen} 个项目，{verb} {updated} 个。'
        ))
