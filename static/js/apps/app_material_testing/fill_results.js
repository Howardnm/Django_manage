/* 测试结果录入 — 卡片内横滚下拉，以及新增测试项行。
   依赖: tomselect_remote.js、card_table_scroll.js、toast.js（均由 base 或本页引入） */
(function () {
    'use strict';

    function clearCell(cell) {
        cell.querySelectorAll('select').forEach(function (el) {
            if (el.tomselect) el.tomselect.destroy();
        });
        cell.textContent = '';
    }

    function isTaken(tcId, row) {
        var id = String(tcId);
        var rows = document.querySelectorAll('#results-matrix tr[data-test-config]');
        for (var i = 0; i < rows.length; i++) {
            if (rows[i] === row) continue;
            if (rows[i].getAttribute('data-test-config') === id) return true;
        }
        return false;
    }

    function ensureMetaInputs(row, tcId) {
        var dateCell = row.querySelector('.added-date');
        var remarkCell = row.querySelector('.added-remark');
        if (!dateCell || !remarkCell) return;
        var dateInput = dateCell.querySelector('input');
        if (!dateInput) {
            dateInput = document.createElement('input');
            dateInput.type = 'date';
            dateInput.className = 'form-control form-control-sm';
            dateInput.style.width = '130px';
            dateCell.appendChild(dateInput);
        }
        dateInput.name = 'test_date_' + tcId;
        var remarkInput = remarkCell.querySelector('input');
        if (!remarkInput) {
            remarkInput = document.createElement('input');
            remarkInput.type = 'text';
            remarkInput.className = 'form-control form-control-sm';
            remarkInput.style.width = '100px';
            remarkCell.appendChild(remarkInput);
        }
        remarkInput.name = 'remark_' + tcId;
    }

    function clearConfig(row) {
        row.setAttribute('data-test-config', '');
        row.querySelectorAll('.added-value').forEach(clearCell);
        var dateInput = row.querySelector('.added-date input');
        if (dateInput) dateInput.removeAttribute('name');
        var remarkInput = row.querySelector('.added-remark input');
        if (remarkInput) remarkInput.removeAttribute('name');
    }

    function fillCells(row, tcId, meta) {
        var type = (meta && meta.data_type) || 'NUMBER';
        var unit = (meta && meta.unit) || '';
        var options = (meta && meta.options) || [];
        row.setAttribute('data-test-config', String(tcId));
        row.querySelectorAll('.added-value').forEach(function (cell) {
            clearCell(cell);
            var formulaId = cell.getAttribute('data-formula');
            if (type === 'NUMBER') {
                var group = document.createElement('div');
                group.className = 'input-group input-group-sm';
                var input = document.createElement('input');
                input.type = 'number';
                input.name = 'value_' + tcId + '_' + formulaId;
                input.className = 'form-control form-control-sm result-input';
                input.step = '0.0001';
                input.placeholder = '-';
                group.appendChild(input);
                if (unit) {
                    var addon = document.createElement('span');
                    addon.className = 'input-group-text';
                    addon.textContent = unit;
                    group.appendChild(addon);
                }
                cell.appendChild(group);
            } else if (type === 'SELECT') {
                var select = document.createElement('select');
                select.name = 'value_text_' + tcId + '_' + formulaId;
                select.className = 'form-select form-select-sm form-select-search';
                var empty = document.createElement('option');
                empty.value = '';
                empty.textContent = '--';
                select.appendChild(empty);
                options.forEach(function (opt) {
                    var option = document.createElement('option');
                    option.value = opt;
                    option.textContent = opt;
                    select.appendChild(option);
                });
                cell.appendChild(select);
            } else {
                var text = document.createElement('input');
                text.type = 'text';
                text.name = 'value_text_' + tcId + '_' + formulaId;
                text.className = 'form-control form-control-sm result-input';
                text.placeholder = '-';
                cell.appendChild(text);
            }
        });
        ensureMetaInputs(row, tcId);
        if (type === 'SELECT' && window.initLocalTomSelectAll) {
            initLocalTomSelectAll(row);
        }
        if (window.bindFormulaTableDropdowns) {
            bindFormulaTableDropdowns(row);
        }
    }

    function bindAddedSelect(row) {
        var select = row.querySelector('.remote-search');
        if (!select || !window.initRemoteTomSelect) return;
        initRemoteTomSelect(select);
        if (!select.tomselect) return;
        if (window.bindFormulaTableDropdowns) bindFormulaTableDropdowns(row);
        select.tomselect.on('item_add', function (value) {
            if (isTaken(value, row)) {
                if (window.appToast) window.appToast('warning', '该测试项目已在表中');
                // clear 不能在 item_add 回调里同步调，否则 TomSelect 还没把这次选择收完。
                setTimeout(function () {
                    if (select.tomselect) select.tomselect.clear(true);
                    clearConfig(row);
                }, 0);
                return;
            }
            fillCells(row, value, select.tomselect.options[value] || {});
        });
        select.tomselect.on('item_remove', function () {
            clearConfig(row);
        });
    }

    function removeRow(row) {
        if (!row) return;
        row.querySelectorAll('select').forEach(function (el) {
            if (el.tomselect) el.tomselect.destroy();
        });
        var tbody = row.parentNode;
        row.remove();
        if (!tbody || tbody.querySelector('tr')) return;
        var table = tbody.closest('table');
        var firstHead = table && table.querySelector('thead tr:first-child');
        var cols = firstHead ? firstHead.children.length : 1;
        var empty = document.createElement('tr');
        empty.className = 'matrix-empty';
        var td = document.createElement('td');
        td.colSpan = cols;
        td.className = 'text-center py-3 text-muted';
        td.textContent = '无测试项目';
        empty.appendChild(td);
        tbody.appendChild(empty);
    }

    // TomSelect 把控件插在原生 select 后面，回车时焦点在 .ts-control 的 input 上。
    function tomSelectFrom(el) {
        var wrapper = el.closest('.ts-wrapper');
        if (!wrapper) return null;
        var select = wrapper.previousElementSibling;
        if (select && select.tagName === 'SELECT' && select.tomselect) return select.tomselect;
        return null;
    }

    function focusFillCell(cell) {
        var select = cell.querySelector('select:not([disabled])');
        if (select && select.tomselect) {
            select.tomselect.focus();
            return true;
        }
        if (select && !select.classList.contains('tomselected')) {
            select.focus();
            return true;
        }
        var input = cell.querySelector('input:not([type="hidden"]):not([disabled])');
        if (!input || input.closest('.ts-wrapper')) return false;
        input.focus();
        if ((input.type === 'text' || input.type === 'number') && typeof input.select === 'function') {
            input.select();
        }
        return true;
    }

    // 捕获阶段先看下拉是否展开：冒泡时 TomSelect 已经关掉下拉，分不清「选中」和「往下跳」。
    function onMatrixEnter(event) {
        if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
        var target = event.target;
        if (!target || !target.closest || !target.closest('#results-matrix')) return;
        var tag = target.tagName;
        if (tag === 'TEXTAREA' || tag === 'BUTTON') return;
        if (tag !== 'INPUT' && tag !== 'SELECT') return;
        if (target.type === 'hidden' || target.type === 'button' || target.type === 'submit') return;

        var ts = tomSelectFrom(target);
        if (target.closest('.ts-dropdown') || (ts && ts.isOpen)) return;

        var cell = target.closest('td');
        if (!cell || cell.cellIndex < 0) return;
        event.preventDefault();

        var col = cell.cellIndex;
        var row = cell.parentElement.nextElementSibling;
        while (row) {
            var nextCell = row.cells && row.cells[col];
            if (nextCell && focusFillCell(nextCell)) return;
            row = row.nextElementSibling;
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        if (window.bindFormulaTableDropdowns) bindFormulaTableDropdowns(document);

        var matrix = document.getElementById('results-matrix');
        if (matrix) matrix.addEventListener('keydown', onMatrixEnter, true);

        document.addEventListener('click', function (event) {
            var btn = event.target.closest && event.target.closest('.remove-added-test');
            if (!btn) return;
            removeRow(btn.closest('tr'));
        });

        var addBtn = document.getElementById('add-test-item');
        var template = document.getElementById('added-test-row');
        var tbody = document.getElementById('results-matrix');
        if (!addBtn || !template || !tbody) return;
        addBtn.addEventListener('click', function () {
            var empty = tbody.querySelector('.matrix-empty');
            if (empty) empty.remove();
            var row = template.content.firstElementChild.cloneNode(true);
            tbody.appendChild(row);
            bindAddedSelect(row);
        });
    });
})();
