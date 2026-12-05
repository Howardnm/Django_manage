"""BOM 粘贴板文本：三列对齐，数字由调用方格式化。"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from common_utils.formatting import bom_lines_clipboard, clipboard_tsv, smart_decimal


class ClipboardTsvTests(SimpleTestCase):

    def test_joins_columns_and_rows(self):
        text = clipboard_tsv([
            ('A1', '炭黑', '1'),
            ('', '钛白', '2.5'),
        ])
        self.assertEqual(text, 'A1\t炭黑\t1\n\t钛白\t2.5')

    def test_tab_and_newline_in_a_cell_become_spaces(self):
        text = clipboard_tsv([('A\t1', '第一行\n第二行', '1')])
        self.assertEqual(text, 'A 1\t第一行 第二行\t1')

    def test_bom_lines_use_the_callers_number_and_skip_a_dash(self):
        material = SimpleNamespace(warehouse_code='SAP-1', name='炭黑', model_name='CB-01')
        blank = SimpleNamespace(warehouse_code='', name='无名\t料', model_name='')
        name_only = SimpleNamespace(warehouse_code='SAP-2', name='钛白', model_name=None)
        entries = [
            SimpleNamespace(raw_material=material, percentage=Decimal('0.004')),
            SimpleNamespace(raw_material=blank, percentage=None),
            SimpleNamespace(raw_material=name_only, percentage=Decimal('1')),
        ]
        text = bom_lines_clipboard(entries, smart_decimal)
        self.assertEqual(text.splitlines(), [
            'SAP-1\t炭黑 CB-01\t0.004',
            '\t无名 料\t',
            'SAP-2\t钛白\t1.00',
        ])

    def test_empty_entries_copy_nothing(self):
        self.assertEqual(bom_lines_clipboard([], smart_decimal), '')
