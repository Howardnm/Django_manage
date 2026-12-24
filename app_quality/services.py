"""质量标准的草稿、提交和版本对比。视图只负责收参和调用这里。"""

from django.db import transaction

from app_quality.models import (
    QualityConfig, QualityStandard, QualityStandardVersion, VersionStatus,
)
from app_workflow.services import WorkflowService


class QualityServiceError(Exception):
    """调用方用 messages 展示的业务错误。"""


_VERSION_SYSTEM_FIELDS = {
    'id', 'standard', 'version_no', 'status', 'change_reason',
    'created_by', 'workflow_instance', 'open_key', 'current_key', 'created_at',
}


def snapshot_fields():
    """版本上属于产品标准内容的字段，复制和对比都以它为准，新增字段自动纳入。"""
    return [
        field for field in QualityStandardVersion._meta.concrete_fields
        if field.name not in _VERSION_SYSTEM_FIELDS
    ]


def _next_version_no(standard):
    last = standard.versions.order_by('-version_no').values_list('version_no', flat=True).first()
    return (last or 0) + 1


def _prefill_from_identity(standard):
    material = standard.material
    customer = standard.customer
    return {
        'product_category': material.category.name,
        'package_product_name': material.grade_name,
        'package_color': material.material_color_name,
        'package_customer_name': customer.company_name if customer else '',
        'package_customer_code': (customer.customer_code or '') if customer else '',
        'rohs_standard': QualityStandardVersion.ROHS_STANDARD_DEFAULT,
        'reach_standard': QualityStandardVersion.REACH_STANDARD_DEFAULT,
        'appearance_requirement': QualityStandardVersion.APPEARANCE_REQUIREMENT_DEFAULT,
        'injection_requirement': QualityStandardVersion.INJECTION_REQUIREMENT_DEFAULT,
        'other_process_requirement': QualityStandardVersion.OTHER_PROCESS_REQUIREMENT_DEFAULT,
    }


def _clone_items(current, draft):
    for item in current.items.all():
        item.pk = None
        item.version = draft
        item.save()


def ensure_change_available(standard):
    """审批中或已有草稿时不能再开一版。"""
    if standard.workflow_instance_id or standard.versions.filter(status=VersionStatus.PENDING).exists():
        raise QualityServiceError('该标准正在审批，不能编辑。')
    if standard.versions.filter(status=VersionStatus.DRAFT).exists():
        raise QualityServiceError('已有未提交的草稿。')


def prepare_change(standard, user):
    """下一版的内存草稿，不写库。点保存或提交时才插入。"""
    ensure_change_available(standard)
    current = standard.current_version
    if current is None:
        raise QualityServiceError('没有可编辑的草稿。')
    current = (
        QualityStandardVersion.objects.select_related('standard__material')
        .prefetch_related('items__test_config', 'items__test_config__category')
        .get(pk=current.pk)
    )
    draft = QualityStandardVersion(
        standard=standard,
        version_no=_next_version_no(standard),
        status=VersionStatus.DRAFT,
        created_by=user,
    )
    for field in snapshot_fields():
        setattr(draft, field.name, getattr(current, field.name))
    return draft, list(current.items.all())


@transaction.atomic
def open_draft(standard, user):
    """拿到可编辑草稿。已有草稿直接返回；审批中拒绝再开。"""
    if standard.workflow_instance_id or standard.versions.filter(status=VersionStatus.PENDING).exists():
        raise QualityServiceError('该标准正在审批，不能编辑。')
    existing = standard.versions.filter(status=VersionStatus.DRAFT).select_related('standard').first()
    if existing:
        return existing

    current = standard.current_version
    attrs = {
        'standard': standard,
        'version_no': _next_version_no(standard),
        'status': VersionStatus.DRAFT,
        'created_by': user,
    }
    if current is not None:
        current = QualityStandardVersion.objects.select_related('standard__material').get(pk=current.pk)
        for field in snapshot_fields():
            attrs[field.name] = getattr(current, field.name)
    else:
        attrs.update(_prefill_from_identity(standard))

    draft = QualityStandardVersion.objects.create(**attrs)
    if current is not None:
        _clone_items(current, draft)
    return draft


