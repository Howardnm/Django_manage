from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

from app_basic_research.models import ResearchProjectNode


@receiver([post_save, post_delete], sender=ResearchProjectNode)
def update_research_project_status_fields(sender, instance, **kwargs):
    _update_project_current_stage(instance.project)


def _update_project_current_stage(project):
    """重算项目上的冗余字段。

    分母是本项目 round=1 且计入进度的节点数，分子是其中已完成的个数。
    当前阶段取顺序上第一个未开始、进行中或暂停的节点。
    """
    all_nodes = list(project.nodes.select_related('stage').order_by('order'))

    current_node = next(
        (n for n in all_nodes if n.status in ('PENDING', 'DOING', 'PAUSED')),
        None,
    )
    if current_node is None and all_nodes:
        current_node = all_nodes[-1]

    new_stage = current_node.stage if current_node else None
    new_remark = (current_node.remark or '') if current_node else ''

    base_nodes = [
        n for n in all_nodes if n.round == 1 and n.stage.counts_progress
    ]
    total = len(base_nodes)
    done_count = sum(1 for n in base_nodes if n.status == 'DONE')
    new_percent = int((done_count / total) * 100) if total else 0
    if new_percent > 100:
        new_percent = 100

    new_is_terminated = any(n.status == 'TERMINATED' for n in all_nodes)

    update_fields = []
    if project.current_stage_id != (new_stage.pk if new_stage else None):
        project.current_stage = new_stage
        update_fields.append('current_stage')
    if project.progress_percent != new_percent:
        project.progress_percent = new_percent
        update_fields.append('progress_percent')
    if project.is_terminated != new_is_terminated:
        project.is_terminated = new_is_terminated
        update_fields.append('is_terminated')

    new_remark = new_remark[:190]
    if project.latest_remark != new_remark:
        project.latest_remark = new_remark
        update_fields.append('latest_remark')

    if update_fields:
        project.save(update_fields=update_fields)
