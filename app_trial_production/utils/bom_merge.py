"""多版本配方并排时的配料行骨架。"""

from app_formula.services.alt_groups import dose_index, dose_shares
from common_utils.comparison_matrix import compare_bom_sort_key, note_compare_alt


def dose_row_skeleton(formulas):
    """各版本实际领用行的并集，按配方对比表的规则统一排序。

    调用方按版本排好序。键是 (原料, 喂料口)，与 dose_index 一致。
    展示用的行对象取该键第一次出现的版本，所以一号版本的共混、分秤、
    尾料和替代标记不会被后面的版本盖掉。
    排序用的组号和优先级按原料汇总，不看喂料口：组号取第一次非空值，
    优先级取各版本里最小的。喂料口和分秤只决定同一原料内部的次序。
    策略 2 只领优先级最小的一行，沿用 dose_shares。
    """
    indexes = {}
    lines_by_key = {}
    order = []
    group_of = {}
    priority_of = {}
    for formula in formulas:
        lines = list(formula.bom_lines.all())
        indexes[formula.pk] = dose_index(lines)
        for line, _share in dose_shares(lines):
            raw_id = line.raw_material_id
            note_compare_alt(
                group_of, priority_of, raw_id,
                getattr(line, 'alt_group', ''), getattr(line, 'alt_priority', None),
            )
            key = (raw_id, line.feeding_port)
            if key in lines_by_key:
                continue
            lines_by_key[key] = line
            order.append(key)
    rows = [lines_by_key[key] for key in order]
    rows.sort(key=_row_sort_key(group_of, priority_of))
    return rows, indexes


def _row_sort_key(group_of, priority_of):
    def key(line):
        return compare_bom_sort_key(
            line.raw_material,
            group_of.get(line.raw_material_id, ''),
            priority_of.get(line.raw_material_id),
        ) + (
            line.feeding_port or '',
            getattr(line, 'weighing_scale', None) or '',
        )
    return key
