"""测试结果展示：至少 2 位，第 3、4 位有值才显示到该位。"""

from decimal import Decimal

from django.test import SimpleTestCase

from common_utils.formatting import test_result_decimal


class TestResultDecimalTests(SimpleTestCase):

    def test_trims_zeros_after_two_places(self):
        self.assertEqual(test_result_decimal(Decimal('1.2300')), '1.23')
        self.assertEqual(test_result_decimal(Decimal('1.2000')), '1.20')

    def test_keeps_third_place_when_set(self):
        self.assertEqual(test_result_decimal(Decimal('1.2340')), '1.234')

    def test_keeps_fourth_place_when_set(self):
        self.assertEqual(test_result_decimal(Decimal('1.2304')), '1.2304')

    def test_pads_whole_numbers_to_two_places(self):
        self.assertEqual(test_result_decimal(12), '12.00')
        self.assertEqual(test_result_decimal(Decimal('-3')), '-3.00')

    def test_empty_stays_blank_and_text_passes_through(self):
        self.assertEqual(test_result_decimal(None), '')
        self.assertEqual(test_result_decimal(''), '')
        self.assertEqual(test_result_decimal('V-0'), 'V-0')
        self.assertEqual(test_result_decimal('-'), '-')
