"""把 Excel 粘贴的文本识别成配方 BOM 行。

列顺序：SAP 编码、原材料名称、比例。组合料再加替代组、策略、优先级、使用可能性。
只读匹配，不写库。SAP 编码是 RawMaterial.warehouse_code。名称不是唯一字段，
低于阈值不自动选中，交给页面手选。
"""

import re
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

from django.db.models import Q, Value
from django.db.models.functions import Coalesce, Replace, Upper

MAX_ROWS = 200
CANDIDATE_LIMIT = 80
SUGGESTION_LIMIT = 15
MATCH_THRESHOLD = 0.6
_HEADER_LABELS = {
    'sap', 'sap编码', 'sap代码', '编码', '物料编码', '内部物料编码',
    '名称', '原材料', '原材料名称', '物料名称', '物料',
    '比例', '比例/份数', '份数', '百分比',
    'g/25kg', '克/25kg',
    '替代组', '策略', '优先级', '使用可能性', '使用可能性%',
}
_STRATEGY_VALUES = {
    '1': '1',
    '2': '2',
    '按用途可能性': '1',
    '100%检查': '2',
}
_GROUP = re.compile(r'^[0-9A-Z]{1,2}$')
_PERCENT_QUANT = Decimal('0.000001')


def parse_bom_paste(text, *, group_mode=False):
    """把粘贴文本拆成行。不查库。

    返回 {'rows': [...], 'skipped': int, 'error': str | None}。
    超过 MAX_ROWS 时不返回行，只给 error。
    group_mode 时第 4 到 7 列是替代组、策略、优先级、使用可能性；否则多出来的列丢掉。
    """
    if not isinstance(text, str):
        return {'rows': [], 'skipped': 0, 'error': '请求格式不正确'}

    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    use_tab = '\t' in normalized
    rows = []
    skipped = 0
    header_pending = True

    for raw_line in normalized.split('\n'):
        if not raw_line.strip():
            continue
        parts = _split_columns(raw_line, use_tab, group_mode)
        sap, name, percentage_raw = parts[:3]
        if header_pending:
            header_pending = False
            if _is_header(sap, name, percentage_raw, parts[3:]):
                continue
        if not sap and not name:
            skipped += 1
            continue
        if len(rows) >= MAX_ROWS:
            return {'rows': [], 'skipped': skipped, 'error': f'一次最多识别 {MAX_ROWS} 行'}
        percentage = _parse_percentage(percentage_raw)
        row = {
            'sap': sap,
            'name': name,
            'percentage': percentage,
            'percentage_raw': percentage_raw,
            'percentage_valid': percentage is not None,
        }
        if group_mode:
            row.update(_alt_fields(parts[3:]))
        rows.append(row)

    if not rows:
        return {'rows': [], 'skipped': skipped, 'error': '没有可识别的行'}
    return {'rows': rows, 'skipped': skipped, 'error': None}


def recognize_bom_paste(text, user, *, group_mode=False):
    """解析并匹配原材料。user 用于套用原材料搜索选择器的权限过滤。"""
    parsed = parse_bom_paste(text, group_mode=group_mode)
    if parsed['error']:
        return parsed

    scoped = _scoped_materials(user)
    rows = parsed['rows']
    codes = {_code_key(row['sap']) for row in rows if row['sap']}
    sap_by_code = _sap_hits(scoped, codes) if codes else {}

    for row in rows:
        code = _code_key(row['sap'])
        sap_material = sap_by_code.get(code) if code else None
        ranked = _ranked_name_matches(scoped, row['name']) if row['name'] else []
        row['suggestion_pairs'] = _merge_suggestions(sap_material, ranked)
        if sap_material is not None:
            row['material'] = sap_material
            row['method'] = 'sap_exact'
            row['score'] = None
            row['name_mismatch'] = bool(row['name']) and _score(row['name'], sap_material) < MATCH_THRESHOLD
            continue
        best_material, best_score = ranked[0] if ranked else (None, 0.0)
        if best_material is not None and best_score >= MATCH_THRESHOLD:
            row['material'] = best_material
            row['method'] = 'name_fuzzy'
            row['score'] = round(best_score, 2)
            row['name_mismatch'] = False
            continue
        row['material'] = None
        row['method'] = 'unmatched'
        row['score'] = None
        row['name_mismatch'] = False

    to_present = []
    for row in rows:
        if row['material'] is not None:
            to_present.append(row['material'])
        to_present.extend(material for material, _score in row['suggestion_pairs'])
    presented = _present(scoped, to_present)
    result_rows = []
    for row in rows:
        material = row.pop('material')
        match = presented.get(material.pk) if material is not None else None
        if match is None and row['method'] != 'unmatched':
            row['method'] = 'unmatched'
            row['score'] = None
            row['name_mismatch'] = False
        suggestions = []
        for candidate, score in row.pop('suggestion_pairs'):
            payload = presented.get(candidate.pk)
            if payload is None:
                continue
            suggestions.append({**payload, 'score': round(score, 2)})
        result = {
            'sap': row['sap'],
            'name': row['name'],
            'percentage': row['percentage'],
            'percentage_raw': row['percentage_raw'],
            'percentage_valid': row['percentage_valid'],
            'match': match,
            'suggestions': suggestions,
            'method': row['method'],
            'score': row['score'],
            'name_mismatch': row['name_mismatch'],
        }
        if group_mode:
            for key in (
                'alt_group', 'alt_group_raw', 'alt_group_valid',
                'alt_strategy', 'alt_strategy_raw', 'alt_strategy_valid',
                'alt_priority', 'alt_priority_raw', 'alt_priority_valid',
                'usage_percent', 'usage_percent_raw', 'usage_percent_valid',
            ):
                result[key] = row[key]
        result_rows.append(result)
    return {'rows': result_rows, 'skipped': parsed['skipped'], 'error': None}


