"""HTMX 请求里产生的 messages 在当次响应里即时投递（HX-Trigger），不留到下一次整页。

对应的前端：static/js/common/toast.js 监听 app:toast 事件。
对应的容器模板：templates/includes/app_toasts.html。

这里用本模块自带的 urlconf 走完整中间件栈，重点锁定三件事：
  - 留在当前页面的 HTMX 响应：消息进 HX-Trigger，且不再残留到下一次整页（不重复消费）。
  - 会导致整页导航的响应（HX-Refresh / HX-Redirect / HX-Location / 3xx）以及
    历史回退请求：绝不动消息（否则 toast 会被紧接着的导航销毁且消息已被消费 → 真丢）。
  - 非 HTMX 的 fetch/XHR：不动消息（它们不读 HX-Trigger，消费掉就等于丢）。
"""

import json

from django.contrib import messages
from django.contrib.messages import get_messages
from django.http import HttpResponse
from django.template import Context, Template
from django.test import TestCase, override_settings
from django.urls import path
from django.utils.safestring import mark_safe

APP_TOASTS = Template('{% include "includes/app_toasts.html" %}')


# ── 仅供本测试使用的视图 ──────────────────────────────────────
def partial(request):
    """200 局部响应：消息应当即时弹出。"""
    messages.error(request, '仅数据所有者可编辑此记录。')
    return HttpResponse('<div id="part">局部</div>')


def refresh(request):
    """204 + HX-Refresh：消息必须留给刷新后的整页。"""
    messages.success(request, '已保存')
    return HttpResponse(status=204, headers={'HX-Refresh': 'true'})


def redirect(request):
    messages.info(request, '跳转前的消息')
    return HttpResponse(status=302, headers={'Location': '/toast/full/'})


def hx_redirect(request):
    messages.info(request, 'HX-Redirect 的消息')
    return HttpResponse(status=200, headers={'HX-Redirect': '/toast/full/'})


def hx_location(request):
    messages.info(request, 'HX-Location 的消息')
    return HttpResponse(status=200, headers={'HX-Location': '/toast/full/'})


def has_trigger(request):
    messages.info(request, '已有触发器')
    return HttpResponse('ok', headers={'HX-Trigger': 'someEvent'})


def rendered(request):
    """模板已经迭代过 messages → 中间件不能再弹一次。"""
    messages.warning(request, '模板已渲染')
    return HttpResponse(
        APP_TOASTS.render(Context({'messages': get_messages(request)}))
    )


def many(request):
    for i in range(6):
        messages.info(request, f'消息{i}')
    return HttpResponse('ok')


def long_message(request):
    messages.error(request, '错' * 400)
    return HttpResponse('ok')


def several_long_messages(request):
    """5 条 × 250 字 = 约 7500 字节 ASCII，远超 2000 预算 → 必须整体回滚。"""
    for i in range(5):
        messages.error(request, f'{i}' + '错' * 300)
    return HttpResponse('ok')


def safe_html(request):
    messages.error(request, mark_safe('<strong>保存失败</strong><br>• 第1行 牌号'))
    return HttpResponse('ok')


def levels(request):
    messages.info(request, '信息')
    messages.success(request, '成功')
    messages.warning(request, '警告')
    messages.error(request, '错误')
    return HttpResponse('ok')


def with_debug(request):
    """Django 默认 MESSAGE_LEVEL=INFO，debug 默认不入库；显式降低记录级别后才记录。"""
    messages.set_level(request, messages.constants.DEBUG)
    messages.debug(request, '调试')
    messages.error(request, '错误')
    return HttpResponse('ok')


def silent(request):
    return HttpResponse('ok')


def full(request):
    """整页：把 storage 交给容器模板渲染。"""
    return HttpResponse(
        APP_TOASTS.render(Context({'messages': get_messages(request)}))
    )


urlpatterns = [
    path('toast/partial/', partial),
    path('toast/refresh/', refresh),
    path('toast/redirect/', redirect),
    path('toast/hx-redirect/', hx_redirect),
    path('toast/hx-location/', hx_location),
    path('toast/has-trigger/', has_trigger),
    path('toast/rendered/', rendered),
    path('toast/many/', many),
    path('toast/long/', long_message),
    path('toast/several-long/', several_long_messages),
    path('toast/safe-html/', safe_html),
    path('toast/levels/', levels),
    path('toast/with-debug/', with_debug),
    path('toast/silent/', silent),
    path('toast/full/', full),
]

