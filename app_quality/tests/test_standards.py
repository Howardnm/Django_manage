from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from app_material.models import MaterialLibrary, MaterialType, MetricCategory, TestConfig
from app_quality.forms import QualityStandardItemForm, QualityStandardVersionForm
from app_quality.models import (
    QualityConfig, QualityStandard, QualityStandardItem, QualityStandardVersion, StandardType, VersionStatus,
)
from app_quality.services import (
    QualityServiceError, apply_workflow_result, compare_versions, open_draft, snapshot_fields, submit_version,
)
from app_repository.models import Customer
from app_user.models import ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService
from app_workflow.models import WorkflowDefinition, WorkflowInstance
from app_workflow.utils import related_object_router, workflow_feature_registry

User = get_user_model()


class QualityFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = MetricCategory.objects.create(name='力学性能', order=1)
        cls.number_config = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527', condition='国标小样',
            unit='MPa', data_type='NUMBER')
        cls.select_config = TestConfig.objects.create(
            category=category, name='阻燃等级', standard='GB/T 2408', unit='级',
            data_type='SELECT', options_config='HB,V-0')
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
            grade_name='QA-100', sap_material_code='SAP-QA-100', category=self.material_type,
            material_color_name='耀夜黑', creator=self.user)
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
    def test_internal_standard_can_keep_customer(self):
        standard = self._standard(customer=self.customer)
        self.assertEqual(standard.customer_id, self.customer.pk)
        self.assertEqual(standard.identity_key, f'I:{self.material.pk}:{self.customer.pk}')

    def test_internal_standards_split_by_customer(self):
        other = Customer.objects.create(company_name='华阳', customer_code='C002')
        self._standard()
        self._standard(customer=self.customer)
        self._standard(customer=other)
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


class DraftAndHistoryTests(QualityFixture):
    def _definition(self):
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        QualityConfig.objects.update_or_create(pk=1, defaults={'approval_workflow': definition})
        return definition

    def test_first_draft_prefills_package_fields(self):
        standard = self._standard()
        draft = open_draft(standard, self.user)
        self.assertEqual(draft.product_category, '工程塑料')
        self.assertEqual(draft.package_product_name, 'QA-100')
        self.assertEqual(draft.package_color, '耀夜黑')
        self.assertEqual(draft.package_customer_name, '')
        self.assertEqual(draft.package_customer_code, '')
        self.assertEqual(draft.rohs_standard, QualityStandardVersion.ROHS_STANDARD_DEFAULT)
        self.assertEqual(draft.reach_standard, QualityStandardVersion.REACH_STANDARD_DEFAULT)
        self.assertEqual(draft.appearance_requirement, QualityStandardVersion.APPEARANCE_REQUIREMENT_DEFAULT)
        self.assertEqual(draft.injection_requirement, QualityStandardVersion.INJECTION_REQUIREMENT_DEFAULT)
        self.assertEqual(draft.other_process_requirement, QualityStandardVersion.OTHER_PROCESS_REQUIREMENT_DEFAULT)

        self.customer.short_name = '延锋简称'
        self.customer.save(update_fields=['short_name'])
        customer_standard = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        customer_draft = open_draft(customer_standard, self.user)
        self.assertEqual(customer_draft.package_customer_name, '延锋简称')
        self.assertEqual(customer_draft.package_customer_code, '')

        self.customer.short_name = ''
        self.customer.save(update_fields=['short_name'])
        internal_with_customer = self._standard(customer=self.customer)
        internal_draft = open_draft(internal_with_customer, self.user)
        self.assertEqual(internal_draft.package_customer_name, '延锋')
        self.assertEqual(internal_draft.package_customer_code, '')

    def test_new_draft_copies_all_snapshot_fields_and_items(self):
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        current.technical_code = 'T-001'
        current.k3_code = 'K3-001'
        current.drying_condition = '120℃, 4h'
        current.injection_requirement = '注塑成型温度 230-245℃'
        current.appearance_requirement = '均匀、光滑、无连粒、杂质'
        current.deodorization_required = True
        current.rohs_required = True
        current.rohs_standard = 'ROHS 管控规范'
        current.inner_bag_used = True
        current.package_bag = '参考包装确认书；赛特 PP 蓝字包装袋'
        current.package_product_name = '产品 A'
        current.save()
        QualityStandardItem.objects.create(
            version=current, test_config=self.number_config,
            value=Decimal('10'), min_value=Decimal('8'), max_value=Decimal('12'))
        standard.current_version = current
        standard.save(update_fields=['current_version'])

        draft = open_draft(standard, self.user)
        self.assertEqual(draft.version_no, 2)
        for field in snapshot_fields():
            self.assertEqual(getattr(draft, field.name), getattr(current, field.name), field.name)
        self.assertEqual(draft.items.count(), 1)
        copied = draft.items.get()
        self.assertEqual(copied.test_config_id, self.number_config.pk)
        self.assertEqual(copied.value, Decimal('10'))
        self.assertEqual(copied.min_value, Decimal('8'))

    def test_pending_standard_cannot_be_edited(self):
        standard = self._standard()
        self._version(standard, 1, VersionStatus.PENDING)
        with self.assertRaises(QualityServiceError):
            open_draft(standard, self.user)

    def test_submit_requires_change_reason(self):
        self._definition()
        standard = self._standard()
        draft = open_draft(standard, self.user)
        with self.assertRaises(QualityServiceError):
            submit_version(draft, self.user, '   ')
        draft.refresh_from_db()
        self.assertEqual(draft.status, VersionStatus.DRAFT)

    def test_approval_replaces_current_and_rejection_keeps_it(self):
        definition = self._definition()
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT, technical_code='旧')
        standard.current_version = current
        pending = self._version(standard, 2, VersionStatus.PENDING, technical_code='新')
        instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        standard.workflow_instance = instance
        standard.save(update_fields=['current_version', 'workflow_instance'])

        apply_workflow_result(pending.pk, 'ROLLBACK')
        standard.refresh_from_db()
        pending.refresh_from_db()
        current.refresh_from_db()
        self.assertEqual(pending.status, VersionStatus.REJECTED)
        self.assertEqual(current.status, VersionStatus.CURRENT)
        self.assertEqual(standard.current_version.technical_code, '旧')
        self.assertIsNone(standard.workflow_instance_id)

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

    def test_compare_reports_scalar_fields_and_items(self):
        standard = self._standard()
        left = self._version(
            standard, 1, VersionStatus.SUPERSEDED,
            technical_code='T-OLD', drying_condition='旧烘料', deodorization_required=False)
        right = self._version(
            standard, 2, VersionStatus.CURRENT,
            technical_code='T-NEW', drying_condition='新烘料', deodorization_required=True)
        QualityStandardItem.objects.create(
            version=left, test_config=self.number_config, value=Decimal('1'))
        QualityStandardItem.objects.create(
            version=right, test_config=self.number_config, value=Decimal('2'))

        diff = compare_versions(left, right)
        changed_names = {row['name'] for row in diff['field_changes']}
        self.assertIn('技术编号', changed_names)
        self.assertIn('烘料条件', changed_names)
        self.assertIn('烘料除味', changed_names)
        deodorization = next(row for row in diff['field_changes'] if row['name'] == '烘料除味')
        self.assertEqual(deodorization['left'], '否')
        self.assertEqual(deodorization['right'], '是')
        self.assertEqual(diff['item_rows'][0]['change'], '修改')
        self.assertEqual(diff['item_rows'][0]['left_value'], Decimal('1'))
        self.assertEqual(diff['item_rows'][0]['right_value'], Decimal('2'))

    def test_submit_starts_workflow_and_locks_standard(self):
        definition = self._definition()
        standard = self._standard()
        draft = open_draft(standard, self.user)

        def fake_start(definition, started_by, related_object=None, context_data=None, callback_config=None):
            self.assertEqual(callback_config['args']['version_pk'], draft.pk)
            return WorkflowInstance.objects.create(
                definition=definition, started_by=started_by, content_object=related_object)

        with patch('app_quality.services.WorkflowService.start', side_effect=fake_start):
            submit_version(draft, self.user, '首版发布')
        draft.refresh_from_db()
        standard.refresh_from_db()
        self.assertEqual(draft.status, VersionStatus.PENDING)
        self.assertEqual(standard.workflow_instance_id, draft.workflow_instance_id)
        self.assertEqual(definition.pk, standard.workflow_instance.definition_id)