def _split_columns(line, use_tab, group_mode=False):
    width = 7 if group_mode else 3
    if use_tab or '\t' in line:
        parts = [part.strip() for part in line.split('\t')]
        while len(parts) < width:
            parts.append('')
        return tuple(parts[:width])

    parts = [part.strip() for part in re.split(r'\s{2,}', line.strip()) if part.strip()]
    if len(parts) >= 3:
        found = (parts[0], parts[1], parts[2])
    elif len(parts) == 2:
        found = (parts[0], parts[1], '')
    else:
        tokens = line.split()
        if len(tokens) >= 2 and _parse_percentage(tokens[-1]) is not None:
            found = (tokens[0].strip(), ' '.join(tokens[1:-1]).strip(), tokens[-1].strip())
        elif len(tokens) == 1:
            found = (tokens[0].strip(), '', '')
        else:
            found = ('', '', '')
    if group_mode:
        return found + ('', '', '', '')
    return found


def _alt_fields(parts):
    """四列都读得出来才算这行的替代信息有效。空着算有效。"""
    group_raw, strategy_raw, priority_raw, usage_raw = (list(parts) + ['', '', '', ''])[:4]
    group, group_valid = _parse_group(group_raw)
    strategy, strategy_valid = _parse_strategy(strategy_raw)
    priority, priority_valid = _parse_priority(priority_raw)
    usage, usage_valid = _parse_usage(usage_raw)
    return {
        'alt_group': group,
        'alt_group_raw': group_raw,
        'alt_group_valid': group_valid,
        'alt_strategy': strategy,
        'alt_strategy_raw': strategy_raw,
        'alt_strategy_valid': strategy_valid,
        'alt_priority': priority,
        'alt_priority_raw': priority_raw,
        'alt_priority_valid': priority_valid,
        'usage_percent': usage,
        'usage_percent_raw': usage_raw,
        'usage_percent_valid': usage_valid,
    }


def _parse_group(raw):
    text = _to_halfwidth(raw or '').strip().upper()
    if not text:
        return '', True
    if _GROUP.match(text):
        return text, True
    return '', False


def _parse_strategy(raw):
    text = _fold(raw)
    if not text:
        return '', True
    value = _STRATEGY_VALUES.get(text)
    if value is None:
        return '', False
    return value, True


def _parse_priority(raw):
    text = _to_halfwidth(raw or '').strip()
    if not text:
        return '', True
    if not re.fullmatch(r'\d+', text):
        return '', False
    number = int(text)
    if not 1 <= number <= 99:
        return '', False
    return str(number), True


def _parse_usage(raw):
    text = (raw or '').strip()
    if not text:
        return None, True
    parsed = _parse_percentage(text)
    if parsed is None:
        return None, False
    if Decimal(parsed) > Decimal('100'):
        return None, False
    decimals = parsed.split('.')[1] if '.' in parsed else ''
    if len(decimals) > 2:
        return None, False
    return parsed, True


def _is_header(sap, name, percentage_raw, extras=()):
    """只认表头措辞。SAP 编码里出现 SAP 两个字母不算表头。"""
    if _parse_percentage(percentage_raw) is not None:
        return False
    cells = [_fold(sap), _fold(name), _fold(percentage_raw)]
    cells.extend(_fold(cell) for cell in extras)
    return any(cell in _HEADER_LABELS for cell in cells if cell)