HX = {'HTTP_HX_REQUEST': 'true'}


@override_settings(ROOT_URLCONF=__name__)
class HtmxToastMiddlewareTests(TestCase):
    def _payload(self, response):
        """解析 HX-Trigger，并断言它是纯 ASCII、payload 用数组、没有 target 键。"""
        raw = response.headers['HX-Trigger']
        raw.encode('ascii')  # 非 ASCII 会直接 UnicodeEncodeError
        payload = json.loads(raw)
        self.assertNotIn('target', payload)
        self.assertIsInstance(payload['app:toast'], list)
        return payload['app:toast']

    # ── 即时投递 ────────────────────────────────────────────
    def test_partial_emits_trigger_and_consumes(self):
        resp = self.client.post('/toast/partial/', **HX)
        self.assertEqual(resp.status_code, 200)
        items = self._payload(resp)
        self.assertEqual(items, [{'level': 'error', 'message': '仅数据所有者可编辑此记录。'}])
        # 已消费：下一次整页不再出现（不重复）
        self.assertNotContains(self.client.get('/toast/full/'), 'data-app-toast-level')

    def test_levels_are_mapped(self):
        items = self._payload(self.client.post('/toast/levels/', **HX))
        self.assertEqual(
            [i['level'] for i in items],
            ['info', 'success', 'warning', 'error'],
        )

    def test_debug_level_is_carried_once_recorded(self):
        items = self._payload(self.client.post('/toast/with-debug/', **HX))
        self.assertEqual([i['level'] for i in items], ['debug', 'error'])

    def test_no_messages_no_header(self):
        resp = self.client.post('/toast/silent/', **HX)
        self.assertNotIn('HX-Trigger', resp.headers)

    def test_safe_html_message_is_downgraded_to_plain_text(self):
        items = self._payload(self.client.post('/toast/safe-html/', **HX))
        self.assertEqual(items[0]['message'], '保存失败\n• 第1行 牌号')
        self.assertNotIn('<', items[0]['message'])

    # ── 不消费：会整页导航 / 非 ajax 通道 ────────────────────
    def test_hx_refresh_keeps_messages_for_next_page(self):
        resp = self.client.post('/toast/refresh/', **HX)
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(resp.headers['HX-Refresh'], 'true')
        self.assertNotIn('HX-Trigger', resp.headers)
        page = self.client.get('/toast/full/')
        self.assertContains(page, 'data-app-toast-level="success"')
        self.assertContains(page, '已保存')

    def test_redirect_keeps_messages(self):
        resp = self.client.post('/toast/redirect/', **HX)
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('HX-Trigger', resp.headers)
        self.assertContains(self.client.get('/toast/full/'), '跳转前的消息')

    def test_hx_redirect_and_location_keep_messages(self):
        for url in ('/toast/hx-redirect/', '/toast/hx-location/'):
            with self.subTest(url=url):
                resp = self.client.post(url, **HX)
                self.assertNotIn('HX-Trigger', resp.headers)
                self.assertContains(self.client.get('/toast/full/'), '的消息')

    def test_history_restore_request_keeps_messages(self):
        resp = self.client.post(
            '/toast/partial/',
            HTTP_HX_REQUEST='true',
            HTTP_HX_HISTORY_RESTORE_REQUEST='true',
        )
        self.assertNotIn('HX-Trigger', resp.headers)
        self.assertContains(self.client.get('/toast/full/'), '仅数据所有者可编辑')

    def test_non_htmx_request_untouched(self):
        resp = self.client.post('/toast/partial/')
        self.assertNotIn('HX-Trigger', resp.headers)
        self.assertContains(self.client.get('/toast/full/'), '仅数据所有者可编辑')

    def test_existing_trigger_header_is_not_overwritten(self):
        resp = self.client.post('/toast/has-trigger/', **HX)
        self.assertEqual(resp.headers['HX-Trigger'], 'someEvent')
        self.assertContains(self.client.get('/toast/full/'), '已有触发器')

    # ── 防重复 ──────────────────────────────────────────────
    def test_already_rendered_messages_are_not_duplicated(self):
        resp = self.client.post('/toast/rendered/', **HX)
        self.assertNotIn('HX-Trigger', resp.headers)
        self.assertContains(resp, '模板已渲染')

    # ── 超预算：整体回滚，宁可延迟也不丢 ─────────────────────
    def test_too_many_messages_fall_back_without_losing(self):
        resp = self.client.post('/toast/many/', **HX)
        self.assertNotIn('HX-Trigger', resp.headers)
        self.assertContains(self.client.get('/toast/full/'), '消息5')

    def test_single_long_message_is_clipped_and_delivered_now(self):
        """单条超长：截断到 250 字后即时投递（尾部丢失，标题以 … 标示）。"""
        from common_utils.middleware import MAX_MESSAGE_CHARS

        items = self._payload(self.client.post('/toast/long/', **HX))
        self.assertEqual(items[0]['level'], 'error')
        self.assertEqual(len(items[0]['message']), MAX_MESSAGE_CHARS + 1)
        self.assertTrue(items[0]['message'].endswith('…'))
        # 已消费：截断后的版本不会在下次整页再出现
        self.assertNotContains(self.client.get('/toast/full/'), 'data-app-toast-level')

    def test_over_budget_messages_fall_back_without_losing(self):
        """总量超预算：整体回滚，完整消息留给下一次整页（宁延迟不丢）。"""
        resp = self.client.post('/toast/several-long/', **HX)
        self.assertNotIn('HX-Trigger', resp.headers)
        page = self.client.get('/toast/full/')
        self.assertContains(page, '错' * 300)
        self.assertContains(page, 'data-app-toast-level="error"')