class FormAndAccessTests(QualityFixture):
    def _item_data(self, **overrides):
        data = {
            'test_config': self.number_config.pk,
            'value': '10',
            'value_text': '',
            'min_value': '8',
            'max_value': '12',
            'min_value_text': '',
            'max_value_text': '',
            'remark': '',
        }
        data.update(overrides)
        return data

    def test_number_limit_cannot_be_reversed(self):
        form = QualityStandardItemForm(data=self._item_data(min_value='12', max_value='8'))
        self.assertFalse(form.is_valid())
        self.assertIn('下限不能大于上限', form.non_field_errors()[0])

    def test_select_type_values_go_to_text_and_metadata_columns(self):
        form = QualityStandardItemForm(data=self._item_data(
            test_config=self.select_config.pk, value_select='V-0',
            min_value='', max_value='', value=''))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['value_text'], 'V-0')
        self.assertIsNone(form.cleaned_data['value'])

    def test_item_standard_display(self):
        item = QualityStandardItem(
            test_config=self.number_config, min_value=Decimal('1.05'), max_value=Decimal('1.08'))
        self.assertEqual(item.standard_display, '1.05~1.08')
        item = QualityStandardItem(test_config=self.number_config, value=Decimal('18'), min_value=Decimal('18'))
        self.assertEqual(item.standard_display, '≥18')
        item = QualityStandardItem(test_config=self.number_config, min_value=Decimal('18'))
        self.assertEqual(item.standard_display, '≥18')

    def _edit_post(self, draft, **overrides):
        form = QualityStandardVersionForm(instance=draft)
        data = {}
        for name in form.fields:
            value = form[name].value()
            if isinstance(value, bool):
                if value:
                    data[name] = 'on'
                continue
            data[name] = '' if value is None else str(value)
        for name in QualityStandardVersionForm.REQUIRED_TEXT_FIELDS:
            if not str(data.get(name, '')).strip():
                data[name] = '已填'
        data.update({
            'items-TOTAL_FORMS': '7',
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '0',
            'items-MAX_NUM_FORMS': '1000',
        })
        data.update(overrides)
        return data

    def test_save_draft_redirects_to_detail(self):
        self.client.force_login(self.user)
        standard = self._standard()
        draft = open_draft(standard, self.user)
        draft.technical_code = '旧编号'
        draft.save(update_fields=['technical_code'])

        response = self.client.post(
            reverse('quality_standard_edit', args=[standard.material_id, standard.pk]),
            self._edit_post(draft, action='save', technical_code='新编号'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.technical_code, '新编号')
        self.assertEqual(draft.status, VersionStatus.DRAFT)

    def test_edit_page_requires_process_other_and_package_text(self):
        self.client.force_login(self.user)
        standard = self._standard()
        draft = open_draft(standard, self.user)
        page = self.client.get(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]))
        self.assertContains(page, 'data-required-label="烘料条件"')
        self.assertContains(page, 'data-required-label="客户编码"')
        self.assertContains(page, '请填写')

        response = self.client.post(
            reverse('quality_standard_edit', args=[standard.material_id, standard.pk]),
            self._edit_post(draft, action='save', drying_condition='   ', package_customer_code=''))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '请填写烘料条件。')
        self.assertContains(response, '请填写客户编码。')
        draft.refresh_from_db()
        self.assertEqual(draft.drying_condition, '')

    def _current(self, standard, technical_code='T-001'):
        current = self._version(standard, 1, VersionStatus.CURRENT, technical_code=technical_code)
        QualityStandardItem.objects.create(
            version=current, test_config=self.number_config,
            value=Decimal('10'), min_value=Decimal('8'), max_value=Decimal('12'))
        standard.current_version = current
        standard.save(update_fields=['current_version'])
        return current

    def _change_post(self, current, **overrides):
        data = self._edit_post(current, **overrides)
        data.update({
            'items-TOTAL_FORMS': '1',
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '0',
            'items-MAX_NUM_FORMS': '1000',
            'items-0-id': '',
            'items-0-test_config': str(self.number_config.pk),
            'items-0-value': '10',
            'items-0-value_text': '',
            'items-0-min_value': '8',
            'items-0-max_value': '12',
            'items-0-min_value_text': '',
            'items-0-max_value_text': '',
            'items-0-condition': '',
            'items-0-remark': '',
            'items-0-DELETE': '',
        })
        data.update(overrides)
        return data

    def test_change_page_does_not_create_draft(self):
        self.client.force_login(self.user)
        standard = self._standard()
        self._current(standard)
        before = QualityStandardVersion.objects.count()

        response = self.client.get(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'T-001')
        self.assertContains(response, '拉伸强度')
        self.assertEqual(QualityStandardVersion.objects.count(), before)
        self.assertNotContains(response, '删除草稿')

    def test_save_change_creates_draft_without_touching_current(self):
        self.client.force_login(self.user)
        standard = self._standard()
        current = self._current(standard)

        response = self.client.post(
            reverse('quality_standard_edit', args=[standard.material_id, standard.pk]),
            self._change_post(current, action='save', technical_code='新编号'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertEqual(standard.versions.filter(status=VersionStatus.DRAFT).count(), 1)
        draft = standard.versions.get(status=VersionStatus.DRAFT)
        self.assertEqual(draft.technical_code, '新编号')
        self.assertEqual(draft.items.count(), 1)
        current.refresh_from_db()
        self.assertEqual(current.technical_code, 'T-001')
        self.assertEqual(current.items.count(), 1)
        self.assertNotEqual(draft.items.get().pk, current.items.get().pk)

    def test_invalid_change_does_not_create_draft(self):
        self.client.force_login(self.user)
        standard = self._standard()
        current = self._current(standard)

        response = self.client.post(
            reverse('quality_standard_edit', args=[standard.material_id, standard.pk]),
            self._change_post(current, action='save', **{
                'items-0-min_value': '12',
                'items-0-max_value': '8',
            }))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '下限不能大于上限')
        self.assertFalse(standard.versions.filter(status=VersionStatus.DRAFT).exists())

    def test_failed_submit_rolls_back_saved_draft(self):
        self.client.force_login(self.user)
        standard = self._standard()
        draft = open_draft(standard, self.user)
        draft.technical_code = '旧编号'
        draft.save(update_fields=['technical_code'])

        response = self.client.post(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]), self._edit_post(
            draft, action='submit', technical_code='新编号', change_reason='   '))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '请填写变更原因。')
        draft.refresh_from_db()
        self.assertEqual(draft.technical_code, '旧编号')
        self.assertEqual(draft.status, VersionStatus.DRAFT)
        self.assertFalse(WorkflowInstance.objects.exists())

    def test_submit_saves_and_locks_in_one_step(self):
        self.client.force_login(self.user)
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        QualityConfig.objects.update_or_create(pk=1, defaults={'approval_workflow': definition})
        standard = self._standard()
        draft = open_draft(standard, self.user)
        draft.technical_code = '旧编号'
        draft.save(update_fields=['technical_code'])

        def fake_start(definition, started_by, related_object=None, context_data=None, callback_config=None):
            return WorkflowInstance.objects.create(
                definition=definition, started_by=started_by, content_object=related_object)

        with patch('app_quality.services.WorkflowService.start', side_effect=fake_start):
            response = self.client.post(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]), self._edit_post(
                draft, action='submit', technical_code='新编号', change_reason='首版发布'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        draft.refresh_from_db()
        standard.refresh_from_db()
        self.assertEqual(draft.technical_code, '新编号')
        self.assertEqual(draft.status, VersionStatus.PENDING)
        self.assertEqual(standard.workflow_instance_id, draft.workflow_instance_id)
        self.assertEqual(standard.workflow_instance.definition_id, definition.pk)

    def test_list_groups_standards_by_material(self):
        self.client.force_login(self.user)
        self._standard()
        self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        other = MaterialLibrary.objects.create(
            grade_name='QA-200', sap_material_code='SAP-QA-200', category=self.material_type,
            creator=self.user)
        self._standard(material=other)

        response = self.client.get(reverse('quality_standard_list'))

        self.assertEqual(response.status_code, 200)
        rows = {row['material_id']: row for row in response.context['materials']}
        self.assertEqual(set(rows), {self.material.pk, other.pk})
        self.assertEqual(rows[self.material.pk]['standard_count'], 2)
        self.assertEqual(rows[self.material.pk]['customer_count'], 1)
        self.assertNotContains(response, '延锋')

    def _list(self, **params):
        self.client.force_login(self.user)
        response = self.client.get(reverse('quality_standard_list'), params)
        self.assertEqual(response.status_code, 200)
        rows = {row['material_id']: row for row in response.context['materials']}
        return response, rows

    def _adopt(self, standard, **kwargs):
        version = self._version(standard, kwargs.pop('version_no', 1), kwargs.pop('status', VersionStatus.CURRENT), **kwargs)
        if version.status == VersionStatus.CURRENT:
            standard.current_version = version
            standard.save(update_fields=['current_version'])
        return version

    def test_list_shows_representative_k3_and_category(self):
        internal = self._standard()
        self._version(internal, 1, VersionStatus.SUPERSEDED, k3_code='OLD', product_category='旧类别')
        self._adopt(internal, version_no=2, k3_code='K3-INT', product_category='PP')
        self._version(internal, 3, VersionStatus.DRAFT, k3_code='DRAFT-K3', product_category='草稿类别')
        customer_standard = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        self._adopt(customer_standard, k3_code='K3-INT', product_category='客户料')

        _response, rows = self._list()

        row = rows[self.material.pk]
        self.assertEqual(row['k3_display'], 'K3-INT')
        self.assertEqual(row['category_display'], 'PP、客户料')
        self.assertNotIn('OLD', row['k3_display'])
        self.assertNotIn('DRAFT-K3', row['k3_display'])
        self.assertNotIn('旧类别', row['category_display'])
        self.assertNotIn('草稿类别', row['category_display'])

    def test_list_uses_latest_version_when_nothing_is_current(self):
        standard = self._standard()
        self._version(standard, 1, VersionStatus.SUPERSEDED, k3_code='OLD')
        self._version(standard, 2, VersionStatus.DRAFT, k3_code='DRAFT-K3', product_category='')

        _response, rows = self._list()

        row = rows[self.material.pk]
        self.assertEqual(row['k3_display'], 'DRAFT-K3')
        self.assertEqual(row['category_display'], '工程塑料')

    def test_list_filters_k3_category_and_customer_separately(self):
        internal = self._standard()
        self._adopt(internal, k3_code='AAA', product_category='PP-EPDM')
        self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        other_customer = Customer.objects.create(company_name='华阳', customer_code='C002', short_name='华阳搜索')
        other = MaterialLibrary.objects.create(
            grade_name='QA-200', sap_material_code='SAP-OTHER', category=self.material_type,
            creator=self.user)
        other_standard = self._standard(material=other, standard_type=StandardType.CUSTOMER, customer=other_customer)
        self._adopt(other_standard, k3_code='AAA', product_category='另一类')
        pigment = MaterialType.objects.create(name='色母')
        blank = MaterialLibrary.objects.create(
            grade_name='QA-300', sap_material_code='SAP-BLANK', category=pigment, creator=self.user)
        self._standard(material=blank)

        by_k3, k3_rows = self._list(k3='AAA')
        self.assertEqual(set(k3_rows), {self.material.pk, other.pk})
        self.assertEqual(k3_rows[self.material.pk]['standard_count'], 2)

        _by_category, category_rows = self._list(product_category='PP-EPDM')
        self.assertEqual(set(category_rows), {self.material.pk})

        _by_type, type_rows = self._list(product_category='色母')
        self.assertEqual(set(type_rows), {blank.pk})
        self.assertEqual(type_rows[blank.pk]['category_display'], '色母')
        self.assertEqual(type_rows[blank.pk]['k3_display'], '—')

        _by_material_type, material_type_rows = self._list(product_category='工程塑料')
        self.assertIn(self.material.pk, material_type_rows)
        self.assertNotIn(blank.pk, material_type_rows)

        _by_customer, customer_rows = self._list(customer='延锋')
        self.assertEqual(set(customer_rows), {self.material.pk})
        self.assertEqual(customer_rows[self.material.pk]['standard_count'], 2)

        _by_code, code_rows = self._list(customer='C002')
        self.assertEqual(set(code_rows), {other.pk})
        _by_short, short_rows = self._list(customer='华阳搜索')
        self.assertEqual(set(short_rows), {other.pk})

        _both, both_rows = self._list(k3='AAA', customer='延锋')
        self.assertEqual(set(both_rows), {self.material.pk})

        self.assertContains(by_k3, 'placeholder="K3 编码"')
        self.assertContains(by_k3, 'placeholder="产品类别"')
        self.assertContains(by_k3, 'placeholder="客户名称 / 编码"')
        self.assertContains(by_k3, 'class="fw-bold text-primary"')
        self.assertContains(by_k3, 'AAA')

    def test_list_search_keeps_wildcards(self):
        standard = self._standard()
        self._adopt(standard, k3_code='99.06.20.32000090')
        other = MaterialLibrary.objects.create(
            grade_name='QA-200', sap_material_code='SAP-OTHER', category=self.material_type,
            creator=self.user)
        self._standard(material=other)

        _by_sap, sap_rows = self._list(q='SAP-QA-*')
        self.assertEqual(set(sap_rows), {self.material.pk})

        _by_k3, k3_rows = self._list(k3='99.06*')
        self.assertEqual(set(k3_rows), {self.material.pk})

    def test_list_status_badges_follow_approval_label(self):
        current_standard = self._standard()
        self._adopt(current_standard)
        locked = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        self._adopt(locked)
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        locked.workflow_instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        locked.save(update_fields=['workflow_instance'])

        response, rows = self._list()

        self.assertEqual(rows[self.material.pk]['status_badges'], [
            {'label': '审批中', 'css_class': 'bg-yellow-lt'},
            {'label': '现行', 'css_class': 'bg-green-lt'},
        ])
        self.assertContains(response, 'badge bg-yellow-lt')
        self.assertContains(response, 'badge bg-green-lt')
        self.assertNotContains(response, '现行 2')

        alone = MaterialLibrary.objects.create(
            grade_name='QA-200', sap_material_code='SAP-QA-200', category=self.material_type,
            creator=self.user)
        pending_only = self._standard(material=alone)
        self._adopt(pending_only)
        pending_only.workflow_instance = WorkflowInstance.objects.create(
            definition=definition, started_by=self.user)
        pending_only.save(update_fields=['workflow_instance'])
        inactive = MaterialLibrary.objects.create(
            grade_name='QA-300', sap_material_code='SAP-QA-300', category=self.material_type,
            creator=self.user)
        self._standard(material=inactive)
        self._standard(material=inactive, standard_type=StandardType.CUSTOMER, customer=self.customer)

        _response, rows = self._list()
        self.assertEqual(rows[alone.pk]['status_badges'], [
            {'label': '审批中', 'css_class': 'bg-yellow-lt'},
        ])
        self.assertEqual(rows[inactive.pk]['status_badges'], [
            {'label': '未生效 2', 'css_class': 'bg-secondary-lt'},
        ])

    def test_material_page_lists_customers_without_versions(self):
        self.client.force_login(self.user)
        internal = self._standard()
        current = self._version(internal, 1, VersionStatus.CURRENT)
        internal.current_version = current
        internal.save(update_fields=['current_version'])
        customer_standard = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)

        response = self.client.get(reverse('quality_standard_material', args=[self.material.pk]))

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        internal_url = reverse('quality_standard_detail', args=[internal.material_id, internal.pk])
        customer_url = reverse('quality_standard_detail', args=[customer_standard.material_id, customer_standard.pk])
        self.assertLess(body.index(internal_url), body.index(customer_url))
        self.assertContains(response, '延锋')
        self.assertNotContains(response, 'V1')
        self.assertNotContains(response, '变更履历')

        filtered = self.client.get(
            reverse('quality_standard_material', args=[self.material.pk]),
            {'customer': self.customer.pk})
        self.assertContains(filtered, customer_url)
        self.assertNotContains(filtered, internal_url)

        missing = MaterialLibrary.objects.create(
            grade_name='QA-300', sap_material_code='SAP-QA-300', category=self.material_type,
            creator=self.user)
        self.assertEqual(
            self.client.get(reverse('quality_standard_material', args=[missing.pk])).status_code,
            404)

    def test_material_page_shows_representative_fields_and_filters(self):
        self.client.force_login(self.user)
        internal = self._standard()
        self._version(
            internal, 1, VersionStatus.SUPERSEDED,
            k3_code='OLD', product_category='旧类别', technical_code='T-OLD')
        self._adopt(
            internal, version_no=2, k3_code='K3-INT', product_category='PP',
            technical_code='T-2', release_type='TEMPORARY')
        self._version(
            internal, 3, VersionStatus.DRAFT,
            k3_code='DRAFT-K3', product_category='草稿类别', technical_code='T-DRAFT')
        bare = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        other = Customer.objects.create(company_name='华阳', customer_code='C002')
        draft_only = self._standard(customer=other)
        self._version(draft_only, 1, VersionStatus.SUPERSEDED, k3_code='OLD-2', product_category='不要')
        self._version(draft_only, 2, VersionStatus.DRAFT, k3_code='NEW-2', product_category='  ', technical_code='T-NEW')

        url = reverse('quality_standard_material', args=[self.material.pk])
        internal_url = reverse('quality_standard_detail', args=[internal.material_id, internal.pk])
        bare_url = reverse('quality_standard_detail', args=[bare.material_id, bare.pk])
        draft_url = reverse('quality_standard_detail', args=[draft_only.material_id, draft_only.pk])
        response = self.client.get(url)

        self.assertContains(response, 'K3-INT')
        self.assertContains(response, 'PP')
        self.assertContains(response, 'T-2')
        self.assertContains(response, '临时')
        self.assertContains(response, 'NEW-2')
        self.assertContains(response, 'T-NEW')
        self.assertContains(response, '工程塑料')
        self.assertNotContains(response, 'OLD')
        self.assertNotContains(response, 'DRAFT-K3')
        self.assertNotContains(response, '草稿类别')
        self.assertNotContains(response, '不要')
        self.assertNotContains(response, 'V2')
        self.assertContains(response, 'class="fw-bold text-primary"')
        self.assertContains(response, 'badge bg-green-lt')
        self.assertContains(response, 'placeholder="K3 编码"')
        self.assertContains(response, 'placeholder="产品类别"')

        by_k3 = self.client.get(url, {'k3': 'K3-*'})
        self.assertContains(by_k3, internal_url)
        self.assertNotContains(by_k3, bare_url)
        self.assertNotContains(by_k3, draft_url)

        by_category = self.client.get(url, {'product_category': 'PP'})
        self.assertContains(by_category, internal_url)
        self.assertNotContains(by_category, bare_url)

        by_type = self.client.get(url, {'product_category': '工程塑料'})
        self.assertNotContains(by_type, internal_url)
        self.assertContains(by_type, bare_url)
        self.assertContains(by_type, draft_url)

        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        internal.workflow_instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        internal.save(update_fields=['workflow_instance'])
        locked = self.client.get(url)
        self.assertContains(locked, 'badge bg-yellow-lt')
        pending = self.client.get(url, {'status': 'pending'})
        self.assertContains(pending, internal_url)
        self.assertNotContains(pending, bare_url)
        current = self.client.get(url, {'status': 'current'})
        self.assertNotContains(current, internal_url)
        self.assertContains(current, '没有符合条件的标准')

    def test_workflow_router_points_at_submitted_version(self):
        standard = self._standard()
        version = self._version(standard, 1, VersionStatus.PENDING)

        expected = reverse(
            'quality_standard_detail', args=[standard.material_id, standard.pk],
        ) + f'?version={version.pk}'
        self.assertEqual(related_object_router.resolve(version), expected)
        self.assertEqual(related_object_router.get_person(version), self.user)
        self.assertFalse(workflow_feature_registry.allow_return(version))

    def test_detail_shows_requested_version_not_current(self):
        self.client.force_login(self.user)
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        pending = self._version(standard, 2, VersionStatus.PENDING)
        standard.current_version = current
        standard.save(update_fields=['current_version'])

        shown = self.client.get(
            reverse('quality_standard_detail', args=[standard.material_id, standard.pk]),
            {'version': pending.pk},
        )
        self.assertContains(shown, 'V2 · 审批中')
        self.assertNotContains(shown, 'V1 · 现行')

        default = self.client.get(
            reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertContains(default, 'V1 · 现行')
        self.assertNotContains(default, 'V2 · 审批中')
        history_url = reverse(
            'quality_standard_detail', args=[standard.material_id, standard.pk],
        ) + f'?version={pending.pk}'
        self.assertContains(default, history_url)
        self.assertContains(default, '查看详细')

    def test_history_compare_puts_older_on_the_left(self):
        self.client.force_login(self.user)
        standard = self._standard()
        older = self._version(standard, 1, VersionStatus.SUPERSEDED)
        current = self._version(standard, 2, VersionStatus.CURRENT)
        newer = self._version(standard, 3, VersionStatus.DRAFT)
        standard.current_version = current
        standard.save(update_fields=['current_version'])

        detail = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        compare = reverse('quality_standard_compare', args=[standard.material_id, standard.pk])
        self.assertContains(detail, f'{compare}?left={older.pk}&right={current.pk}')
        self.assertContains(detail, f'{compare}?left={current.pk}&right={newer.pk}')
        self.assertNotContains(detail, f'{compare}?left={current.pk}&right={older.pk}')

        page = self.client.get(compare, {'left': older.pk, 'right': current.pk})
        self.assertContains(page, 'card card-sm mb-2')
        self.assertContains(page, 'table table-sm table-vcenter table-bordered card-table mb-0')
        self.assertContains(page, '<th>项目</th><th>变化</th>')
        self.assertNotContains(page, '左值')
        self.assertNotContains(page, '左最小')

    def test_detail_customer_shows_short_name_without_code(self):
        self.client.force_login(self.user)
        self.customer.short_name = '延锋简称'
        self.customer.save(update_fields=['short_name'])
        standard = self._standard(customer=self.customer)
        self._version(standard, 1, VersionStatus.CURRENT)
        response = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertContains(response, '>延锋简称<')
        self.assertNotContains(response, '>C001')
        self.assertNotContains(response, '>延锋<')

        self.customer.short_name = ''
        self.customer.save(update_fields=['short_name'])
        fallback = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertContains(fallback, '>延锋<')
        self.assertNotContains(fallback, '>C001')

    def test_detail_shows_approval_button_while_locked(self):
        self.client.force_login(self.user)
        standard = self._standard()
        self._version(standard, 1, VersionStatus.CURRENT)
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        standard.workflow_instance = instance
        standard.save(update_fields=['workflow_instance'])

        response = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))

        self.assertContains(response, reverse('workflow_instance_detail', args=[instance.pk]))
        self.assertContains(response, 'btn btn-warning')
        self.assertNotContains(response, '现行版本不可改')

    def test_detail_links_back_to_material(self):
        self.client.force_login(self.user)
        standard = self._standard()
        response = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertContains(response, reverse('quality_standard_material', args=[self.material.pk]))

    def test_detail_rejects_standard_from_another_material(self):
        self.client.force_login(self.user)
        standard = self._standard()
        other = MaterialLibrary.objects.create(
            grade_name='QA-400', sap_material_code='SAP-QA-400', category=self.material_type,
            creator=self.user)
        response = self.client.get(reverse('quality_standard_detail', args=[other.pk, standard.pk]))
        self.assertEqual(response.status_code, 404)

    def test_edit_page_renders_property_card(self):
        self.client.force_login(self.user)
        standard = self._standard()
        open_draft(standard, self.user)
        response = self.client.get(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '性能标准')
        self.assertContains(response, 'quality_test_config')
        self.assertContains(response, 'id_items-TOTAL_FORMS')
        self.assertContains(response, '测试条件/要求')

    def test_quality_permission_does_not_follow_material_module(self):
        outsider = User.objects.create_user(username='outsider', email='o@test.dev', password='x')
        self.client.force_login(outsider)
        response = self.client.get(reverse('quality_standard_list'))
        self.assertNotEqual(response.status_code, 200)
        standard = self._standard()
        response = self.client.get(reverse('quality_standard_material', args=[standard.material_id]))
        self.assertNotEqual(response.status_code, 200)

    def test_owner_can_open_list_and_other_user_cannot_edit(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('quality_standard_list'))
        self.assertEqual(response.status_code, 200)
        standard = self._standard()
        other = self._user('other')
        self.client.force_login(other)
        response = self.client.get(reverse('quality_standard_edit', args=[standard.material_id, standard.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('permission_denied'))


class PrintSheetTests(QualityFixture):
    def test_print_sheet_renders_the_version_on_screen(self):
        self.client.force_login(self.user)
        standard = self._standard(customer=self.customer)
        version = self._version(
            standard, 1, VersionStatus.CURRENT,
            product_category='PP-EPDM-TD20', k3_code='99.06.20.32000090',
            technical_code='T-1', drying_condition='120℃，4h', change_reason='首版',
        )
        standard.current_version = version
        standard.save(update_fields=['current_version'])
        QualityStandardItem.objects.create(
            version=version, test_config=self.number_config,
            min_value=Decimal('18.000'), condition='国标小样', remark='样条')

        detail = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        print_url = reverse('quality_standard_print', args=[standard.material_id, standard.pk])
        self.assertContains(detail, f'{print_url}?version={version.pk}')

        response = self.client.get(print_url, {'version': version.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '产品标准(内控)')
        self.assertContains(response, 'ST/(技)表—011(')
        self.assertContains(response, 'class="ink-red">A/1')
        self.assertContains(response, 'class="label ink-red"')
        self.assertContains(response, '技术编号:')
        self.assertContains(response, 'SAP-QA-100')
        self.assertContains(response, '99.06.20.32000090')
        self.assertContains(response, '延锋')
        self.assertNotContains(response, 'C001')
        self.assertContains(response, '拉伸强度')
        self.assertContains(response, 'class="std-sign">≥</span>18')
        self.assertNotContains(response, '≧18')
        self.assertNotContains(response, '18.000')
        self.assertContains(response, 'saite.png')
        self.assertContains(response, 'class="box is-on"></span>正式')
        self.assertContains(response, '此页是现行版本')
        self.assertContains(response, 'note-line is-current')
        self.assertNotContains(response, '此页不是现行版本')
        self.assertNotContains(response, '正在审批中')
        self.assertNotContains(response, 'class="box is-on"></span>临时')
        self.assertContains(response, '120℃，4h')
        self.assertContains(response, '首版')

    def test_print_old_version_omits_later_history(self):
        self.client.force_login(self.user)
        standard = self._standard()
        old = self._version(
            standard, 1, VersionStatus.SUPERSEDED,
            product_category='旧类别', change_reason='初版')
        self._version(
            standard, 2, VersionStatus.CURRENT,
            product_category='新类别', change_reason='第二版')
        standard.current_version_id = standard.versions.get(version_no=2).pk
        standard.save(update_fields=['current_version'])

        response = self.client.get(
            reverse('quality_standard_print', args=[standard.material_id, standard.pk]),
            {'version': old.pk},
        )
        self.assertContains(response, '旧类别')
        self.assertContains(response, '初版')
        self.assertNotContains(response, '新类别')
        self.assertNotContains(response, '第二版')
        self.assertContains(response, '此页不是现行版本（已替代）')
        self.assertNotContains(response, '正在审批中')

    def test_print_pending_version_warns_it_is_in_approval(self):
        self.client.force_login(self.user)
        standard = self._standard()
        current = self._version(standard, 1, VersionStatus.CURRENT)
        pending = self._version(standard, 2, VersionStatus.PENDING)
        standard.current_version = current
        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        standard.workflow_instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        standard.save(update_fields=['current_version', 'workflow_instance'])

        pending_page = self.client.get(
            reverse('quality_standard_print', args=[standard.material_id, standard.pk]),
            {'version': pending.pk},
        )
        self.assertContains(pending_page, '该标准正在审批中')
        self.assertContains(pending_page, '此页不是现行版本（审批中）')

        current_page = self.client.get(reverse('quality_standard_print', args=[standard.material_id, standard.pk]))
        self.assertContains(current_page, '有比该现行版本更新的版本在审批中')
        self.assertNotContains(current_page, '该标准正在审批中')
        self.assertContains(current_page, '此页是现行版本')
        self.assertNotContains(current_page, '此页不是现行版本')

    def test_customer_standard_uses_customer_title(self):
        self.client.force_login(self.user)
        standard = self._standard(standard_type=StandardType.CUSTOMER, customer=self.customer)
        self._version(standard, 1, VersionStatus.CURRENT, product_category='客户料')
        response = self.client.get(reverse('quality_standard_print', args=[standard.material_id, standard.pk]))
        self.assertContains(response, '产品标准(出货)')
        self.assertNotContains(response, '产品标准(客户)')
        self.assertNotContains(response, '产品标准(内控)')

    def test_print_rejects_standard_from_another_material(self):
        self.client.force_login(self.user)
        standard = self._standard()
        self._version(standard, 1, VersionStatus.CURRENT)
        other = MaterialLibrary.objects.create(
            grade_name='QA-500', sap_material_code='SAP-QA-500', category=self.material_type,
            creator=self.user)
        response = self.client.get(reverse('quality_standard_print', args=[other.pk, standard.pk]))
        self.assertEqual(response.status_code, 404)

    def test_print_without_version_is_404_and_hides_the_button(self):
        self.client.force_login(self.user)
        standard = self._standard()
        detail = self.client.get(reverse('quality_standard_detail', args=[standard.material_id, standard.pk]))
        self.assertNotContains(detail, '打印标准')
        response = self.client.get(reverse('quality_standard_print', args=[standard.material_id, standard.pk]))
        self.assertEqual(response.status_code, 404)

    def test_sign_off_and_decimal_trim(self):
        from app_quality.printing.renderer import QualityStandardSheetRenderer, _trim_decimals
        from app_workflow.models import ApprovalHistory

        self.assertEqual(_trim_decimals('≥18.000'), '≥18')
        self.assertEqual(_trim_decimals('1.050~1.080'), '1.05~1.08')
        self.assertEqual(_trim_decimals('报告值'), '报告值')
        self.assertEqual(_trim_decimals('≥0.000'), '≥0')

        definition = WorkflowDefinition.objects.create(name='质量变更', bpmn_xml='<xml/>', created_by=self.user)
        reviewer = self._user('reviewer')
        reviewer.first_name = '审核人'
        reviewer.save(update_fields=['first_name'])
        approver = self._user('approver')
        approver.first_name = '批准人'
        approver.save(update_fields=['first_name'])
        standard = self._standard()
        version = self._version(standard, 1, VersionStatus.CURRENT, change_reason='发布')
        instance = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        version.workflow_instance = instance
        version.save(update_fields=['workflow_instance'])
        ApprovalHistory.objects.create(instance=instance, approver=self.user, action='REJECT')
        ApprovalHistory.objects.create(instance=instance, approver=reviewer, action='APPROVE')
        ApprovalHistory.objects.create(instance=instance, approver=approver, action='APPROVE')

        history = QualityStandardSheetRenderer(standard, version).get_context_data()['history']
        self.assertEqual(history[0]['reviewer'], '审核人')
        self.assertEqual(history[0]['approver'], '批准人')
        self.assertEqual(history[0]['prepared_by'], 'qa')

        solo = self._user('solo')
        solo.first_name = '仅批准'
        solo.save(update_fields=['first_name'])
        alone = self._version(standard, 2, VersionStatus.PENDING)
        alone_flow = WorkflowInstance.objects.create(definition=definition, started_by=self.user)
        alone.workflow_instance = alone_flow
        alone.save(update_fields=['workflow_instance'])
        ApprovalHistory.objects.create(instance=alone_flow, approver=solo, action='APPROVE')
        alone_history = QualityStandardSheetRenderer(standard, alone).get_context_data()['history']
        self.assertEqual(alone_history[-1]['reviewer'], '')
        self.assertEqual(alone_history[-1]['approver'], '仅批准')
        self.assertEqual(len(alone_history), 2)
