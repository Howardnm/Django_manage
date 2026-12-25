/**
 * Mold Matrix Formset — 一套模具矩阵组件，同时服务：
 *   - order/form.html       (ProductionOrder 创建/编辑)
 *   - injection/form.html   (InjectionTask 创建)
 *
 * 自动检测模式：
 *   - Formset 模式：存在 #id_mold-TOTAL_FORMS → 使用 Django __prefix__ 替换
 *   - Legacy  模式：无 management form → 使用 __ROW__ 占位符替换
 *
 * 命名约定：
 *   - 模具选择：  name="mold-{N}" 或 name="mold__ROW_" (Legacy)
 *   - 变体列：    name="variant_qty_{row}_{formulaPk}" 或 name="variant_qty___ROW___{formulaPk}"
 *   - 删除标记：  name="mold-{N}-DELETE" 或 .mold-delete-flag (Legacy)
 */

function initMoldMatrix() {
    var totalForms = document.getElementById('id_mold-TOTAL_FORMS');

    if (totalForms) {
        initFormsetMode(totalForms);
    } else {
        initLegacyMode();
    }
}

/* ============ 穴数（Cavity Count）辅助函数 ============ */

/**
 * 根据行内 mold-select 的选中项，更新该行的穴数显示。
 * @param {HTMLElement} row — .mold-row 元素
 */
function updateCavityCell(row) {
    var select = row.querySelector('.mold-select');
    var cell = row.querySelector('.cavity-cell');
    if (!select || !cell) return;
    var selectedOption = select.options[select.selectedIndex];
    if (selectedOption && selectedOption.dataset.cavity) {
        cell.textContent = selectedOption.dataset.cavity + ' 穴';
    } else {
        cell.textContent = '—';
    }
}

/**
 * 遍历所有行，刷新穴数显示（用于页面初始化）。
 */
function refreshAllCavityCells() {
    var rows = document.querySelectorAll('#mold-matrix-body .mold-row');
    for (var i = 0; i < rows.length; i++) {
        updateCavityCell(rows[i]);
    }
}

/* ============ Formset 模式（Django modelformset_factory） ============ */

function initFormsetMode(totalForms) {
    var tbody = document.getElementById('mold-matrix-body');
    var rowTemplate = document.getElementById('mold-row-template');
    var addBtn = document.getElementById('add-mold-row');
    var matrixCard = document.getElementById('mold-matrix-card');

    if (!tbody || !rowTemplate || !addBtn || !matrixCard) return;

    var formulaPKs = JSON.parse(matrixCard.dataset.formulaPks || '[]');
    var rowHTML = rowTemplate.innerHTML;

    // 穴数初始化：页面加载时为已有行填充穴数
    refreshAllCavityCells();

    // 已有行的 TomSelect 由 base.html 建好，下拉挂到 body 由页面末尾的
    // bindFormulaTableDropdowns(document) 统一处理，这里不再对 tbody 单独绑。

    // 多版本时「统一填写」写回当前行全部版本数量；清空不覆盖，避免误清
    tbody.addEventListener('input', function (e) {
        if (!e.target.classList.contains('row-qty-fill')) return;
        var raw = e.target.value;
        if (raw === '') return;
        var qty = Number(raw);
        if (!isFinite(qty) || qty < 0) return;
        var row = e.target.closest('.mold-row');
        if (!row) return;
        var inputs = row.querySelectorAll('.qty-input');
        for (var i = 0; i < inputs.length; i++) {
            inputs[i].value = raw;
        }
    });

    // 模具切换时更新穴数（事件委托，兼容原生 select 和 TomSelect）
    tbody.addEventListener('change', function (e) {
        // TomSelect 初始化后仍会触发原生 change 事件，e.target 是原始 <select>
        if (e.target.classList.contains('mold-select')) {
            var row = e.target.closest('.mold-row');
            if (row) updateCavityCell(row);
        }
    });

    function appendMoldRow() {
        var idx = parseInt(totalForms.value);
        // __prefix__ (lowercase) = Django empty_form 渲染的占位符
        // __PREFIX__ (uppercase) = 模板中裸 <input> name 的占位符
        var newRowHTML = rowHTML
            .replace(/__prefix__/g, idx)
            .replace(/__PREFIX__/g, idx);
        tbody.insertAdjacentHTML('beforeend', newRowHTML);
        totalForms.value = idx + 1;
        var newRow = tbody.querySelector('.mold-row[data-row-index="' + idx + '"]');

        // 初始化新增行的 TomSelect
        if (newRow && window.TomSelect && typeof initLocalTomSelectAll === 'function') {
            setTimeout(function () {
                initLocalTomSelectAll(newRow);
                if (window.bindFormulaTableDropdowns) {
                    bindFormulaTableDropdowns(newRow);
                }
            }, 50);
        }
        return newRow;
    }

    // 新增行按钮
    addBtn.addEventListener('click', appendMoldRow);

    bindMoldPackages(tbody, appendMoldRow);

    // 删除行（事件委托）
    tbody.addEventListener('click', function (e) {
        var btn = e.target.closest('.delete-mold-row-btn');
        if (!btn) return;
        var row = btn.closest('.mold-row');
        if (!row) return;

        // 销毁行内 TomSelect 实例，避免残留
        if (window.TomSelect) {
            var moldSelect = row.querySelector('.mold-select');
            if (moldSelect && moldSelect.tomselect) {
                moldSelect.tomselect.destroy();
            }
        }

        var checkbox = row.querySelector('input[type=checkbox][name$="-DELETE"]');
        if (checkbox) checkbox.checked = true;
        row.style.display = 'none';
    });
}

