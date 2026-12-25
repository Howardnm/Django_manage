from app_material.models.material import TestConfig


def group_test_configs(queryset=None):
    """按指标分类把测试配置砌成卡片数据。

    返回 [{'category': MetricCategory, 'items': [TestConfig, ...]}, ...]，
    顺序跟查询一致（分类排序、项排序）。
    """
    if queryset is None:
        queryset = TestConfig.objects.select_related('category').order_by('category__order', 'order')
    grouped = {}
    for test in queryset:
        if test.category not in grouped:
            grouped[test.category] = {'category': test.category, 'items': []}
        grouped[test.category]['items'].append(test)
    return list(grouped.values())
