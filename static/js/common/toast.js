/**
 * 全局即时提示 — 右上角堆叠的 Tabler alert，全部自动消失
 *
 * 两条入口：
 *   1. 整页加载：templates/includes/app_toasts.html 在 #app-toast-container 里渲染
 *      <div class="alert alert-danger alert-dismissible fade show" data-app-toast
 *           data-app-toast-level="error">…</div>，
 *      本文件扫描并接管它们（补图标、拆「加粗标题 + 明细」、启动自动消失）。
 *      配色与关闭按钮来自 Tabler 的 .alert-* / .alert-dismissible，不依赖 JS；
 *      服务端已带 fade show，JS 挂掉时消息仍可见。
 *   2. HTMX 请求：common_utils/middleware.py 在响应头写
 *      HX-Trigger: {"app:toast":[{"level":"success","message":"…"}]}
 *      htmx 在 swap 之前派发 app:toast（bubbles:true），这里先入队、下一拍再插入，
 *      避免被同一次同步 swap 换掉。
 *
 * 公开 API：
 *   window.appToast(level, message, opts)   level: debug|info|success|warning|error
 *   window.appToasts([{level, message}, …])
 *   事件 app:toast（detail.value 为数组，或 detail 本身是数组 / 单个对象）
 *
 * 依赖：tabler.min.js（window.tabler.Alert，Tabler 1.4 没有 window.bootstrap）。
 *       缺失时降级：容器加 .app-toast-container--plain，由 toast.css 补基础外观，
 *       本文件用 setTimeout 实现自动消失与悬停暂停。
 *
 * 安全约定：动态提示一律用 textContent 写入，不拼 HTML 字符串。
 * 规范：ES5 IIFE，全局函数挂 window（与 js/common/*.js 一致）；无硬编码 URL。
 */
