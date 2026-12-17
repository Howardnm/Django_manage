from django.core.management.base import BaseCommand

from app_project.models import Project
from app_project.utils.signals import resolve_latest_remark, select_progress_anchor


class Command(BaseCommand):
    help = '回填项目最新进展：当前节点备注为空时用上一节点，两边都空则跳过'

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

        for project in Project.objects.all().iterator():
            seen += 1
            nodes = project.nodes.all().order_by('order')
            anchor, _terminated = select_progress_anchor(nodes)
            remark = resolve_latest_remark(nodes, anchor)
            if remark is None or project.latest_remark == remark:
                continue
            updated += 1
            if not dry_run:
                Project.objects.filter(pk=project.pk).update(latest_remark=remark)

        verb = '将更新' if dry_run else '已更新'
        self.stdout.write(self.style.SUCCESS(
            f'回填完成！共处理 {seen} 个项目，{verb} {updated} 个。'
        ))
