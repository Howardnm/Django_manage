"""浏览器标签标题：注册表、对象字段、page_title 优先级。"""

import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app_project.models import Project
from app_raw_material.models import Supplier
from common_utils.page_titles import DEFAULT_TITLE, resolve_title

User = get_user_model()

TITLE = re.compile(r'<title>(.*?)</title>', re.S)


def title_of(response):
    match = TITLE.search(response.content.decode())
    return match.group(1).strip() if match else ''


class ResolveTitleTests(TestCase):
    def test_static_entry(self):
        self.assertEqual(resolve_title('project_list', {}), '项目进度管理')

    def test_object_field(self):
        project = type('P', (), {'name': '门板项目'})()
        self.assertEqual(
            resolve_title('project_detail', {'project': project}),
            '门板项目',
        )

    def test_blank_optional_field_is_dropped(self):
        material = type('M', (), {'name': '玻纤', 'model_name': ''})()
        self.assertEqual(
            resolve_title('raw_material_detail', {'material': material}),
            '玻纤',
        )

    def test_missing_variable_falls_back(self):
        self.assertEqual(resolve_title('project_detail', {}), DEFAULT_TITLE)

    def test_page_title_beats_registry(self):
        self.assertEqual(
            resolve_title('project_list', {'page_title': '供应商详情: 巴斯夫'}),
            '供应商详情: 巴斯夫',
        )

    def test_blank_page_title_does_not_hide_registry(self):
        self.assertEqual(resolve_title('project_list', {'page_title': '  '}), '项目进度管理')

    def test_unknown_view_falls_back(self):
        self.assertEqual(resolve_title('not_a_page', {}), DEFAULT_TITLE)
        self.assertEqual(resolve_title(None, {}), DEFAULT_TITLE)


class RenderedTitleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(
            username='title_admin', email='title@test.local', password='x',
        )
        cls.project = Project.objects.create(
            code='TTL-1', name='标签项目', manager=cls.user,
        )
        cls.supplier = Supplier.objects.create(name='巴斯夫')

    def setUp(self):
        self.client.force_login(self.user)

    def test_project_list_uses_page_heading(self):
        response = self.client.get(reverse('project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(title_of(response), '项目进度管理')

    def test_project_edit_uses_project_name(self):
        response = self.client.get(reverse('project_edit', args=[self.project.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(title_of(response), '编辑项目: 标签项目')

    def test_project_detail_uses_project_name(self):
        response = self.client.get(reverse('project_detail', args=[self.project.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(title_of(response), '标签项目')

    def test_page_title_context_is_not_overridden(self):
        response = self.client.get(reverse('raw_supplier_detail', args=[self.supplier.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(title_of(response), '供应商详情: 巴斯夫')
