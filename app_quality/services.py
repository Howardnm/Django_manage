"""质量标准的草稿、提交和版本对比。视图只负责收参和调用这里。"""

from django.db import transaction
from django.db.models import Q

from app_quality.models import (
    FieldAppliesTo, FieldDataType, QualityConfig, QualityFieldDefinition,
    QualityStandard, QualityStandardFieldValue, QualityStandardVersion, VersionStatus,
)
from app_workflow.services import WorkflowService


class QualityServiceError(Exception):
    """调用方用 messages 展示的业务错误。"""


def field_has_value(field_value):
    if field_value.field.data_type == FieldDataType.NUMBER:
        return field_value.value_number is not None
    return bool((field_value.value_text or '').strip())


def applicable_fields(standard_type):
    return QualityFieldDefinition.objects.filter(
        is_active=True,
    ).filter(Q(applies_to=FieldAppliesTo.BOTH) | Q(applies_to=standard_type))


def _next_version_no(standard):
    last = standard.versions.order_by('-version_no').values_list('version_no', flat=True).first()
    return (last or 0) + 1


def _clone_rows(draft, current):
    for item in current.items.all():
        item.pk = None
        item.version = draft
        item.save()

    copied_field_ids = set()
    for field_value in current.field_values.select_related('field'):
        # 已停用、而且现行版也没填值的字段，不带进新草稿。
        if not field_value.field.is_active and not field_has_value(field_value):
            continue
        field_value.pk = None
        field_value.version = draft
        field_value.save()
        copied_field_ids.add(field_value.field_id)

    missing = applicable_fields(draft.standard.standard_type).exclude(pk__in=copied_field_ids)
    QualityStandardFieldValue.objects.bulk_create([
        QualityStandardFieldValue(version=draft, field=field) for field in missing
    ])


def ensure_field_rows(version):
    """草稿补上目录里新启用、且还没有行的字段。已有行不动。"""
    if version.status != VersionStatus.DRAFT:
        return
    existing = set(version.field_values.values_list('field_id', flat=True))
    missing = applicable_fields(version.standard.standard_type).exclude(pk__in=existing)
    QualityStandardFieldValue.objects.bulk_create([
        QualityStandardFieldValue(version=version, field=field) for field in missing
    ])


@transaction.atomic
def open_draft(standard, user):
    """拿到可编辑草稿。已有草稿直接返回；审批中拒绝再开。"""
    if standard.workflow_instance_id or standard.versions.filter(status=VersionStatus.PENDING).exists():
        raise QualityServiceError('该标准正在审批，不能编辑。')
    existing = standard.versions.filter(status=VersionStatus.DRAFT).select_related('standard').first()
    if existing:
        return existing

    draft = QualityStandardVersion.objects.create(
        standard=standard,
        version_no=_next_version_no(standard),
        status=VersionStatus.DRAFT,
        created_by=user,
    )
    if standard.current_version_id:
        _clone_rows(draft, standard.current_version)
    else:
        QualityStandardFieldValue.objects.bulk_create([
            QualityStandardFieldValue(version=draft, field=field)
            for field in applicable_fields(standard.standard_type)
        ])
    return draft


def missing_required_fields(version):
    names = []
    for field_value in version.field_values.select_related('field'):
        field = field_value.field
        if field.is_active and field.is_required and not field_has_value(field_value):
            names.append(field.name)
    return names


@transaction.atomic
def submit_version(version, user, change_reason):
    reason = (change_reason or '').strip()
    if version.status != VersionStatus.DRAFT:
        raise QualityServiceError('只有草稿可以提交审批。')
    if version.standard.workflow_instance_id:
        raise QualityServiceError('该标准正在审批，不能再次提交。')
    if not reason:
        raise QualityServiceError('请填写变更原因。')
    missing = missing_required_fields(version)
    if missing:
        raise QualityServiceError('以下必填字段还没有值：' + '、'.join(missing))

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
        item.target_value, item.min_value, item.max_value,
        item.target_value_text, item.min_value_text, item.max_value_text, item.remark,
    )


def compare_versions(left, right):
    """只返回有差异的行。"""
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
            'left_target': old.display_target if old else '',
            'right_target': new.display_target if new else '',
            'left_min': old.display_min if old else '',
            'right_min': new.display_min if new else '',
            'left_max': old.display_max if old else '',
            'right_max': new.display_max if new else '',
            'sort': (sample.test_config.category.order, sample.test_config.order),
        })
    item_rows.sort(key=lambda row: row['sort'])

    left_fields = {value.field_id: value for value in left.field_values.select_related('field')}
    right_fields = {value.field_id: value for value in right.field_values.select_related('field')}
    field_rows = []
    for field_id in set(left_fields) | set(right_fields):
        old = left_fields.get(field_id)
        new = right_fields.get(field_id)
        if old and new and (old.value_number, old.value_text) == (new.value_number, new.value_text):
            continue
        sample = new or old
        if old and not new:
            change = '删除'
        elif new and not old:
            change = '新增'
        else:
            change = '修改'
        field_rows.append({
            'name': sample.field.name,
            'change': change,
            'left': old.display_value if old else '',
            'right': new.display_value if new else '',
            'sort': (sample.field.order, sample.field.pk),
        })
    field_rows.sort(key=lambda row: row['sort'])
    return {'item_rows': item_rows, 'field_rows': field_rows}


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