@transaction.atomic
def submit_version(version, user, change_reason):
    reason = (change_reason or '').strip()
    if version.status != VersionStatus.DRAFT:
        raise QualityServiceError('只有草稿可以提交审批。')
    if version.standard.workflow_instance_id:
        raise QualityServiceError('该标准正在审批，不能再次提交。')
    if not reason:
        raise QualityServiceError('请填写变更原因。')

    config = QualityConfig.load()
    if not config.approval_workflow_id:
        raise QualityServiceError('尚未配置标准变更审批流程，请联系管理员。')

    version.change_reason = reason
    version.status = VersionStatus.PENDING
    version.save(update_fields=['change_reason', 'status'])

    instance = WorkflowService.start(
        definition=config.approval_workflow,
        started_by=user,
        related_object=version,
        context_data={
            'standard_id': version.standard_id,
            'version_no': version.version_no,
            'grade_name': version.standard.material.grade_name,
            'standard_type': version.standard.get_standard_type_display(),
        },
        callback_config={
            'handler': 'app_quality.workflow_handlers.handle_standard_change',
            'args': {'version_pk': version.pk},
        },
    )
    version.workflow_instance = instance
    version.save(update_fields=['workflow_instance'])
    standard = version.standard
    standard.workflow_instance = instance
    standard.save(update_fields=['workflow_instance', 'updated_at'])
    return instance


@transaction.atomic
def delete_draft(version):
    if version.status != VersionStatus.DRAFT:
        raise QualityServiceError('只能删除草稿。')
    standard = version.standard
    if standard.workflow_instance_id:
        raise QualityServiceError('该标准正在审批，不能删除草稿。')
    version.delete()
    if not standard.current_version_id and not standard.versions.exists():
        standard.delete()
        return None
    return standard


def _item_signature(item):
    return (
        item.value, item.min_value, item.max_value,
        item.value_text, item.min_value_text, item.max_value_text,
        item.condition, item.remark,
    )


def _format_version_value(field, value):
    if isinstance(value, bool):
        return '是' if value else '否'
    if value is None or (isinstance(value, str) and not value.strip()):
        return '—'
    if getattr(field, 'choices', None):
        return str(dict(field.flatchoices).get(value, value))
    return str(value)


def compare_versions(left, right):
    """对比两个版本：所有产品标准字段 + 性能标准行，只返回有差异的项。"""
    field_changes = []
    for field in snapshot_fields():
        old = getattr(left, field.name)
        new = getattr(right, field.name)
        if old == new:
            continue
        field_changes.append({
            'name': str(field.verbose_name),
            'left': _format_version_value(field, old),
            'right': _format_version_value(field, new),
        })

    left_items = {
        item.test_config_id: item
        for item in left.items.select_related('test_config', 'test_config__category')
    }
    right_items = {
        item.test_config_id: item
        for item in right.items.select_related('test_config', 'test_config__category')
    }
    item_rows = []
    for config_id in set(left_items) | set(right_items):
        old = left_items.get(config_id)
        new = right_items.get(config_id)
        if old and new and _item_signature(old) == _item_signature(new):
            continue
        sample = new or old
        if old and not new:
            change = '删除'
        elif new and not old:
            change = '新增'
        else:
            change = '修改'
        item_rows.append({
            'name': str(sample.test_config),
            'change': change,
            'left_value': old.display_value if old else '',
            'right_value': new.display_value if new else '',
            'left_min': old.display_min if old else '',
            'right_min': new.display_min if new else '',
            'left_max': old.display_max if old else '',
            'right_max': new.display_max if new else '',
            'sort': (sample.test_config.category.order, sample.test_config.order),
        })
    item_rows.sort(key=lambda row: row['sort'])
    return {'field_changes': field_changes, 'item_rows': item_rows}


def apply_workflow_result(version_pk, target_status):
    """审批结束。通过则替换现行版；驳回或取消只作废提交的那一版。"""
    with transaction.atomic():
        version = QualityStandardVersion.objects.select_for_update().filter(pk=version_pk).first()
        if version is None:
            return
        standard = QualityStandard.objects.select_for_update().get(pk=version.standard_id)
        if target_status == 'DONE' and version.status != VersionStatus.CURRENT:
            (QualityStandardVersion.objects
             .filter(standard=standard, status=VersionStatus.CURRENT)
             .exclude(pk=version.pk)
             .update(status=VersionStatus.SUPERSEDED, current_key=None, open_key=None))
            version.status = VersionStatus.CURRENT
            version.save(update_fields=['status'])
            standard.current_version = version
        elif target_status in ('ROLLBACK', 'CANCELED') and version.status == VersionStatus.PENDING:
            version.status = VersionStatus.REJECTED
            version.save(update_fields=['status'])
        standard.workflow_instance = None
        standard.save(update_fields=['workflow_instance', 'current_version', 'updated_at'])