/* ============ 预选组合包（工单页；没有按钮的页面什么都不做） ============ */

function bindMoldPackages(tbody, appendMoldRow) {
    var buttons = document.querySelectorAll('.js-mold-package');
    var dataEl = document.getElementById('mold-package-data');
    if (!buttons.length || !dataEl) return;
    var packages = JSON.parse(dataEl.textContent);

    function rowMoldId(row) {
        var select = row.querySelector('.mold-select');
        if (!select) return '';
        return select.tomselect ? String(select.tomselect.getValue()) : String(select.value);
    }

    function rowDeleted(row) {
        var checkbox = row.querySelector('input[type=checkbox][name$="-DELETE"]');
        return checkbox && checkbox.checked;
    }

    function writeQuantity(row, quantity) {
        row.querySelectorAll('.qty-input').forEach(function (input) {
            input.value = quantity;
        });
        var fill = row.querySelector('.row-qty-fill');
        if (fill) fill.value = quantity;
    }

    function setMold(row, moldId, quantity) {
        var select = row.querySelector('.mold-select');
        if (!select) return;
        var apply = function () {
            if (select.tomselect) {
                select.tomselect.setValue(String(moldId));
            } else {
                select.value = String(moldId);
                select.dispatchEvent(new Event('change', {bubbles: true}));
            }
            writeQuantity(row, quantity);
        };
        // 新增行的 TomSelect 在 50ms 后才建好，等它建好再写值
        if (window.TomSelect && !select.tomselect) {
            setTimeout(apply, 80);
        } else {
            apply();
        }
    }

    function markSelected(active) {
        buttons.forEach(function (btn) {
            var on = btn === active;
            btn.classList.toggle('btn-primary', on);
            btn.classList.toggle('btn-outline-primary', !on);
        });
    }

    buttons.forEach(function (btn) {
        btn.addEventListener('click', function (event) {
            event.preventDefault();
            var items = packages[btn.getAttribute('data-package-id')] || [];
            var wanted = {};
            items.forEach(function (item) {
                wanted[String(item.mold_id)] = item.quantity;
            });
            var used = {};
            tbody.querySelectorAll('.mold-row').forEach(function (row) {
                if (rowDeleted(row)) return;
                var moldId = rowMoldId(row);
                if (Object.prototype.hasOwnProperty.call(wanted, moldId)) {
                    writeQuantity(row, wanted[moldId]);
                    used[moldId] = true;
                } else {
                    writeQuantity(row, 0);
                }
            });
            items.forEach(function (item) {
                var moldId = String(item.mold_id);
                if (used[moldId]) return;
                var row = appendMoldRow();
                if (row) setMold(row, moldId, item.quantity);
            });
            markSelected(btn);
        });
    });

    tbody.addEventListener('input', function (event) {
        if (event.target.classList.contains('qty-input') || event.target.classList.contains('row-qty-fill')) {
            markSelected(null);
        }
    });
}

/* ============ Legacy 模式（injection/form.html，手动 HTML） ============ */

function initLegacyMode() {
    var tbody = document.getElementById('mold-matrix-body');
    var template = document.getElementById('mold-row-template');
    var moldCountInput = document.getElementById('mold_count');
    var addBtn = document.getElementById('add-mold-row');

    if (!tbody || !template || !moldCountInput || !addBtn) return;

    var tpl = template.innerHTML;

    function updateVisibleCount() {
        var visible = tbody.querySelectorAll('.mold-row:not([style*="display: none"])');
        moldCountInput.value = visible.length;
    }

    addBtn.addEventListener('click', function () {
        var totalRows = tbody.querySelectorAll('.mold-row').length;
        var newRow = tpl.replace(/__ROW_/g, totalRows);
        tbody.insertAdjacentHTML('beforeend', newRow);
        updateVisibleCount();
    });

    // 删除行（事件委托）
    tbody.addEventListener('click', function (e) {
        var btn = e.target.closest('.remove-mold-row');
        if (!btn) return;
        var row = btn.closest('.mold-row');
        if (!row) return;
        row.style.display = 'none';

        // 清空表单值（防止提交）
        var moldSelect = row.querySelector('.mold-select');
        if (moldSelect) moldSelect.value = '';
        row.querySelectorAll('.qty-input').forEach(function (input) {
            input.value = '0';
        });
        updateVisibleCount();
    });

    updateVisibleCount();
}

/* ============ 表单提交前同步（防御纵深） ============ */

document.addEventListener('DOMContentLoaded', function () {
    var form = document.getElementById('order-create-form') || document.getElementById('injection-form');
    if (!form) return;
    form.addEventListener('submit', function () {
        var tbody = document.getElementById('mold-matrix-body');
        var moldCountInput = document.getElementById('mold_count');
        if (!tbody || !moldCountInput) return;
        var visibleRows = tbody.querySelectorAll('.mold-row:not([style*="display: none"])');
        moldCountInput.value = visibleRows.length;
    });
});

/* ============ 初始化 ============ */

if (document.readyState !== 'loading') {
    initMoldMatrix();
} else {
    document.addEventListener('DOMContentLoaded', initMoldMatrix);
}
