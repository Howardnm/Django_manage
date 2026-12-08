"""对比矩阵的行序。不连数据库。"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from common_utils.comparison_matrix import build_compare_matrices


class _Material:
    def __init__(self, pk, name, order):
        self.id = pk
        self.pk = pk
        self.name = name
        self.category = SimpleNamespace(order=order)

    def __hash__(self):
        return hash(self.pk)

    def __eq__(self, other):
        return isinstance(other, _Material) and self.pk == other.pk


def _material(pk, name, order):
    return _Material(pk, name, order)


def _line(material, group='', priority=None):
    return SimpleNamespace(
        raw_material=material,
        raw_material_id=material.id,
        percentage=Decimal('10'),
        alt_group=group,
        alt_priority=priority,
        alt_label='',
    )


def _formula(pk, lines):
    return SimpleNamespace(
        id=pk,
        bom_lines=SimpleNamespace(all=lambda: lines),
        color_powder_bom=None,
        test_results=SimpleNamespace(all=lambda: []),
    )


def _bom_ids(formulas):
    columns = [{'type': 'formula', 'obj': formula} for formula in formulas]
    bom, _powder, _tests = build_compare_matrices(columns)
    return [row['item'].id for row in bom]


class CompareMatrixAltOrderTests(SimpleTestCase):

    def test_group_block_sorts_by_priority_then_category(self):
        # 类别顺序故意和优先级反着，组内仍要先看优先级。
        second = _material(1, '乙料', 1)
        first = _material(2, '甲料', 5)
        blank = _material(3, '丙料', 0)
        other = _material(6, '丁料', 0)
        plain_late = _material(4, '普通乙', 2)
        plain_early = _material(5, '普通甲', 1)
        formula = _formula(1, [
            _line(second, 'A', 2),
            _line(plain_late),
            _line(first, 'A', 1),
            _line(other, 'B', 1),
            _line(plain_early),
            _line(blank, 'A', None),
        ])
        self.assertEqual(_bom_ids([formula]), [2, 1, 3, 6, 5, 4])

    def test_smallest_priority_across_columns_beats_category(self):
        late_category = _material(1, '后类', 9)
        early_category = _material(2, '前类', 1)
        left = _formula(1, [_line(late_category, 'A', 5), _line(early_category, 'A', 2)])
        right = _formula(2, [_line(late_category, 'A', 1), _line(early_category, 'A', 2)])
        self.assertEqual(_bom_ids([left, right]), [1, 2])
