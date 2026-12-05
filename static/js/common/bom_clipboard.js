/* 只读 BOM 卡片：把 json_script 里的 TSV 写入粘贴板。 */
document.addEventListener('click', function (event) {
    var btn = event.target.closest('.copy-bom-clipboard');
    if (!btn) return;
    var node = document.getElementById(btn.getAttribute('data-clipboard-target'));
    if (!node) return;
    var text;
    try {
        text = JSON.parse(node.textContent);
    } catch (error) {
        return;
    }
    if (typeof text !== 'string' || !text) return;

    var original = btn.innerHTML;
    function markCopied() {
        btn.innerHTML = '<i class="ti ti-check me-1"></i>已复制';
        window.setTimeout(function () { btn.innerHTML = original; }, 2000);
    }
    function fallback() {
        var area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.top = '0';
        area.style.left = '-9999px';
        document.body.appendChild(area);
        area.select();
        var ok = false;
        try { ok = document.execCommand('copy'); } catch (error) { ok = false; }
        area.remove();
        return ok;
    }
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(markCopied).catch(function () {
            if (fallback()) markCopied();
        });
        return;
    }
    if (fallback()) markCopied();
});
