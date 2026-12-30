from django import template
from urllib.parse import urlencode

register = template.Library()

@register.simple_tag(takes_context=True)
def url_replace(context, **kwargs):
    """
    用于在模板链接中保留当前的 URL 参数（如 q=xxx, sort=xxx），并更新指定的参数（如 page=2）。
    用法：{% url_replace page=page_obj.next_page_number %}
    """
    query = context['request'].GET.copy()
    for key, value in kwargs.items():
        query[key] = value
    return query.urlencode()


@register.filter
def sort_toggle(field_name, current_sort):
    """
    Toggles sorting order for a given field.
    If current_sort is 'field_name', returns '-field_name'.
    If current_sort is '-field_name', returns 'field_name'.
    Otherwise, returns 'field_name'.
    """
    if current_sort == field_name:
        return f"-{field_name}"
    elif current_sort == f"-{field_name}": # 修复：正确判断是否为降序
        return field_name
    else:
        return field_name


# smart_decimal 的唯一实现在 common_utils/formatting.py（与对比表序列化层共用）
from common_utils.formatting import exact_decimal, smart_decimal, test_result_decimal

# 保留同名 filter，模板侧零改动
register.filter(smart_decimal)
register.filter(exact_decimal)
register.filter(test_result_decimal)


@register.filter
def get_item(d, key):
    """从字典中按键取值，模板中用法：{{ my_dict|get_item:key }}。
    自动尝试 int/str 两种键类型，兼容 JSON 反序列化后的字符串键。"""
    if d is None:
        return None
    try:
        if hasattr(d, 'get'):
            val = d.get(key)
            if val is not None:
                return val
            # JSON 反序列化后 key 是字符串，模板中常传整数
            alt_key = str(key) if isinstance(key, int) else (int(key) if isinstance(key, str) and key.isdigit() else None)
            if alt_key is not None:
                return d.get(alt_key)
            return None
        return d[key]
    except (KeyError, TypeError, IndexError):
        return None


@register.filter
def contrast_color(hex_color):
    """
    根据背景色 hex 值计算高对比度文字颜色（黑或白）。
    使用 W3C 相对亮度算法：L > 0.179 返回 #000，否则返回 #fff。
    用法：{{ mat.rgb_value|contrast_color }}
    """
    if not hex_color or not hex_color.startswith('#'):
        return '#000'
    hex_color = hex_color.lstrip('#')
    if len(hex_color) < 6:
        return '#000'
    try:
        r = int(hex_color[0:2], 16) / 255.0
        g = int(hex_color[2:4], 16) / 255.0
        b = int(hex_color[4:6], 16) / 255.0
    except (ValueError, IndexError):
        return '#000'

    def linearize(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linearize(r) + 0.7152 * linearize(g) + 0.0722 * linearize(b)
    return '#000' if luminance > 0.179 else '#fff'


@register.simple_tag(takes_context=True)
def sort_url_multi(context, field):
    """
    【新增】多字段排序链接生成器
    逻辑：
    1. 获取当前所有 sort 参数
    2. 如果 field 不在其中，追加 sort=field
    3. 如果 field 在其中，变为 sort=-field
    4. 如果 -field 在其中，移除该排序 (取消)
    """
    request = context['request']
    query = request.GET.copy()
    current_sorts = query.getlist('sort')
    
    new_sorts = []
    found = False
    for s in current_sorts:
        if s == field:
            new_sorts.append(f"-{field}")
            found = True
        elif s == f"-{field}":
            found = True
        else:
            new_sorts.append(s)
            
    if not found:
        new_sorts.append(field)
        
    query.setlist('sort', new_sorts)
    return query.urlencode()


@register.simple_tag(takes_context=True)
def document_title(context):
    """浏览器标签标题。见 common_utils.page_titles。"""
    from common_utils.page_titles import resolve_title

    request = context.get('request')
    match = getattr(request, 'resolver_match', None)
    view_name = getattr(match, 'view_name', None)
    return resolve_title(view_name, context)


@register.inclusion_tag('apps/list_modules/url_tabs.html', takes_context=True)
def url_tabs(context, tabs, param='status', active=None, style='tabs', reset_page=True, bs_tabs=False):
    """通用 URL 参数 Tab / 按钮组组件。

    用法：
        {% url_tabs tabs=status_tabs param='status' %}
        {% url_tabs tabs=std_tabs param='std' style='buttons' %}

    tabs 形如 [{'value':..., 'label':..., 'icon':...?, 'short':...?}]，tabs[0] 为默认值。
    切换时保留当前 GET 参数（q/sort 等），默认重置 page=1。
    active 默认由 request.GET.get(param, tabs[0]['value']) 推导（须与 View 默认值一致）。
    """
    request = context['request']
    if not tabs:
        return {'tabs': [], 'style': style, 'bs_tabs': bs_tabs}
    current = active if active is not None else request.GET.get(param, tabs[0]['value'])
    rendered = []
    for tab in tabs:
        query = request.GET.copy()
        query[param] = tab['value']
        if reset_page:
            query['page'] = 1
        rendered.append({
            'label': tab['label'],
            'short': tab.get('short', tab['label']),
            'icon': tab.get('icon', ''),
            'url': f"?{query.urlencode()}",
            'active': str(tab['value']) == str(current),
        })
    return {'tabs': rendered, 'style': style, 'bs_tabs': bs_tabs}
