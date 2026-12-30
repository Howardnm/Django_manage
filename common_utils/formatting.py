"""数值展示格式化 — 跨层复用的唯一实现。

`smart_decimal` 此前在 common_utils/serializers/compare.py（名为 `_fmt`）与
common_utils/templatetags/project_extras.py 各有一份逐字相同的拷贝，本模块是
两者合并后的唯一实现。

约定（两处消费方共同依赖，改动即为契约变更）：
    - 固定 2 位小数；若第 3 位非 0 则显示 3 位（BOM 百分比常见 3 位精度）
    - None → '-'（模板与对比表统一用淡色 '-' 表示空值）
    - 无法解析为数值时原样返回 str(value)，不抛异常（模板 filter 不能炸）

本模块保持零 Django 依赖，可被 MCP、管理命令、独立脚本复用。
"""

from decimal import Decimal


def smart_decimal(value):
    """强制 2 位小数；若第 3 位非 0 则显示 3 位。

    Args:
        value: Decimal / float / int / 数字字符串 / None
    Returns:
        str — 已格式化的展示字符串，空值为 '-'
    """
    if value is None:
        return '-'
    try:
        d = Decimal(str(value)).quantize(Decimal('0.001'))
    except Exception:
        return str(value)
    third = d.as_tuple().exponent  # e.g. -3 means 3 decimal places
    # 保留3位小数后，检查第3位是否为0
    if third == -3:
        # 第3位是否为0
        if d.as_tuple().digits[-1] == 0:
            return '{:.2f}'.format(d)
        else:
            return '{:.3f}'.format(d)
    # 不足3位，直接按2位显示
    return '{:.2f}'.format(d)


def test_result_decimal(value):
    """至少 2 位小数；第 3、4 位非 0 时显示到该位，最多 4 位。

    1.2300 → 1.23，1.2340 → 1.234，1.2304 → 1.2304，12 → 12.00。
    空值返回空串，由调用方决定是否换成 '-'。无法解析时原样返回。
    """
    if value is None or value == '':
        return ''
    try:
        quantized = Decimal(str(value)).quantize(Decimal('0.0001'))
    except Exception:
        return str(value)
    whole, frac = f'{quantized:.4f}'.split('.')
    frac = frac.rstrip('0')
    if len(frac) < 2:
        frac = frac.ljust(2, '0')
    return f'{whole}.{frac}'


def exact_decimal(value):
    """按最多 6 位小数原样展示，去掉尾零。

    色粉份数是克数 ÷250，3 位小数的克要 6 位才存得下。
    ``smart_decimal`` 收到 3 位会把 0.004936 收成 0.005，0.000004 收成 0.00。
    """
    if value is None or value == '':
        return '-'
    try:
        quantized = Decimal(str(value)).quantize(Decimal('0.000001'))
    except Exception:
        return str(value)
    text = format(quantized, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


_ALT_STRATEGY_LABELS = {
    '1': '按用途可能性',
    '2': '100%检查',
}


def clipboard_tsv(rows):
    """把一行的格子拼成粘贴板文本。不加表头。

    单元格里的 Tab 和换行换成空格，避免一行被拆成多列。空值留空。
    """
    return '\n'.join(
        '\t'.join(_clipboard_cell(part) for part in row)
        for row in rows
    )


def bom_lines_clipboard(entries, number_of, *, group_mode=False):
    """BOM 行 → SAP、名称加型号、调用方格式化后的数字。没有行时返回空串。

    group_mode 时在后面再加替代组、策略中文、优先级、使用可能性。
    空值留空。色粉行没有这四列，调用时不要开。
    """
    rows = []
    for entry in entries:
        material = entry.raw_material
        row = (
            (material.warehouse_code or '') if material is not None else '',
            _material_label(material),
            _clipboard_number(entry.percentage, number_of),
        )
        if group_mode:
            row += _alt_cells(entry, number_of)
        rows.append(row)
    return clipboard_tsv(rows)


def _clipboard_number(value, number_of):
    if value is None:
        return ''
    number = number_of(value)
    if number is None or number == '-':
        return ''
    return number


def _alt_cells(entry, number_of):
    strategy = (getattr(entry, 'alt_strategy', None) or '').strip()
    priority = getattr(entry, 'alt_priority', None)
    try:
        priority_text = '' if priority in (None, '') else str(int(priority))
    except (TypeError, ValueError):
        priority_text = ''
    return (
        (getattr(entry, 'alt_group', None) or '').strip(),
        _ALT_STRATEGY_LABELS.get(strategy, ''),
        priority_text,
        _clipboard_number(getattr(entry, 'usage_percent', None), number_of),
    )


def _material_label(material):
    """名称和型号用空格拼在一起。缺一边时不留多余空格。"""
    if material is None:
        return ''
    parts = []
    for value in (getattr(material, 'name', None), getattr(material, 'model_name', None)):
        text = (value or '').strip()
        if text:
            parts.append(text)
    return ' '.join(parts)


def _clipboard_cell(value):
    if value is None:
        return ''
    return (
        str(value)
        .replace('\t', ' ')
        .replace('\r', ' ')
        .replace('\n', ' ')
    )