(function () {
    'use strict';

    var CONTAINER_ID = 'app-toast-container';
    var CONTAINER_CLASS = 'app-toast-container';
    var PLAIN_CLASS = 'app-toast-container--plain';
    var SELECTOR = '.alert[data-app-toast]';
    var CONTENT_SELECTOR = '.app-toast-content';
    var MAX_VISIBLE = 5;
    var DEFAULT_DELAY = 4000;

    // 等级 → Tabler alert 配色类 / Tabler Icons 图标 / 无障碍角色。
    // Tabler 没有 alert-debug，debug 归到 secondary。
    var LEVELS = {
        debug: { alert: 'alert-secondary', icon: 'ti-bug', role: 'status' },
        info: { alert: 'alert-info', icon: 'ti-info-circle', role: 'status' },
        success: { alert: 'alert-success', icon: 'ti-circle-check', role: 'status' },
        warning: { alert: 'alert-warning', icon: 'ti-alert-triangle', role: 'status' },
        error: { alert: 'alert-danger', icon: 'ti-alert-circle', role: 'alert' }
    };
    var LEVEL_KEYS = ['debug', 'info', 'success', 'warning', 'error'];

    var queue = [];
    var flushTimer = null;

    // ── 工具 ────────────────────────────────────────────────
    function normalizeLevel(level) {
        var key = String(level == null ? '' : level).toLowerCase();
        // hasOwnProperty：挡掉 constructor / toString 这类继承来的键
        return Object.prototype.hasOwnProperty.call(LEVELS, key) ? key : 'info';
    }

    function tablerAlert() {
        var ui = window.tabler || window.bootstrap;
        return (ui && ui.Alert && ui.Alert.getOrCreateInstance) ? ui.Alert : null;
    }

    function getContainer() {
        if (!document.body) return null;
        var box = document.getElementById(CONTAINER_ID);
        if (!box) {
            box = document.createElement('div');
            box.id = CONTAINER_ID;
            box.className = CONTAINER_CLASS;
            box.setAttribute('aria-live', 'polite');
            box.setAttribute('aria-atomic', 'false');
            document.body.appendChild(box);
        }
        if (!tablerAlert()) box.classList.add(PLAIN_CLASS);
        return box;
    }

    function contentOf(el) {
        return el.querySelector(CONTENT_SELECTOR) || el;
    }

    function rawText(el) {
        return contentOf(el).textContent || '';
    }

    function liveToasts(box) {
        var list = box.querySelectorAll(SELECTOR);
        var out = [];
        for (var i = 0; i < list.length; i++) {
            if (!list[i]._appToastHiding && !list[i]._appToastRemoved) out.push(list[i]);
        }
        return out;
    }

    // ── 移除 ────────────────────────────────────────────────
    // 收尾：清自己的计时器与标记；元素和 Tabler 实例由调用方负责。
    //   - 走 Tabler close() 时，_destroyElement() 已经 element.remove() + dispose()，
    //     再调 dispose() 只会把已置 null 的属性再置一遍，没有必要；
    //   - 没有 Tabler 实例时由 destroy() 自己摘 DOM。
    function destroy(el) {
        if (el._appToastRemoved) return;
        el._appToastRemoved = true;
        var state = el._appToastState;
        if (state && state.timer) { clearTimeout(state.timer); state.timer = null; }
        if (el.parentNode) el.parentNode.removeChild(el);
    }

    // 隐藏：优先交给 Tabler 走 close → closed.bs.alert（带淡出）→ destroy；无实例时直接销毁。
    function hideToast(el) {
        if (el._appToastHiding || el._appToastRemoved) return;
        el._appToastHiding = true;   // 从 liveToasts 里剔除，不再参与去重与上限
        var state = el._appToastState;
        if (state && state.timer) { clearTimeout(state.timer); state.timer = null; }
        var Alert = tablerAlert();
        if (Alert && el.classList.contains('show')) {
            try { Alert.getOrCreateInstance(el).close(); return; } catch (e) { /* 落到下面直接销毁 */ }
        }
        destroy(el);
    }

    // ── 自动消失计时（Tabler Alert 没有 autohide，统一由这里负责）──
    function schedule(el) {
        var state = el._appToastState;
        state.timer = setTimeout(function () { hideToast(el); }, state.remaining);
    }

    function pause(el) {
        var state = el._appToastState;
        if (!state || state.paused) return;
        state.paused = true;
        state.remaining = Math.max(0, state.remaining - (Date.now() - state.startedAt));
        clearTimeout(state.timer);
        state.timer = null;
    }

    function resume(el) {
        var state = el._appToastState;
        if (!state || !state.paused) return;
        state.paused = false;
        state.startedAt = Date.now();
        schedule(el);
    }

    // ── 渲染 ────────────────────────────────────────────────
    // 多行消息：首行 = 加粗标题（.alert-heading），其余 = 明细（.alert-description）。
    // 单行消息：直接裸文本，不加 .alert-description —— Tabler 给它的是灰色
    // （--tblr-secondary），而 Tabler 文档示例里的单行 alert 是正文默认色。
    function renderContent(el, text) {
        var content = contentOf(el);
        while (content.firstChild) content.removeChild(content.firstChild);

        var lines = String(text == null ? '' : text).split('\n');
        while (lines.length && !lines[0].trim()) lines.shift();
        while (lines.length && !lines[lines.length - 1].trim()) lines.pop();

        if (lines.length <= 1) {
            content.textContent = lines.join('');
            return;
        }
        var h = document.createElement('div');
        h.className = 'alert-heading';
        h.textContent = lines.shift();
        content.appendChild(h);

        var body = document.createElement('div');
        body.className = 'alert-description';
        body.textContent = lines.join('\n');
        content.appendChild(body);
    }

    function applyLevel(el, level) {
        var key = normalizeLevel(level);
        var spec = LEVELS[key];
        for (var i = 0; i < LEVEL_KEYS.length; i++) {
            el.classList.remove(LEVELS[LEVEL_KEYS[i]].alert);
        }
        el.classList.add(spec.alert);
        el.setAttribute('data-app-toast-level', key);
        el.setAttribute('role', spec.role);
        el.setAttribute('aria-atomic', 'true');
        return key;
    }

    function ensureIcon(el, key) {
        var content = contentOf(el);
        if (el.querySelector('.alert-icon')) return;
        var icon = document.createElement('i');
        icon.className = 'ti ' + LEVELS[key].icon + ' alert-icon';
        icon.setAttribute('aria-hidden', 'true');
        el.insertBefore(icon, content);
    }

    // text 省略时从 DOM 读（服务端渲染的）；动态创建的直接传进来，
    // 否则读到的是还没填内容的空容器。
    function activate(el, level, opts, text) {
        var delay = (opts && Number(opts.delay) > 0) ? Number(opts.delay) : DEFAULT_DELAY;
        var key = applyLevel(el, level);
        renderContent(el, text === undefined ? rawText(el) : text);
        ensureIcon(el, key);

        el._appToastState = { remaining: delay, startedAt: Date.now(), timer: null, paused: false };
        schedule(el);

        if (el._appToastBound) return;
        el._appToastBound = true;
        ['mouseover', 'focusin'].forEach(function (name) {
            el.addEventListener(name, function () { pause(el); });
        });
        ['mouseout', 'focusout'].forEach(function (name) {
            el.addEventListener(name, function () { resume(el); });
        });
        // Tabler 的 EventHandler.trigger 用完整命名空间名派发原生事件，
        // 所以 addEventListener('closed.bs.alert') 能收到；此时元素已被 Tabler 移除。
        el.addEventListener('closed.bs.alert', function () { destroy(el); });
        // 用户点关闭按钮时 Tabler 的 data-api 直接调 close()，不经过 hideToast()。
        // 在 close.bs.alert（close 之前触发）里停掉计时器，避免淡出过程中计时器再调一次 close()。
        el.addEventListener('close.bs.alert', function () {
            el._appToastHiding = true;
            var state = el._appToastState;
            if (state && state.timer) { clearTimeout(state.timer); state.timer = null; }
        });
        var close = el.querySelector('[data-bs-dismiss="alert"]');
        if (close) {
            close.addEventListener('click', function () {
                // Tabler 的 data-api 也会处理；这里兜底（无 Tabler 的页面 / 元素没被 data-api 覆盖）
                if (!tablerAlert()) hideToast(el);
            });
        }
    }

    function buildToast() {
        var el = document.createElement('div');
        el.className = 'alert alert-dismissible fade';
        el.setAttribute('data-app-toast', '');

        var content = document.createElement('div');
        content.className = 'app-toast-content';

        var close = document.createElement('button');
        close.type = 'button';
        close.className = 'btn-close';
        close.setAttribute('data-bs-dismiss', 'alert');
        close.setAttribute('aria-label', '关闭');

        el.appendChild(content);
        el.appendChild(close);
        return el;
    }

    // ── 动态提示 ────────────────────────────────────────────
    function show(level, message, opts) {
        var text = String(message == null ? '' : message);
        if (!text.trim()) return null;
        var box = getContainer();
        if (!box) return null;

        var key = normalizeLevel(level);
        var live = liveToasts(box);
        for (var i = 0; i < live.length; i++) {
            if (live[i]._appToastKey === key + '\u0000' + text) return null;   // 重复点击 / 重复派发
        }
        while (live.length >= MAX_VISIBLE) hideToast(live.shift());   // 超出上限挤掉最旧的

        var el = buildToast();
        el._appToastKey = key + '\u0000' + text;
        box.appendChild(el);
        activate(el, key, opts, text);
        void el.offsetWidth;        // 强制回流，让 .fade 的淡入过渡真的跑起来
        el.classList.add('show');
        return el;
    }

    function enqueue(item) {
        queue.push(item);
        if (flushTimer) return;
        // htmx 的 HX-Trigger 在 swap 之前派发；延一拍插入，避免被同一次同步 swap 换掉
        flushTimer = setTimeout(flush, 0);
    }

    function flush() {
        flushTimer = null;
        var items = queue.splice(0, queue.length);
        for (var i = 0; i < items.length; i++) {
            show(items[i].level, items[i].message);
        }
    }

    function isArray(value) {
        return Object.prototype.toString.call(value) === '[object Array]';
    }

    function extractItems(evt) {
        var detail = evt && evt.detail;
        if (detail == null) return [];
        var value = (detail.value !== undefined) ? detail.value : detail;   // htmx 把数组包成 {value: [...]}
        if (typeof value === 'string') {
            try { value = JSON.parse(value); } catch (e) { value = { level: 'info', message: value }; }
        }
        if (isArray(value)) return value;
        if (value && typeof value === 'object') return [value];
        return [];
    }

    // ── 服务端渲染的提示 ────────────────────────────────────
    function initServerToasts() {
        var box = getContainer();
        if (!box) return;
        var list = box.querySelectorAll(SELECTOR);
        for (var i = 0; i < list.length; i++) {
            var el = list[i];
            // 用 JS 属性而不是 data-* 标记：htmx history 还原出的 DOM 节点是全新对象，需要重新接管
            if (el._appToastReady) continue;
            el._appToastReady = true;
            el._appToastKey = normalizeLevel(el.getAttribute('data-app-toast-level')) + '\u0000' + rawText(el);
            activate(el, el.getAttribute('data-app-toast-level'), null);
        }
    }

    // ── 挂载 ────────────────────────────────────────────────
    document.addEventListener('app:toast', function (evt) {
        var items = extractItems(evt);
        for (var i = 0; i < items.length; i++) {
            var it = items[i] || {};
            enqueue({ level: it.level, message: it.message });
        }
    });

    document.addEventListener('htmx:load', initServerToasts);
    document.addEventListener('htmx:afterSettle', initServerToasts);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initServerToasts);
    } else {
        initServerToasts();
    }

    window.appToast = function (level, message, opts) {
        return show(level, message, opts);
    };
    window.appToasts = function (items) {
        if (!isArray(items)) return;
        for (var i = 0; i < items.length; i++) {
            enqueue({ level: items[i] && items[i].level, message: items[i] && items[i].message });
        }
    };
})();
