from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from app_material.models import MaterialLibrary, MaterialType, MetricCategory, TestConfig
from app_quality.forms import QualityFieldDefinitionForm, QualityStandardItemForm
from app_quality.models import (
    FieldAppliesTo, FieldDataType, QualityConfig, QualityFieldDefinition, QualityStandard,
    QualityStandardFieldValue, QualityStandardItem, QualityStandardVersion, StandardType, VersionStatus,
)
from app_quality.services import (
    QualityServiceError, apply_workflow_result, compare_versions, ensure_field_rows, open_draft, submit_version,
)
from app_repository.models import Customer
from app_user.models import ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService
from app_workflow.models import WorkflowDefinition, WorkflowInstance

User = get_user_model()


class QualityFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = MetricCategory.objects.create(name='力学性能', order=1)
        cls.number_config = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527', unit='MPa', data_type='NUMBER')
        cls.material_type = MaterialType.objects.create(name='工程塑料')
        role = UserRole.objects.create(code='QA', name='质量')
        group = RoleGroup.objects.create(code='QA_TEAM', name='质量组')
        group.roles.add(role)
        cfg = ModuleAccessConfig.objects.create(
            module_code='quality', module_name='成品质量标准',
            enforce_dept_isolation=False, enforce_group_isolation=False)
        cfg.role_groups.add(group)
        IdentityService.invalidate_cache()
        cls.role = role

    def setUp(self):
        self.user = self._user('qa')
        self.material = MaterialLibrary.objects.create(
            grade_name='QA-100', sap_material_code='SAP-QA-100', category=self.material_type, creator=self.user)
        self.customer = Customer.objects.create(company_name='延锋', customer_code='C001')

    def _user(self, username):
        user = User.objects.create_user(username=username, email=f'{username}@test.dev', password='x')
        user.user_type = self.role
        user.save()
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label='app_quality'))
        return user

    def _standard(self, **kwargs):
        data = {
            'material': self.material,
            'standard_type': StandardType.INTERNAL,
            'created_by': self.user,
        }
        data.update(kwargs)
        return QualityStandard.objects.create(**data)

    def _version(self, standard, number, status, **kwargs):
        return QualityStandardVersion.objects.create(
            standard=standard, version_no=number, status=status, created_by=self.user, **kwargs)


