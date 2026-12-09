"""三个维度列表的「背景图」列。

有未删除的 BACKGROUND 附件显示「已上传」，没有或已软删显示「未上传」。
状态来自 queryset 上的 Exists，不按行再查附件表。
"""
import re

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from app_attachment.models import Attachment
from app_material.models.material import (
    ApplicationScenario,
    MaterialCharacteristic,
    MaterialType,
)

User = get_user_model()
ATTACHMENT_TABLE = Attachment._meta.db_table


class BackgroundColumnTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(
            username='bg-admin', email='bg@test.dev', password='x')

    def setUp(self):
        self.client.force_login(self.user)

    def _attach(self, obj, *, is_deleted=False):
        return Attachment.objects.create(
            content_type=ContentType.objects.get_for_model(obj),
            object_id=obj.pk,
            file='bg.png',
            category='BACKGROUND',
            is_deleted=is_deleted,
        )

    def _row(self, html, name):
        for tr in re.findall(r'<tr\b.*?</tr>', html, flags=re.S):
            if name in tr:
                return tr
        self.fail(f'列表里没有 {name} 这一行')

    def _assert_column(self, url_name, uploaded_name, plain_name, deleted_name):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        uploaded = self._row(html, uploaded_name)
        plain = self._row(html, plain_name)
        deleted = self._row(html, deleted_name)
        self.assertIn('已上传', uploaded)
        self.assertNotIn('未上传', uploaded)
        self.assertIn('未上传', plain)
        self.assertNotIn('已上传', plain)
        self.assertIn('未上传', deleted)
        self.assertNotIn('已上传', deleted)

        # 分页的 COUNT 和当页 SELECT 各最多带一次 EXISTS，不能按行再查。
        attachment_sqls = [
            q['sql'] for q in ctx.captured_queries if ATTACHMENT_TABLE in q['sql']
        ]
        self.assertLessEqual(len(attachment_sqls), 2, attachment_sqls)
        for sql in attachment_sqls:
            self.assertIn('EXISTS', sql.upper())

    def test_type_list(self):
        uploaded = MaterialType.objects.create(name='类型-有图')
        MaterialType.objects.create(name='类型-无图')
        deleted = MaterialType.objects.create(name='类型-软删')
        self._attach(uploaded)
        self._attach(deleted, is_deleted=True)
        self._assert_column('type_list', '类型-有图', '类型-无图', '类型-软删')

    def test_characteristic_list(self):
        uploaded = MaterialCharacteristic.objects.create(name='特征-有图')
        MaterialCharacteristic.objects.create(name='特征-无图')
        deleted = MaterialCharacteristic.objects.create(name='特征-软删')
        self._attach(uploaded)
        self._attach(deleted, is_deleted=True)
        self._assert_column(
            'characteristic_list', '特征-有图', '特征-无图', '特征-软删')

    def test_scenario_list(self):
        uploaded = ApplicationScenario.objects.create(name='场景-有图')
        ApplicationScenario.objects.create(name='场景-无图')
        deleted = ApplicationScenario.objects.create(name='场景-软删')
        self._attach(uploaded)
        self._attach(deleted, is_deleted=True)
        self._assert_column('scenario_list', '场景-有图', '场景-无图', '场景-软删')
