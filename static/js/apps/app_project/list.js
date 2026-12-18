/* ==========================================
   项目列表 — 跟随光标的全文浮层（项目名称、最新进展）
   依赖: 无（不使用 Bootstrap Tooltip）
   触发: 带 data-float 的单元格或链接
   ========================================== */

document.addEventListener('DOMContentLoaded', function () {
    const anchor = document.querySelector('[data-float]');
    const table = anchor && anchor.closest('table');
    if (!table) return;

    const OFFSET = 16;
    const floatEl = document.createElement('div');
    floatEl.className = 'project-latest-remark-float';
    floatEl.setAttribute('role', 'tooltip');
    document.body.appendChild(floatEl);

    let activeEl = null;

    function hide() {
        activeEl = null;
        floatEl.style.display = 'none';
        floatEl.textContent = '';
    }

    function place(event) {
        const margin = 8;
        floatEl.style.display = 'block';
        const rect = floatEl.getBoundingClientRect();
        let left = event.clientX + OFFSET;
        let top = event.clientY + OFFSET;
        if (left + rect.width > window.innerWidth - margin) {
            left = event.clientX - OFFSET - rect.width;
        }
        if (top + rect.height > window.innerHeight - margin) {
            top = event.clientY - OFFSET - rect.height;
        }
        left = Math.max(margin, left);
        top = Math.max(margin, top);
        floatEl.style.left = left + 'px';
        floatEl.style.top = top + 'px';
    }

    table.addEventListener('mouseover', function (event) {
        const target = event.target.closest('[data-float]');
        if (!target || !table.contains(target)) {
            if (activeEl) hide();
            return;
        }
        const text = target.dataset.float;
        if (!text) {
            hide();
            return;
        }
        if (target !== activeEl) {
            activeEl = target;
            floatEl.textContent = text;
        }
        place(event);
    });

    table.addEventListener('mousemove', function (event) {
        if (!activeEl) return;
        place(event);
    });

    table.addEventListener('mouseleave', hide);

    const scroller = table.closest('.table-responsive');
    if (scroller) scroller.addEventListener('scroll', hide);
});