def _parse_percentage(raw):
    """返回去掉尾随零的数字字符串，无法解析时返回 None。不把 60 收成 0.6。"""
    text = _to_halfwidth(raw or '')
    text = re.sub(r'[\s%]', '', text)
    if not text:
        return None
    if ',' in text and '.' not in text:
        text = text.replace(',', '.')
    else:
        text = text.replace(',', '')
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0:
        return None
    number = number.quantize(_PERCENT_QUANT)
    digits = number.as_tuple().digits
    decimals = max(-number.as_tuple().exponent, 0)
    if len(digits) - decimals > 12:
        return None
    rendered = format(number, 'f')
    if '.' in rendered:
        rendered = rendered.rstrip('0').rstrip('.')
    return rendered or '0'


def _to_halfwidth(value):
    chars = []
    for char in value:
        code = ord(char)
        if 0xFF01 <= code <= 0xFF5E:
            chars.append(chr(code - 0xFEE0))
        elif char == '　':
            chars.append(' ')
        else:
            chars.append(char)
    return ''.join(chars)


def _code_key(value):
    return re.sub(r'\s+', '', _to_halfwidth(value or '')).upper()


def _fold(value):
    return re.sub(r'\s+', '', _to_halfwidth(value or '').casefold())


def _score(query, material):
    folded = _fold(query)
    if not folded:
        return 0.0
    targets = [
        material.name or '',
        material.model_name or '',
        f'{material.name or ""} {material.model_name or ""}',
    ]
    best = 0.0
    for target in targets:
        folded_target = _fold(target)
        if not folded_target:
            continue
        best = max(best, SequenceMatcher(None, folded, folded_target).ratio())
    return best


def _scoped_materials(user):
    from app_raw_material.models import RawMaterial
    from common_utils.autocomplete_registry import get_registry

    queryset = RawMaterial.objects.all()
    entry = get_registry().get('raw_material')
    access_filter = entry.get('access_filter') if entry else None
    if access_filter:
        queryset = access_filter(user, queryset)
    return queryset


def _sap_hits(queryset, codes):
    annotated = queryset.annotate(
        _code=Upper(Replace(
            Coalesce('warehouse_code', Value('')),
            Value(' '),
            Value(''),
        ))
    ).filter(_code__in=list(codes)).order_by('pk')
    found = {}
    for material in annotated:
        found.setdefault(material._code, material)
    return found


def _ranked_name_matches(queryset, name):
    """候选按名称相似度从高到低。同分取主键较小的，结果稳定。"""
    candidates = list(_name_candidates(queryset, name))
    if not candidates:
        for token in _tokens(name):
            if _fold(token) == _fold(name):
                continue
            candidates = list(_name_candidates(queryset, token))
            if candidates:
                break
    scored = [(material, _score(name, material)) for material in candidates]
    scored.sort(key=lambda item: (item[1], -item[0].pk), reverse=True)
    return scored


def _merge_suggestions(sap_material, ranked):
    """精确 SAP 固定排第一，其余按名称匹配度。"""
    pairs = []
    seen = set()
    if sap_material is not None:
        pairs.append((sap_material, 1.0))
        seen.add(sap_material.pk)
    for material, score in ranked:
        if material.pk in seen:
            continue
        seen.add(material.pk)
        pairs.append((material, score))
        if len(pairs) >= SUGGESTION_LIMIT:
            break
    return pairs[:SUGGESTION_LIMIT]


def _name_candidates(queryset, query):
    folded = query.strip()
    if len(folded) < 2:
        return queryset.none()
    return queryset.filter(
        Q(name__icontains=folded) | Q(model_name__icontains=folded)
    ).only('pk', 'name', 'model_name').order_by('pk')[:CANDIDATE_LIMIT]


def _tokens(name):
    parts = re.findall(r'[0-9A-Za-z一-鿿]+', _to_halfwidth(name or ''))
    parts = [part for part in parts if len(part) >= 2]
    parts.sort(key=len, reverse=True)
    return parts


def _present(queryset, materials):
    """用自动补全同一套文案，带回 value / text / stock_qty。"""
    from common_utils.autocomplete_registry import get_registry

    pks = []
    seen = set()
    for material in materials:
        if material.pk in seen:
            continue
        seen.add(material.pk)
        pks.append(material.pk)
    if not pks:
        return {}

    loaded = list(
        queryset.filter(pk__in=pks).select_related('category').prefetch_related('plants')
    )
    by_pk = {material.pk: material for material in loaded}
    ordered = [by_pk[pk] for pk in pks if pk in by_pk]
    entry = get_registry().get('raw_material')
    bulk = entry.get('bulk_formatter') if entry else None
    if bulk:
        formatted = bulk(ordered)
    else:
        formatted = [{'value': material.pk, 'text': material.name, 'stock_qty': None} for material in ordered]
    presented = {}
    for item in formatted:
        presented[item['value']] = {
            'value': item['value'],
            'text': item.get('text') or '',
            'stock_qty': item.get('stock_qty'),
        }
    return presented
