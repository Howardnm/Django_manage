import logging

from app_quality.services import apply_workflow_result

logger = logging.getLogger(__name__)


def handle_standard_change(instance, target_status, **kwargs):
    """流程完成、驳回或取消时由 app_workflow 调用。"""
    version_pk = kwargs.get('version_pk')
    if not version_pk:
        logger.error('质量标准审批回调缺少 version_pk，instance=%s', getattr(instance, 'pk', None))
        return
    try:
        apply_workflow_result(version_pk, target_status)
    except Exception:
        logger.exception(
            '质量标准审批回调失败 instance=%s version=%s status=%s',
            getattr(instance, 'pk', None), version_pk, target_status,
        )
