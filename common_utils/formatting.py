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


def clipboard_tsv(rows):
    """把 (sap, name, number) 拼成粘贴板文本。不加表头。

    单元格里的 Tab 和换行换成空格，避免一行被拆成多列。空值留空。
    """
    return '\n'.join(
        '\t'.join(_clipboard_cell(part) for part in row)
        for row in rows
    )


def bom_lines_clipboard(entries, number_of):
    """BOM 行 → SAP、名称加型号、调用方格式化后的数字。没有行时返回空串。"""
    rows = []
    for entry in entries:
        material = entry.raw_material
        number = ''
        if entry.percentage is not None:
            number = number_of(entry.percentage)
            if number is None or number == '-':
                number = ''
        rows.append((
            (material.warehouse_code or '') if material is not None else '',
            _material_label(material),
            number,
        ))
    return clipboard_tsv(rows)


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