class ToastWiringTests(TestCase):
    """静态资源与 base.html 的接线（不依赖运行中的浏览器）。"""

    def test_base_template_wiring(self):
        from django.template.loader import get_template

        source = get_template('base.html').template.source
        self.assertIn("js/common/toast.js' %}?v=2", source)
        self.assertIn("css/common/toast.css' %}?v=2", source)
        self.assertIn('includes/app_toasts.html', source)
        self.assertNotIn('message|safe', source)
        # 仍保留其它版本化资源（app_attachment 的回归断言依赖它）
        self.assertIn("js/apps/app_attachment/upload_size.js' %}?v=3", source)

    def test_middleware_order(self):
        from django.conf import settings

        middleware = list(settings.MIDDLEWARE)
        self.assertLess(
            middleware.index('django.contrib.messages.middleware.MessageMiddleware'),
            middleware.index('common_utils.middleware.HtmxToastMiddleware'),
            'HtmxToastMiddleware 必须在 MessageMiddleware 之后（更靠内），否则重复消费',
        )

    def test_toast_js_is_safe_and_self_contained(self):
        from django.conf import settings

        source = (settings.BASE_DIR / 'static/js/common/toast.js').read_text(encoding='utf-8')
        for forbidden in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'http://', 'https://'):
            self.assertNotIn(forbidden, source)

    def test_container_template_escapes_messages(self):
        from django.template.loader import get_template

        source = get_template('includes/app_toasts.html').template.source
        self.assertIn('{{ message }}', source)
        self.assertNotIn('|safe', source)
        self.assertIn('data-app-toast-level="{{ tag }}"', source)
        # Tabler alert 结构：配色类 + 关闭按钮 + 内容容器（标题/明细由 toast.js 拆分）
        self.assertIn('alert alert-dismissible fade show', source)
        self.assertIn('data-bs-dismiss="alert"', source)
        self.assertIn('class="app-toast-content"', source)

    def test_every_level_maps_to_a_real_tabler_alert_class(self):
        from django.contrib.messages import constants
        from django.contrib.messages.storage.base import Message
        from django.template import Context, Template

        template = Template('{% include "includes/app_toasts.html" %}')
        expected = {
            constants.DEBUG: ('alert-secondary', 'debug', 'status'),
            constants.INFO: ('alert-info', 'info', 'status'),
            constants.SUCCESS: ('alert-success', 'success', 'status'),
            constants.WARNING: ('alert-warning', 'warning', 'status'),
            constants.ERROR: ('alert-danger', 'error', 'alert'),
        }
        for level, (alert_class, data_level, role) in expected.items():
            with self.subTest(level=level):
                html = template.render(Context({'messages': [Message(level, 'x')]}))
                self.assertIn(f'alert-dismissible fade show {alert_class}"', html)
                self.assertIn(f'data-app-toast-level="{data_level}"', html)
                self.assertIn(f'role="{role}"', html)
