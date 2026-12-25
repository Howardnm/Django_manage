"""测试组合包：创建人、至少一项、更新不改创建人。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app_material.models import MetricCategory, TestConfig, TestConfigPackage

User = get_user_model()


class TestConfigPackageViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        category = MetricCategory.objects.create(name='力学性能', order=1)
        cls.item_a = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527', order=1,
        )
        cls.item_b = TestConfig.objects.create(
            category=category, name='弯曲强度', standard='ISO 178', order=2,
        )
        cls.user = User.objects.create_user(
            username='pkg-admin', email='pkg-admin@test.dev', password='x',
        )
        cls.user.is_superuser = True
        cls.user.save(update_fields=['is_superuser'])
        cls.other = User.objects.create_user(
            username='pkg-other', email='pkg-other@test.dev', password='x',
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_create_sets_creator_and_items(self):
        response = self.client.post(reverse('test_config_package_add'), {
            'name': '常规力学',
            'test_configs': [self.item_a.pk, self.item_b.pk],
        })
        self.assertRedirects(response, reverse('test_config_package_list'))
        package = TestConfigPackage.objects.get(name='常规力学')
        self.assertEqual(package.creator, self.user)
        self.assertEqual(
            set(package.test_configs.values_list('pk', flat=True)),
            {self.item_a.pk, self.item_b.pk},
        )

    def test_create_without_items_does_not_save(self):
        response = self.client.post(reverse('test_config_package_add'), {'name': '空包'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(TestConfigPackage.objects.filter(name='空包').exists())
        self.assertContains(response, '请至少选择一个测试项目')

    def test_update_keeps_creator(self):
        package = TestConfigPackage.objects.create(name='旧包', creator=self.other)
        package.test_configs.set([self.item_a])
        response = self.client.post(
            reverse('test_config_package_edit', args=[package.pk]),
            {'name': '新包', 'test_configs': [self.item_b.pk]},
        )
        self.assertRedirects(response, reverse('test_config_package_list'))
        package.refresh_from_db()
        self.assertEqual(package.name, '新包')
        self.assertEqual(package.creator_id, self.other.pk)
        self.assertEqual(
            list(package.test_configs.values_list('pk', flat=True)),
            [self.item_b.pk],
        )
