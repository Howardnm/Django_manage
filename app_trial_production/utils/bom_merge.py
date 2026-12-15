"""多版本配方并排时的配料行骨架。"""

from app_formula.services.alt_groups import dose_index, dose_shares


def dose_row_skeleton(formulas):
    """各版本实际领用行的并集。

    调用方按版本排好序。键是 (原料, 喂料口)，与 dose_index 一致。
    展示用的行对象取该键第一次出现的版本，所以一号版本的共混、分秤、
    尾料和替代标记不会被后面的版本盖掉。
    后面版本才有的物料接在已有行后面，不重排前面的行。
    策略 2 只领优先级最小的一行，沿用 dose_shares。
    """
    indexes = {}
    lines_by_key = {}
    order = []
    for formula in formulas:
        lines = list(formula.bom_lines.all())
        indexes[formula.pk] = dose_index(lines)
        for line, _share in dose_shares(lines):
            key = (line.raw_material_id, line.feeding_port)
            if key in lines_by_key:
                continue
            lines_by_key[key] = line
            order.append(key)
    return [lines_by_key[key] for key in order], indexes
