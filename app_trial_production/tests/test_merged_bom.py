"""多版本 BOM 并排：后面版本才有的物料也要占一行。不连数据库。"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from app_trial_production.printing.renderer import TrialProductionSheetRenderer
from app_trial_production.views.ProductionOrder import _build_bom_data, _build_merged_bom


def _material(raw_id, name):
    return SimpleNamespace(
        pk=raw_id,
        name=name,
        model_name='',
        warehouse_code='',
        category=SimpleNamespace(name='树脂', order=raw_id),
    )


def _line(**kwargs):
    data = {
        'alt_group': '',
        'alt_strategy': '',
        'alt_priority': None,
        'usage_percent': None,
        'percentage': Decimal('60'),
        'raw_material_id': 1,
        'feeding_port': '1_MAIN',
        'alt_label': '',
        'is_pre_mix': False,
        'pre_mix_order': None,
        'pre_mix_time': None,
        'weighing_scale': '',
        'is_tail': False,
    }
    data.update(kwargs)
    raw_id = data['raw_material_id']
    data.setdefault('raw_material', _material(raw_id, f'原料{raw_id}'))
    line = SimpleNamespace(**data)

    def get_feeding_port_display():
        return line.feeding_port

    def get_weighing_scale_display():
        return line.weighing_scale or ''

    line.get_feeding_port_display = get_feeding_port_display
    line.get_weighing_scale_display = get_weighing_scale_display
    return line


class _Lines:
    def __init__(self, lines):
        self._lines = lines

    def all(self):
        return self._lines


def _formula(pk, lines):
    return SimpleNamespace(pk=pk, version=pk, bom_lines=_Lines(lines))


def _keys(rows):
    return [(row['raw_material'].pk, row['feeding_port']) for row in rows]


class MergedBomSkeletonTests(SimpleTestCase):

    def test_material_only_on_later_version_gets_a_row(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, percentage=Decimal('40'))]),
            _formula(2, [
                _line(raw_material_id=1, percentage=Decimal('40')),
                _line(raw_material_id=2, percentage=Decimal('25')),
            ]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(_keys(rows), [(1, '1_MAIN'), (2, '1_MAIN')])
        only_on_v2 = rows[1]['pct_columns']
        self.assertEqual(only_on_v2[0]['value'], '')
        self.assertEqual(only_on_v2[1]['value'], Decimal('25'))

    def test_shared_material_stays_one_row_and_keeps_first_version_attrs(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, percentage=Decimal('40'), alt_label='from-v1')]),
            _formula(2, [_line(raw_material_id=1, percentage=Decimal('55'), alt_label='from-v2')]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['alt_label'], 'from-v1')
        self.assertEqual(
            [col['value'] for col in rows[0]['pct_columns']],
            [Decimal('40'), Decimal('55')],
        )

    def test_material_only_on_first_version_still_shows(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1)]),
            _formula(2, [_line(raw_material_id=2)]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(_keys(rows), [(1, '1_MAIN'), (2, '1_MAIN')])
        self.assertEqual(rows[0]['pct_columns'][1]['value'], '')

    def test_same_material_on_another_feeding_port_is_its_own_row(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, feeding_port='1_MAIN')]),
            _formula(2, [_line(raw_material_id=1, feeding_port='2_SIDE')]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(_keys(rows), [(1, '1_MAIN'), (1, '2_SIDE')])
        self.assertEqual(rows[1]['pct_columns'][0]['value'], '')
        self.assertEqual(rows[1]['pct_columns'][1]['value'], Decimal('60'))

    def test_strategy_two_substitute_stays_hidden_but_its_primary_shows(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, percentage=Decimal('40'))]),
            _formula(2, [
                _line(
                    raw_material_id=10, percentage=Decimal('60'),
                    alt_group='A', alt_strategy='2', alt_priority=1,
                ),
                _line(
                    raw_material_id=11, percentage=Decimal('60'),
                    alt_group='A', alt_strategy='2', alt_priority=2,
                ),
            ]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        # 有替代组的原料排在无组原料前面，即使它只出现在二号版本。
        self.assertEqual(_keys(rows), [(10, '1_MAIN'), (1, '1_MAIN')])
        self.assertEqual(rows[0]['pct_columns'][1]['value'], Decimal('60'))

    def test_later_version_material_sorts_by_category_not_appended(self):
        early = _material(2, '前类')
        early.category.order = 1
        late = _material(1, '后类')
        late.category.order = 9
        formulas = [
            _formula(1, [_line(raw_material_id=1, raw_material=late)]),
            _formula(2, [_line(
                raw_material_id=2, raw_material=early, percentage=Decimal('25'),
            )]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(_keys(rows), [(2, '1_MAIN'), (1, '1_MAIN')])

    def test_smallest_priority_across_versions_beats_category(self):
        late = _material(1, '后类')
        late.category.order = 9
        early = _material(2, '前类')
        early.category.order = 1
        formulas = [
            _formula(1, [
                _line(raw_material_id=1, raw_material=late, alt_group='A', alt_priority=5),
                _line(raw_material_id=2, raw_material=early, alt_group='A', alt_priority=2),
            ]),
            _formula(2, [
                _line(raw_material_id=1, raw_material=late, alt_group='A', alt_priority=1),
                _line(raw_material_id=2, raw_material=early, alt_group='A', alt_priority=2),
            ]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        self.assertEqual(_keys(rows), [(1, '1_MAIN'), (2, '1_MAIN')])

    def test_bom_data_rows_stay_aligned_with_merged_rows(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, percentage=Decimal('40'))]),
            _formula(2, [_line(raw_material_id=2, percentage=Decimal('25'))]),
            _formula(3, [_line(raw_material_id=3, percentage=Decimal('15'))]),
        ]
        rows, _totals, _grand = _build_merged_bom(formulas)
        data = _build_bom_data(formulas)
        self.assertEqual(len(data['rows']), len(rows))
        for row, data_row in zip(rows, data['rows']):
            for col in row['pct_columns']:
                expected = float(col['value']) if col['value'] != '' else 0
                self.assertEqual(data_row['percentages'][str(col['formula_pk'])], expected)

    def test_print_sheet_includes_material_only_on_later_version(self):
        formulas = [
            _formula(1, [_line(raw_material_id=1, percentage=Decimal('40'))]),
            _formula(2, [_line(raw_material_id=2, percentage=Decimal('25'))]),
        ]
        renderer = TrialProductionSheetRenderer()
        printed = renderer._build_bom_rows_for_group(formulas, {}, [0, 1])
        by_name = {row['material_name']: row for row in printed}
        self.assertIn('原料2', by_name)
        self.assertEqual(by_name['原料2']['formula_data'][0]['pct'], '')
        self.assertEqual(by_name['原料2']['formula_data'][1]['pct'], 25.0)