class StandardConstraintTests(QualityFixture):
    def test_internal_standard_rejects_customer(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._standard(customer=self.customer)

    def test_customer_standard_requires_customer(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._standard(standard_type=StandardType.CUSTOMER, customer=None)

    def test_one_internal_standard_per_material(self):
        self._standard()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._standard()

    def test_customer_standards_split_by_customer(self):
        other = Customer.objects.create(company_name='华阳', customer_code='C002')
        self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        self._standard(standard_type=StandardType.CUSTOMER, customer=other)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)


class DraftAndApprovalTests(QualityFixture):
    def _definition(self):
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        QualityConfig.objects.update_or_create(pk=1, defaults={'approval_workflow': definition})
        return definition

    def test_first_draft_includes_active_fields_only(self):
        QualityFieldDefinition.objects.create(
            name='抽样数', code='sample_size', data_type=FieldDataType.NUMBER, applies_to=FieldAppliesTo.BOTH)
        QualityFieldDefinition.objects.create(
            name='停用项', code='retired', is_active=False, applies_to=FieldAppliesTo.BOTH)
        QualityFieldDefinition.objects.create(
            name='仅客户', code='customer_note', applies_to=FieldAppliesTo.CUSTOMER)
        standard = self._standard()
        draft = open_draft(standard, self.user)
        codes = set(draft.field_values.values_list('field__code', flat=True))
        self.assertEqual(codes, {'sample_size'})

    def test_new_draft_copies_current_and_adds_new_field(self):
        kept = QualityFieldDefinition.objects.create(name='抽样数', code='sample_size', data_type=FieldDataType.NUMBER)
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        standard.current_version = current
        standard.save(update_fields=['current_version'])
        QualityStandardItem.objects.create(
            version=current, test_config=self.number_config,
            target_value=Decimal('10'), min_value=Decimal('8'), max_value=Decimal('12'))
        QualityStandardFieldValue.objects.create(version=current, field=kept, value_number=Decimal('3'))
        QualityFieldDefinition.objects.create(name='备注', code='note', data_type=FieldDataType.TEXT)

        draft = open_draft(standard, self.user)
        self.assertEqual(draft.version_no, 2)
        copied = draft.items.get()
        self.assertEqual(copied.target_value, Decimal('10'))
        self.assertEqual(draft.field_values.get(field=kept).value_number, Decimal('3'))
        self.assertTrue(draft.field_values.filter(field__code='note', value_text='').exists())

    def test_inactive_empty_field_is_not_copied(self):
        retired = QualityFieldDefinition.objects.create(name='停用项', code='retired', is_active=False)
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        standard.current_version = current
        standard.save(update_fields=['current_version'])
        QualityStandardFieldValue.objects.create(version=current, field=retired, value_text='')
        draft = open_draft(standard, self.user)
        self.assertFalse(draft.field_values.filter(field=retired).exists())

    def test_pending_standard_cannot_be_edited(self):
        standard = self._standard()
        self._version(standard, 1, VersionStatus.PENDING)
        with self.assertRaises(QualityServiceError):
            open_draft(standard, self.user)

    def test_required_field_blocks_submit(self):
        field = QualityFieldDefinition.objects.create(name='抽样数', code='sample_size', is_required=True)
        standard = self._standard()
        draft = open_draft(standard, self.user)
        self.assertIn('抽样数', submit_message(draft, self.user))
        draft.refresh_from_db()
        self.assertEqual(draft.status, VersionStatus.DRAFT)
        self.assertTrue(field.is_required)

    def test_submit_without_workflow_is_rejected(self):
        QualityConfig.objects.update_or_create(pk=1, defaults={'approval_workflow': None})
        standard = self._standard()
        draft = open_draft(standard, self.user)
        with self.assertRaises(QualityServiceError):
            submit_version(draft, self.user, '首版发布')

    def test_approval_replaces_current_and_rejection_keeps_it(self):
        definition = self._definition()
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        standard.current_version = current
        pending = self._version(standard, 2, VersionStatus.PENDING)
        instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        standard.workflow_instance = instance
        standard.save(update_fields=['current_version', 'workflow_instance'])

        apply_workflow_result(pending.pk, 'ROLLBACK')
        standard.refresh_from_db()
        pending.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(pending.status, VersionStatus.REJECTED)
        self.assertEqual(current.status, VersionStatus.CURRENT)
        self.assertIsNone(standard.workflow_instance_id)
        self.assertEqual(standard.current_version_id, current.pk)

        pending.status = VersionStatus.PENDING
        pending.save(update_fields=['status'])
        standard.workflow_instance = instance
        standard.save(update_fields=['workflow_instance'])
        apply_workflow_result(pending.pk, 'DONE')
        standard.refresh_from_db()
        pending.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(pending.status, VersionStatus.CURRENT)
        self.assertEqual(current.status, VersionStatus.SUPERSEDED)
        self.assertEqual(standard.current_version_id, pending.pk)
        self.assertIsNone(standard.workflow_instance_id)

    def test_compare_reports_item_and_field_changes(self):
        field = QualityFieldDefinition.objects.create(name='抽样数', code='sample_size', data_type=FieldDataType.NUMBER)
        standard = self._standard()
        left = self._version(standard, 1, VersionStatus.SUPERSEDED)
        right = self._version(standard, 2, VersionStatus.CURRENT)
        QualityStandardItem.objects.create(version=left, test_config=self.number_config, target_value=Decimal('1'))
        QualityStandardItem.objects.create(version=right, test_config=self.number_config, target_value=Decimal('2'))
        QualityStandardFieldValue.objects.create(version=left, field=field, value_number=Decimal('1'))
        QualityStandardFieldValue.objects.create(version=right, field=field, value_number=Decimal('5'))
        diff = compare_versions(left, right)
        self.assertEqual(diff['item_rows'][0]['change'], '修改')
        self.assertEqual(diff['field_rows'][0]['change'], '修改')
        self.assertEqual(diff['field_rows'][0]['right'], Decimal('5'))

    def test_deactivated_field_stays_on_old_version(self):
        field = QualityFieldDefinition.objects.create(name='抽样数', code='sample_size', data_type=FieldDataType.NUMBER)
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        standard.current_version = current
        standard.save(update_fields=['current_version'])
        QualityStandardFieldValue.objects.create(version=current, field=field, value_number=Decimal('4'))
        field.is_active = False
        field.save(update_fields=['is_active'])
        self.assertEqual(current.field_values.get().display_value, Decimal('4'))
        draft = open_draft(standard, self.user)
        self.assertEqual(draft.field_values.get().value_number, Decimal('4'))
        newer = QualityFieldDefinition.objects.create(name='新字段', code='fresh')
        ensure_field_rows(draft)
        self.assertTrue(draft.field_values.filter(field=newer).exists())

    def test_submit_starts_workflow_and_locks_standard(self):
        definition = self._definition()
        standard = self._standard()
        draft = open_draft(standard, self.user)

        def fake_start(definition, started_by, related_object=None, context_data=None, callback_config=None):
            self.assertEqual(callback_config['args']['version_pk'], draft.pk)
            return WorkflowInstance.objects.create(definition=definition, started_by=started_by, content_object=related_object)

        with patch('app_quality.services.WorkflowService.start', side_effect=fake_start):
            submit_version(draft, self.user, '首版发布')
        draft.refresh_from_db()
        standard.refresh_from_db()
        self.assertEqual(draft.status, VersionStatus.PENDING)
        self.assertEqual(standard.workflow_instance_id, draft.workflow_instance_id)
        self.assertEqual(definition.pk, standard.workflow_instance.definition_id)


def submit_message(draft, user):
    try:
        submit_version(draft, user, '因为要改')
    except QualityServiceError as exc:
        return str(exc)
    return ''


class FormAndAccessTests(QualityFixture):
    def test_number_limit_cannot_be_reversed(self):
        form = QualityStandardItemForm(data={
            'test_config': self.number_config.pk,
            'target_value': '10',
            'min_value': '12',
            'max_value': '8',
            'target_value_text': '',
            'min_value_text': '',
            'max_value_text': '',
            'remark': '',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('下限不能大于上限', form.non_field_errors()[0])

    def test_referenced_field_code_is_frozen(self):
        field = QualityFieldDefinition.objects.create(name='抽样数', code='sample_size')
        standard = self._standard()
        version = self._version(standard, 1, VersionStatus.DRAFT)
        QualityStandardFieldValue.objects.create(version=version, field=field, value_text='1')
        form = QualityFieldDefinitionForm(data={
            'name': '抽样数', 'code': 'sample_qty', 'data_type': FieldDataType.TEXT,
            'applies_to': FieldAppliesTo.BOTH, 'options': '', 'unit': '', 'order': 0,
            'is_required': '', 'is_active': 'on',
        }, instance=field)
        self.assertFalse(form.is_valid())
        self.assertIn('code', form.errors)

    def test_quality_permission_does_not_follow_material_module(self):
        outsider = User.objects.create_user(username='outsider', email='o@test.dev', password='x')
        self.client.force_login(outsider)
        response = self.client.get(reverse('quality_standard_list'))
        self.assertNotEqual(response.status_code, 200)

    def test_owner_can_open_list_and_other_user_cannot_edit(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('quality_standard_list'))
        self.assertEqual(response.status_code, 200)
        standard = self._standard()
        other = self._user('other')
        self.client.force_login(other)
        response = self.client.get(reverse('quality_standard_edit', args=[standard.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('permission_denied'))
