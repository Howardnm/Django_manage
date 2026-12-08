"""BOM 粘贴识别：解析不落库，匹配只读。"""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app_formula.services.bom_paste import parse_bom_paste, recognize_bom_paste
from app_raw_material.models import RawMaterial, RawMaterialType


class BomPasteParseTests(TestCase):

    def test_tab_header_percent_sign_and_comma_decimal(self):
        text = 'SAP编码\t原材料名称\t比例\nRM100\t聚丙烯\t60%\nRM200\t玻纤\t12,5\n'
        parsed = parse_bom_paste(text)
        self.assertIsNone(parsed['error'])
        self.assertEqual(
            [(row['sap'], row['name'], row['percentage']) for row in parsed['rows']],
            [('RM100', '聚丙烯', '60'), ('RM200', '玻纤', '12.5')],
        )

    def test_sixty_stays_sixty(self):
        parsed = parse_bom_paste('RM100\t聚丙烯\t60')
        self.assertEqual(parsed['rows'][0]['percentage'], '60')

    def test_fullwidth_digits(self):
        parsed = parse_bom_paste('RM100\t聚丙烯\t６０．５％')
        self.assertEqual(parsed['rows'][0]['percentage'], '60.5')

    def test_thousands_comma_with_dot(self):
        parsed = parse_bom_paste('RM100\t聚丙烯\t1,234.50')
        self.assertEqual(parsed['rows'][0]['percentage'], '1234.5')

    def test_grams_per_25kg_header_is_skipped(self):
        text = 'SAP编码\t原材料名称\tG/25KG\nRM100\t炭黑\t1.5\n'
        parsed = parse_bom_paste(text)
        self.assertIsNone(parsed['error'])
        self.assertEqual(
            [(row['sap'], row['name'], row['percentage']) for row in parsed['rows']],
            [('RM100', '炭黑', '1.5')],
        )

    def test_blank_name_and_sap_is_skipped(self):
        parsed = parse_bom_paste('\t\t60\nRM100\t聚丙烯\t10')
        self.assertEqual(len(parsed['rows']), 1)
        self.assertEqual(parsed['skipped'], 1)

    def test_invalid_percentage_stays_on_the_row(self):
        parsed = parse_bom_paste('RM100\t聚丙烯\tabc')
        self.assertFalse(parsed['rows'][0]['percentage_valid'])
        self.assertIsNone(parsed['rows'][0]['percentage'])
        self.assertEqual(parsed['rows'][0]['percentage_raw'], 'abc')

    def test_sap_looking_code_is_not_a_header(self):
        parsed = parse_bom_paste('SAP100\t聚丙烯\t')
        self.assertEqual(len(parsed['rows']), 1)
        self.assertEqual(parsed['rows'][0]['sap'], 'SAP100')

    def test_single_spaces_when_there_is_no_tab(self):
        parsed = parse_bom_paste('RM100 聚丙烯 101L 60')
        self.assertEqual(parsed['rows'][0]['sap'], 'RM100')
        self.assertEqual(parsed['rows'][0]['name'], '聚丙烯 101L')
        self.assertEqual(parsed['rows'][0]['percentage'], '60')

    def test_extra_column_is_ignored(self):
        parsed = parse_bom_paste('RM100\t聚丙烯\t60\t备注')
        self.assertEqual(parsed['rows'][0]['percentage'], '60')
        self.assertNotIn('alt_group', parsed['rows'][0])

    def test_group_mode_reads_strategy_code_and_label(self):
        text = (
            'RM100\t聚丙烯\t60\ta\t1\t2\t70%\n'
            'RM200\t玻纤\t40\tB\t100%检查\t1\t\n'
            'RM300\t滑石粉\t20\tC\t按用途可能性\t\t30\n'
        )
        parsed = parse_bom_paste(text, group_mode=True)
        self.assertIsNone(parsed['error'])
        first, second, third = parsed['rows']
        self.assertEqual(first['alt_group'], 'A')
        self.assertEqual(first['alt_strategy'], '1')
        self.assertEqual(first['alt_priority'], '2')
        self.assertEqual(first['usage_percent'], '70')
        self.assertTrue(first['alt_strategy_valid'])
        self.assertEqual(second['alt_strategy'], '2')
        self.assertEqual(second['alt_priority'], '1')
        self.assertIsNone(second['usage_percent'])
        self.assertTrue(second['usage_percent_valid'])
        self.assertEqual(third['alt_strategy'], '1')
        self.assertEqual(third['alt_priority'], '')
        self.assertTrue(third['alt_priority_valid'])
        self.assertEqual(third['usage_percent'], '30')

    def test_group_mode_skips_header_and_marks_unreadable_strategy(self):
        text = (
            'SAP编码\t原材料名称\t比例\t替代组\t策略\t优先级\t使用可能性%\n'
            'RM100\t聚丙烯\t60\tA\t随便\t1\t\n'
        )
        parsed = parse_bom_paste(text, group_mode=True)
        self.assertEqual(len(parsed['rows']), 1)
        row = parsed['rows'][0]
        self.assertEqual(row['sap'], 'RM100')
        self.assertFalse(row['alt_strategy_valid'])
        self.assertEqual(row['alt_strategy'], '')
        self.assertEqual(row['alt_strategy_raw'], '随便')

    def test_group_mode_without_tabs_leaves_alt_columns_empty(self):
        parsed = parse_bom_paste('RM100 聚丙烯 101L 60', group_mode=True)
        row = parsed['rows'][0]
        self.assertEqual(row['percentage'], '60')
        self.assertEqual(row['alt_group'], '')
        self.assertTrue(row['alt_strategy_valid'])
        self.assertEqual(row['alt_priority'], '')
        self.assertIsNone(row['usage_percent'])

    def test_over_two_hundred_rows_is_rejected(self):
        text = '\n'.join(f'C{i}\t料{i}\t1' for i in range(201))
        parsed = parse_bom_paste(text)
        self.assertEqual(parsed['rows'], [])
        self.assertIn('200', parsed['error'])

    def test_empty_text(self):
        parsed = parse_bom_paste('  \n')
        self.assertEqual(parsed['error'], '没有可识别的行')


class BomPasteMatchTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.category = RawMaterialType.objects.create(name='粘贴测试类型', order=1)
        cls.by_code = RawMaterial.objects.create(
            name='聚丙烯', model_name='PP-100', warehouse_code='AbC123', category=cls.category,
        )
        cls.spaced_code = RawMaterial.objects.create(
            name='间隔编码料', warehouse_code='RM 100', category=cls.category,
        )
        cls.by_name = RawMaterial.objects.create(
            name='聚酰胺', model_name='PA66', category=cls.category,
        )
        cls.similar = RawMaterial.objects.create(
            name='聚丙烯醇', category=cls.category,
        )
        cls.weak = RawMaterial.objects.create(
            name='玻璃纤维增强尼龙', category=cls.category,
        )
        cls.user = get_user_model().objects.create_superuser(
            username='bom_paste_admin', email='bom-paste@example.com', password='x',
        )

    def test_sap_exact_wins_over_a_different_name(self):
        result = recognize_bom_paste('abc123\t完全不同的名字\t60', self.user)
        row = result['rows'][0]
        self.assertEqual(row['method'], 'sap_exact')
        self.assertTrue(row['name_mismatch'])
        self.assertEqual(row['match']['value'], self.by_code.pk)
        self.assertIn('聚丙烯', row['match']['text'])
        self.assertIn('stock_qty', row['match'])

    def test_spaced_sap_code_matches_ignoring_spaces_and_case(self):
        result = recognize_bom_paste('rm100\t间隔编码料\t10', self.user)
        row = result['rows'][0]
        self.assertEqual(row['method'], 'sap_exact')
        self.assertFalse(row['name_mismatch'])
        self.assertEqual(row['match']['value'], self.spaced_code.pk)

    def test_missing_sap_falls_through_to_name(self):
        result = recognize_bom_paste('\t聚酰胺\t30', self.user)
        row = result['rows'][0]
        self.assertEqual(row['method'], 'name_fuzzy')
        self.assertEqual(row['match']['value'], self.by_name.pk)
        self.assertGreaterEqual(row['score'], 0.6)

    def test_weak_name_is_not_auto_selected(self):
        result = recognize_bom_paste('\t玻璃\t5', self.user)
        row = result['rows'][0]
        self.assertEqual(row['method'], 'unmatched')
        self.assertIsNone(row['match'])
        self.assertEqual(row['suggestions'][0]['value'], self.weak.pk)
        self.assertLess(row['suggestions'][0]['score'], 0.6)

    def test_suggestions_are_sorted_by_match_score(self):
        result = recognize_bom_paste('\t聚丙烯\t10', self.user)
        suggestions = result['rows'][0]['suggestions']
        self.assertGreaterEqual(len(suggestions), 2)
        self.assertEqual(suggestions[0]['value'], self.by_code.pk)
        self.assertEqual(suggestions[0]['score'], 1)
        self.assertEqual(suggestions[1]['value'], self.similar.pk)
        scores = [item['score'] for item in suggestions]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_unknown_sap_without_a_usable_name_stays_unmatched(self):
        result = recognize_bom_paste('NO-SUCH\t\t1', self.user)
        self.assertEqual(result['rows'][0]['method'], 'unmatched')


class BomPasteViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.category = RawMaterialType.objects.create(name='粘贴接口类型', order=2)
        cls.material = RawMaterial.objects.create(
            name='接口料', warehouse_code='API100', category=cls.category,
        )
        User = get_user_model()
        cls.admin = User.objects.create_superuser(
            username='bom_paste_view', email='bom-paste-view@example.com', password='x',
        )
        cls.nobody = User.objects.create_user(username='bom_paste_nobody', password='x')

    def _post(self, text):
        return self.client.post(
            reverse('formula_bom_paste'),
            data=json.dumps({'text': text}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            HTTP_ACCEPT='application/json',
        )

    def test_anonymous_is_rejected(self):
        response = self._post('API100\t接口料\t60')
        self.assertEqual(response.status_code, 302)

    def test_user_without_formula_access_is_rejected(self):
        self.client.force_login(self.nobody)
        response = self._post('API100\t接口料\t60')
        self.assertEqual(response.status_code, 403)

    def test_superuser_gets_a_match_and_writes_nothing(self):
        self.client.force_login(self.admin)
        response = self._post('API100\t别的名字\t60')
        self.assertEqual(response.status_code, 200)
        row = response.json()['rows'][0]
        self.assertEqual(row['method'], 'sap_exact')
        self.assertEqual(row['match']['value'], self.material.pk)
        self.assertFalse(RawMaterial.objects.filter(name='别的名字').exists())
