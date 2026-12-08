"""替代组：一组只算一次。不连数据库。"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from app_formula.services.alt_groups import (
    AltGroupError,
    cluster_alt_groups,
    dose_shares,
    order_alt_members,
    validate_alt_rows,
)
from app_formula.services.cost_service import weighted_unit_cost


def _line(**kwargs):
    data = {
        'alt_group': '',
        'alt_strategy': '',
        'alt_priority': None,
        'usage_percent': None,
        'percentage': Decimal('60'),
        'raw_material_id': 1,
        'feeding_port': '1_MAIN',
    }
    data.update(kwargs)
    return SimpleNamespace(**data)


def _prices(mapping):
    return lambda line: mapping.get(line.raw_material_id)


class AltGroupValidationTests(SimpleTestCase):

    def test_strategy_one_requires_usage_to_sum_to_100(self):
        rows = [
            {'raw_material': 1, 'percentage': '60', 'alt_group': 'a', 'alt_strategy': '1',
             'alt_priority': None, 'usage_percent': '70'},
            {'raw_material': 2, 'percentage': '60', 'alt_group': 'A', 'alt_strategy': '1',
             'alt_priority': None, 'usage_percent': '30'},
        ]
        validate_alt_rows(rows)

    def test_strategy_two_priorities_must_be_contiguous(self):
        rows = [
            {'raw_material': 1, 'percentage': '60', 'alt_group': 'A', 'alt_strategy': '2',
             'alt_priority': 1, 'usage_percent': None},
            {'raw_material': 2, 'percentage': '60', 'alt_group': 'A', 'alt_strategy': '2',
             'alt_priority': 3, 'usage_percent': None},
        ]
        with self.assertRaises(AltGroupError):
            validate_alt_rows(rows)

    def test_strategy_two_accepts_priority_above_three(self):
        rows = [
            {'raw_material': i, 'percentage': '60', 'alt_group': 'A', 'alt_strategy': '2',
             'alt_priority': i, 'usage_percent': None}
            for i in range(1, 5)
        ]
        validate_alt_rows(rows)

    def test_strategy_two_rejects_a_hundredth_member(self):
        rows = [
            {'raw_material': i, 'percentage': '60', 'alt_group': 'A', 'alt_strategy': '2',
             'alt_priority': i, 'usage_percent': None}
            for i in range(1, 101)
        ]
        with self.assertRaises(AltGroupError):
            validate_alt_rows(rows)

    def test_ungrouped_row_cannot_carry_the_other_columns(self):
        with self.assertRaises(AltGroupError):
            validate_alt_rows([{
                'raw_material': 1, 'percentage': '40', 'alt_group': '',
                'alt_strategy': '2', 'alt_priority': 1, 'usage_percent': None,
            }])


class AltGroupCostTests(SimpleTestCase):

    def test_strategy_two_ignores_priorities_above_one(self):
        lines = [
            _line(raw_material_id=i, alt_group='A', alt_strategy='2', alt_priority=i)
            for i in range(1, 5)
        ]
        lines.append(_line(raw_material_id=5, percentage=Decimal('40')))
        cost = weighted_unit_cost(lines, _prices({
            1: Decimal('10'), 2: Decimal('30'), 3: Decimal('40'),
            4: Decimal('50'), 5: Decimal('20'),
        }))
        self.assertEqual(cost, Decimal('14.00'))

    def test_strategy_two_uses_priority_one_price_once(self):
        lines = [
            _line(raw_material_id=1, alt_group='A', alt_strategy='2', alt_priority=1),
            _line(raw_material_id=2, alt_group='A', alt_strategy='2', alt_priority=2, percentage=Decimal('60')),
            _line(raw_material_id=3, percentage=Decimal('40')),
        ]
        cost = weighted_unit_cost(lines, _prices({
            1: Decimal('10'), 2: Decimal('30'), 3: Decimal('20'),
        }))
        self.assertEqual(cost, Decimal('14.00'))

    def test_strategy_one_weights_the_unit_price_by_usage(self):
        lines = [
            _line(raw_material_id=1, alt_group='A', alt_strategy='1', usage_percent=Decimal('70')),
            _line(raw_material_id=2, alt_group='A', alt_strategy='1', usage_percent=Decimal('30')),
            _line(raw_material_id=3, percentage=Decimal('40')),
        ]
        cost = weighted_unit_cost(lines, _prices({
            1: Decimal('10'), 2: Decimal('30'), 3: Decimal('20'),
        }))
        self.assertEqual(cost, Decimal('17.60'))

    def test_missing_member_price_returns_none(self):
        lines = [
            _line(raw_material_id=1, alt_group='A', alt_strategy='1', usage_percent=Decimal('70')),
            _line(raw_material_id=2, alt_group='A', alt_strategy='1', usage_percent=Decimal('30')),
        ]
        self.assertIsNone(weighted_unit_cost(lines, _prices({1: Decimal('10')})))


class AltGroupDoseTests(SimpleTestCase):

    def test_missing_priority_does_not_outrank_ninety_nine(self):
        blank = _line(raw_material_id=1, alt_group='A', alt_strategy='2', alt_priority=None)
        last = _line(raw_material_id=2, alt_group='A', alt_strategy='2', alt_priority=99)
        doses = dose_shares([blank, last])
        self.assertEqual([(line.raw_material_id, share) for line, share in doses], [
            (2, Decimal('60')),
        ])

    def test_strategy_two_issues_only_priority_one(self):
        primary = _line(raw_material_id=1, alt_group='A', alt_strategy='2', alt_priority=1)
        substitute = _line(raw_material_id=2, alt_group='A', alt_strategy='2', alt_priority=2)
        doses = dose_shares([primary, substitute, _line(raw_material_id=3, percentage=Decimal('40'))])
        self.assertEqual([(line.raw_material_id, share) for line, share in doses], [
            (1, Decimal('60')),
            (3, Decimal('40')),
        ])

    def test_strategy_one_splits_one_portion(self):
        doses = dose_shares([
            _line(raw_material_id=1, alt_group='A', alt_strategy='1', usage_percent=Decimal('70')),
            _line(raw_material_id=2, alt_group='A', alt_strategy='1', usage_percent=Decimal('30')),
        ])
        shares = [share for _line, share in doses]
        self.assertEqual(shares, [Decimal('42'), Decimal('18')])
        self.assertEqual(sum(shares, Decimal('0')), Decimal('60'))


def _ids(rows):
    return [row.raw_material_id for row in rows]


def _by_priority(rows):
    return order_alt_members(
        rows,
        group_of=lambda row: row.alt_group,
        priority_of=lambda row: row.alt_priority,
    )


class AltGroupOrderTests(SimpleTestCase):

    def test_members_fill_their_own_slots_by_priority(self):
        rows = [
            _line(raw_material_id=1, alt_group='A', alt_priority=3),
            _line(raw_material_id=9),
            _line(raw_material_id=2, alt_group='a', alt_priority=None),
            _line(raw_material_id=3, alt_group='B', alt_priority=2),
            _line(raw_material_id=4, alt_group='A', alt_priority=1),
            _line(raw_material_id=5, alt_group='B', alt_priority=1),
            _line(raw_material_id=6, alt_group='A', alt_priority='2'),
        ]
        ordered = _by_priority(rows)
        self.assertEqual(_ids(ordered), [4, 9, 6, 5, 1, 3, 2])
        self.assertEqual(_ids(rows), [1, 9, 2, 3, 4, 5, 6])

    def test_blank_priorities_keep_their_order(self):
        rows = [
            _line(raw_material_id=1, alt_group='A', alt_priority=''),
            _line(raw_material_id=2, alt_group='A', alt_priority=None),
            _line(raw_material_id=3, alt_group='A', alt_priority='  '),
        ]
        self.assertEqual(_ids(_by_priority(rows)), [1, 2, 3])


def _clustered(rows):
    return cluster_alt_groups(
        rows,
        group_of=lambda row: row.alt_group,
        priority_of=lambda row: row.alt_priority,
        sort_key_of=lambda row: row.sort_key,
    )


class AltGroupClusterTests(SimpleTestCase):

    def test_group_follows_the_priority_one_row_not_the_substitute(self):
        rows = [
            _line(raw_material_id=1, alt_group='A', alt_priority=2, sort_key=(0, '早', '1_MAIN', 'A')),
            _line(raw_material_id=9, sort_key=(1, '中', '1_MAIN', 'A')),
            _line(raw_material_id=2, alt_group='a', alt_priority=1, sort_key=(2, '晚', '2_SIDE', 'B')),
        ]
        self.assertEqual(_ids(_clustered(rows)), [9, 2, 1])

    def test_blank_group_uses_the_smallest_sort_key(self):
        rows = [
            _line(raw_material_id=1, alt_group='A', alt_priority=None, sort_key=(2, '乙', '1', 'A')),
            _line(raw_material_id=9, sort_key=(1, '甲', '1', 'A')),
            _line(raw_material_id=2, alt_group='A', alt_priority='', sort_key=(0, '丙', '9', 'Z')),
        ]
        self.assertEqual(_ids(_clustered(rows)), [2, 1, 9])

    def test_rows_without_a_sort_key_stay_at_the_tail(self):
        rows = [
            _line(raw_material_id=1, sort_key=None),
            _line(raw_material_id=2, sort_key=(1, '甲', '1', 'A')),
            _line(raw_material_id=3, sort_key=None),
        ]
        self.assertEqual(_ids(_clustered(rows)), [2, 1, 3])

    def test_equal_keys_keep_original_order(self):
        rows = [
            _line(raw_material_id=1, sort_key=(1, '甲', '1', 'A')),
            _line(raw_material_id=2, sort_key=(1, '甲', '1', 'A')),
        ]
        self.assertEqual(_ids(_clustered(rows)), [1, 2])
