"""色粉页粘贴识别接口。只读，不写库。"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app_raw_material.models import RawMaterial, RawMaterialType
from app_user.models import Department, ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService

from app_color_center.tests.test_bom_save import BOMSaveBase

User = get_user_model()


class ColorBomPasteViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        role = UserRole.objects.create(code='COLOR_PASTE', name='配色粘贴')
        group = RoleGroup.objects.create(code='Color_Paste', name='配色粘贴组')
        group.roles.add(role)

        for code, name in (
            # 写侧已并入 color_center（ColorCenterWriteMixin 删除），
            # 若这里仍写 color_center.write，get_module_config 会命中兜底 → fail-closed
            ('color_center', '材料配色中心'),
            ('raw_material_picker', '原材料搜索选择器'),
        ):
            cfg = ModuleAccessConfig.objects.create(
                module_code=code, module_name=name,
                enforce_dept_isolation=False, enforce_group_isolation=False,
                # 与生产回填值一致（apply_isolation_presets 的 F 步）
                edit_mode='open',
            )
            cfg.role_groups.add(group)
        IdentityService.invalidate_cache()

        dept = Department.objects.create(name='配色粘贴部')
        cls.writer = cls._make_user('paste_writer', role, dept, 'change_colormatchingtask')
        cls.viewer = cls._make_user('paste_viewer', role, dept, 'view_colormatchingtask')

        category = RawMaterialType.objects.create(name='粘贴色粉', code='PASTE_PIGMENT', order=9)
        cls.material = RawMaterial.objects.create(
            name='炭黑', warehouse_code='CC-PASTE-100', category=category,
        )

    @staticmethod
    def _make_user(username, role, dept, *codenames):
        user = User.objects.create_user(
            username=username, email=f'{username}@test.dev', password='x')
        user.user_type = role
        user.department = dept
        user.save()
        if codenames:
            from django.contrib.auth.models import Permission
            perms = Permission.objects.filter(
                codename__in=codenames, content_type__app_label='app_color_center')
            user.user_permissions.add(*perms)
        return user

    def _post(self, text):
        return self.client.post(
            reverse('color_center:bom_paste'),
            data=json.dumps({'text': text}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            HTTP_ACCEPT='application/json',
        )

    def test_anonymous_is_rejected(self):
        response = self._post('CC-PASTE-100\t炭黑\t1.25')
        self.assertEqual(response.status_code, 302)

    def test_view_only_is_rejected(self):
        self.client.force_login(self.viewer)
        response = self._post('CC-PASTE-100\t炭黑\t1.25')
        self.assertEqual(response.status_code, 403)

    def test_writer_matches_sap_and_writes_nothing(self):
        self.client.force_login(self.writer)
        before = RawMaterial.objects.count()
        response = self._post('CC-PASTE-100\t别的名字\t1.25')
        self.assertEqual(response.status_code, 200)
        row = response.json()['rows'][0]
        self.assertEqual(row['method'], 'sap_exact')
        self.assertEqual(row['percentage'], '1.25')
        self.assertEqual(row['match']['value'], self.material.pk)
        self.assertEqual(RawMaterial.objects.count(), before)
        self.assertFalse(RawMaterial.objects.filter(name='别的名字').exists())


class ColorBomPasteButtonTests(BOMSaveBase):
    """可编辑的色粉表单才挂粘贴板。只读卡片另有复制。"""

    def test_readonly_card_copies_grams(self):
        self.raw.warehouse_code = 'CC-COPY-1'
        self.raw.save(update_fields=['warehouse_code'])
        fields = self._entry_fields(0, self.raw.pk)
        fields['entries-0-percentage'] = '1'
        saved = self._post_bom(total_forms=1, entry_fields=fields)
        self.assertEqual(saved.status_code, 302)

        page = self.client.get(self._project_url(), {
            'stage': 'RND', 'round': '1', 'formula_id': self.formula.pk,
        })
        self.assertNotContains(page, 'id="bom-form"')
        self.assertContains(page, '复制到粘贴板')
        self.assertEqual(page.context['bom_clipboard_text'], 'CC-COPY-1\t炭黑 CB-01\t1')

        editing = self.client.get(self._project_url(), {
            'stage': 'RND', 'round': '1', 'formula_id': self.formula.pk, 'edit': '1',
        })
        self.assertNotContains(editing, '复制到粘贴板')

    def test_writable_form_includes_paste_modal(self):
        self.client.force_login(self.writer)
        response = self.client.get(self._project_url(), {
            'stage': 'RND', 'round': '1', 'formula_id': self.formula.pk,
        })
        self.assertContains(response, '导入粘贴板')
        self.assertContains(response, 'data-max-decimals="3"')
        self.assertContains(response, reverse('color_center:bom_paste'))
        self.assertContains(response, "input[name$='-percentage']")
