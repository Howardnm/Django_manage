"""配方测试结果：工单结果聚合成手动录入。"""
from collections import Counter
from decimal import Decimal
from statistics import mean


def aggregate_order_results(test_config, items):
    """工单结果 → (数值均值, 文本众数)。没有可聚合的值时两者都空。"""
    if test_config.data_type == 'NUMBER':
        vals = [item.value for item in items if item.value is not None]
        if not vals:
            return None, ''
        return round(mean(vals), 3), ''
    texts = [item.value_text for item in items if item.value_text]
    if not texts:
        return None, ''
    return None, Counter(texts).most_common(1)[0][0]


def write_manual_means_if_empty(formula_ids):
    """配方还没有任何手动测试结果时，用全部工单结果的均值或众数补上。

    已有任意一条手动记录的配方整份跳过：不覆盖，也不给其他测试项补值。
    之后再次回写同样跳过，所以第一次写入的均值不会被后续工单结果刷新。
    测试日期和备注留空，与均值页在没有旧手动记录时的预填一致。

    Returns: 新建的手动记录数。
    """
    from app_formula.models import FormulaTestResult

    targets = [pk for pk in set(formula_ids) if pk]
    if not targets:
        return 0

    has_manual = set(
        FormulaTestResult.objects.filter(
            formula_id__in=targets,
            production_order__isnull=True,
        ).values_list('formula_id', flat=True).distinct()
    )
    targets = [pk for pk in targets if pk not in has_manual]
    if not targets:
        return 0

    grouped = {}
    order_results = FormulaTestResult.objects.filter(
        formula_id__in=targets,
        production_order__isnull=False,
    ).select_related('test_config')
    for result in order_results:
        grouped.setdefault((result.formula_id, result.test_config_id), []).append(result)

    created = 0
    for (formula_id, _test_config_id), items in grouped.items():
        test_config = items[0].test_config
        value, value_text = aggregate_order_results(test_config, items)
        if value is None and not value_text:
            continue
        FormulaTestResult.objects.create(
            formula_id=formula_id,
            test_config=test_config,
            production_order=None,
            value=Decimal(f'{value:.3f}') if value is not None else None,
            value_text=value_text or '',
        )
        created += 1
    return created
