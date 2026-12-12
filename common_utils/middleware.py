"""把 HTMX 请求里产生的 Django messages 变成当次响应里的即时 toast。

前端契约：static/js/common/toast.js 监听 `app:toast` 事件，读取
`evt.detail.value`（数组，元素为 `{level, message}`）。

为什么必须排在 MessageMiddleware 之后（列表更靠内）：
    响应阶段中间件链从内向外执行，本中间件的后半段先于
    MessageMiddleware.process_response 运行，因此可以在 storage.update(response)
    之前迭代 storage。迭代会置 used=True，update() 于是只写"迭代之后新加的"
    （此时为空）→ 消息不会残留到下一次整页 → 不会重复消费。
    放反了会先落 cookie/session 再消费 → toast 弹一次，下次整页再弹一次。

为什么只认 HX-Request：
    非 HTMX 的 fetch/XHR（X-Requested-With / Accept: application/json）不会读
    HX-Trigger，消费掉就等于丢消息；它们保持"下次整页出现"的原行为。

为什么 HX-Refresh / HX-Redirect / HX-Location / 3xx 不消费：
    htmx 2.0.8 的 handleAjaxResponse 先处理 HX-Trigger（htmx.js:4814），之后才处理
    HX-Refresh 并 location.reload()（:4833/:4842）。对这类响应发 toast 会被紧接着的
    整页导航销毁，而消息已被消费 → 真丢消息。保持不动则消息落 cookie，刷新后的整页
    由 templates/includes/app_toasts.html 渲染成 toast。
"""

import json
import logging
import re
from html import unescape

from django.contrib.messages import get_messages
from django.utils.html import strip_tags
from django.utils.safestring import SafeData

logger = logging.getLogger(__name__)

EVENT_NAME = "app:toast"
HEADER_NAME = "HX-Trigger"

# 响应头预算。nginx 的 proxy_buffer_size 默认 4k/8k，而 ensure_ascii 之后
# 中文 1 字 = 6 字节（\uXXXX），所以要留足余量。超预算时整体回滚（不丢，
# 退回"下次整页提示"），绝不"发一半丢一半"。
MAX_MESSAGES = 5
MAX_MESSAGE_CHARS = 250
MAX_HEADER_CHARS = 2000

# mark_safe 的消息（防未来有人再拼 HTML）在 header 通道里降级成纯文本：
# JSON 通道 + JS textContent，不允许任何 HTML 过去。
_BLOCK_BREAK_RE = re.compile(
    r"<\s*br\s*/?\s*>|</\s*(?:div|p|li|tr|h[1-6])\s*>", re.IGNORECASE
)


def _as_plain_text(value):
    """SafeData → 纯文本（块级标签转换行后剥标签）；普通字符串原样返回。"""
    text = str(value)
    if not isinstance(text, SafeData):
        return text
    text = _BLOCK_BREAK_RE.sub("\n", text)
    return unescape(strip_tags(text))


def _level_of(message):
    """取 message.level_tag；未知值归一为 info（与 toast.js 的归一规则一致）。"""
    tag = (getattr(message, "level_tag", "") or "").strip()
    return tag if tag in {"debug", "info", "success", "warning", "error"} else "info"


def _clip(text):
    if len(text) <= MAX_MESSAGE_CHARS:
        return text
    return text[:MAX_MESSAGE_CHARS].rstrip() + "…"


class HtmxToastMiddleware:
    """HTMX 请求：把尚未被消费的 messages 通过 HX-Trigger 交给前端 toast.js。

    只在"响应留在当前页面"时介入；其余情况原样返回，不迭代 storage。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            self._attach(request, response)
        except Exception:  # 提示功能绝不能把请求打成 500
            logger.exception(
                "HtmxToastMiddleware 处理失败 path=%s", getattr(request, "path", "?")
            )
        return response

    # ── 判定 ────────────────────────────────────────────────
    @staticmethod
    def _should_emit(request, response):
        if request.headers.get("HX-Request") != "true":
            return False
        # 历史回退：htmx 用裸 XHR + swap()，不经过 handleAjaxResponse → HX-Trigger 无效
        if request.headers.get("HX-History-Restore-Request"):
            return False
        if getattr(response, "streaming", False):
            return False
        if 300 <= response.status_code < 400:  # XHR 跟随重定向，302 上的头看不到
            return False

        headers = response.headers
        # 保守起见：值不区分大小写地等于 true 就不发（htmx 只在 === 'true' 时 reload，
        # 但多发一次不会丢消息，少发一次才会）
        if (headers.get("HX-Refresh") or "").strip().lower() == "true":
            return False
        if headers.get("HX-Redirect") or headers.get("HX-Location"):
            return False
        if headers.get(HEADER_NAME):
            # 不覆盖别人的触发器；消息留给下一次整页
            logger.warning("响应已带 %s，放弃即时提示 path=%s", HEADER_NAME, request.path)
            return False
        return True

    # ── 主流程 ──────────────────────────────────────────────
    def _attach(self, request, response):
        if not self._should_emit(request, response):
            return

        storage = get_messages(request)
        if not hasattr(storage, "used"):
            return  # MessageMiddleware 未生效
        if storage.used:
            # 模板或视图已经迭代过 → 消息已在本次响应体里，再弹一次就是重复
            return

        try:
            if len(storage) > MAX_MESSAGES:
                logger.warning(
                    "本次 HTMX 请求有 %d 条 messages，超过上限 %d，退回整页提示 path=%s",
                    len(storage), MAX_MESSAGES, request.path,
                )
                return

            items = [
                {"level": _level_of(m), "message": _clip(_as_plain_text(m))}
                for m in storage  # __iter__ → used=True
            ]
            if not items:
                return
            header = self._build_header(items)
        except Exception:
            self._rollback(storage)
            raise

        if header is None:
            self._rollback(storage)
            return
        response.headers[HEADER_NAME] = header

    @staticmethod
    def _build_header(items):
        """返回 ASCII JSON 头值；超预算返回 None。

        ensure_ascii=True 是硬性要求：Django 对非 latin-1 的响应头值做 MIME 编码
        （=?utf-8?b?...?=），htmx 的 handleTriggerHeader 只认 `{` 开头 → 中文消息
        会被静默丢弃。payload 用数组，htmx 会包成 {value: [...]}，也就不会因为
        detail 里的 target 键被改派发元素。
        """
        value = json.dumps(
            {EVENT_NAME: items}, ensure_ascii=True, separators=(",", ":")
        )
        if len(value) > MAX_HEADER_CHARS:
            logger.warning(
                "%s 长度 %d 超过预算 %d，退回整页提示", HEADER_NAME, len(value), MAX_HEADER_CHARS
            )
            return None
        return value

    @staticmethod
    def _rollback(storage):
        """撤销"已消费"状态，让 MessageMiddleware 把消息原样存回 cookie/session。

        __iter__ 只把 _queued_messages 并入 _loaded_messages 并置 used=True；
        把 used 改回 False 之后 update() 走 added_new 分支重存 loaded + queued，
        语义与"从未迭代过"一致；消息若只来自 cookie（added_new 为假）则 update()
        不动 cookie，消息仍在浏览器里 → 两种情况都不丢。
        """
        try:
            storage.used = False
        except Exception:
            logger.warning("回滚 messages used 标记失败", exc_info=True)
