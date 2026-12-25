"""注塑组合包：创建人、只保留数量大于 0 的模具、更新不改创建人。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app_mold_injection.models import MoldRequirementPackage, MoldType

User = get_user_model()


class MoldPackageViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.mold_a = MoldType.objects.create(
            name='拉伸样条', mold_code='PKG-A', mold_type='TEST_SPECIMEN', standard='ISO',
        )
        cls.mold_b = MoldType.objects.create(
            name='弯曲样条', mold_code='PKG-B', mold_type='TEST_SPECIMEN', standard='ISO',
        )
        cls.user = User.objects.create_user(username='mold-pkg', email='mold-pkg@test.dev', password='x')
        cls.user.is_superuser = True
        cls.user.save(update_fields=['is_superuser'])
        cls.other = User.objects.create_user(username='mold-other', email='mold-other@test.dev', password='x')

    def setUp(self):
        self.client.force_login(self.user)

    def _post(self, url, name, quantities):
        data = {
            'name': name,
            'items-TOTAL_FORMS': str(len(quantities)),
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '0',
            'items-MAX_NUM_FORMS': '1000',
        }
        for index, (mold, quantity) in enumerate(quantities):
            data[f'items-{index}-mold'] = mold.pk
            data[f'items-{index}-quantity'] = quantity
        return self.client.post(url, data)

    def test_create_sets_creator_and_keeps_positive_quantities(self):
        response = self._post(
            reverse('mold_injection:mold_package_add'), '常规样条',
            [(self.mold_a, 5), (self.mold_b, 0)],
        )
        self.assertRedirects(response, reverse('mold_injection:mold_package_list'))
        package = MoldRequirementPackage.objects.get(name='常规样条')
        self.assertEqual(package.creator, self.user)
        self.assertEqual(
            list(package.items.values_list('mold_id', 'quantity')),
            [(self.mold_a.pk, 5)],
        )

    def test_create_with_no_quantity_does_not_save(self):
        response = self._post(
            reverse('mold_injection:mold_package_add'), '空包',
            [(self.mold_a, 0)],
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MoldRequirementPackage.objects.filter(name='空包').exists())
        self.assertContains(response, '请至少填写一个模具的注塑数量')

    def test_update_keeps_creator(self):
        package = MoldRequirementPackage.objects.create(name='旧包', creator=self.other)
        response = self._post(
            reverse('mold_injection:mold_package_edit', args=[package.pk]), '新包',
            [(self.mold_b, 3)],
        )
        self.assertRedirects(response, reverse('mold_injection:mold_package_list'))
        package.refresh_from_db()
        self.assertEqual(package.name, '新包')
        self.assertEqual(package.creator_id, self.other.pk)
        self.assertEqual(
            list(package.items.values_list('mold_id', 'quantity')),
            [(self.mold_b.pk, 3)],
        )
