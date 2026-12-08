/* 配方 BOM 粘贴板：识别 Excel 列，确认后写入当前页的空行。不提交配方表单。
   组合物料模式（data-group-mode）再认替代组、策略、优先级、使用可能性。 */
document.addEventListener('DOMContentLoaded', function () {
    var modalEl = document.getElementById('modal-bom-paste');
    if (!modalEl) return;

    // 缺省是配方 BOM。色粉页用 data-* 改写入目标和小数位，不改这里的默认值。
    var rowSelector = modalEl.getAttribute('data-row-selector') || '#bom-formset tr.bom-form';
    var addSelector = modalEl.getAttribute('data-add-selector') || '#add-bom';
    var pctSelector = modalEl.getAttribute('data-pct-selector') || '.percentage-col[data-col="0"] input';
    var maxDecimals = parseInt(modalEl.getAttribute('data-max-decimals') || '6', 10);
    if (!maxDecimals || maxDecimals < 0) maxDecimals = 6;
    var groupMode = modalEl.getAttribute('data-group-mode') === '1';
    var materialApi = modalEl.getAttribute('data-material-api')
        || window.FORMULA_MATERIAL_API_URL
        || window.MATERIAL_API_URL;

    var textarea = document.getElementById('bom-paste-text');
    var recognizeBtn = document.getElementById('bom-paste-recognize');
    var importBtn = document.getElementById('bom-paste-import');
    var alertEl = document.getElementById('bom-paste-alert');
    var tbody = document.querySelector('#bom-paste-table tbody');

    function csrfToken() {
        var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        return input ? input.value : '';
    }

    function showAlert(message) {
        alertEl.textContent = message;
        alertEl.classList.remove('d-none');
    }

    function hideAlert() {
        alertEl.textContent = '';
        alertEl.classList.add('d-none');
    }

    function tablerUi() {
        // Tabler 1.4 把 Bootstrap 挂在 window.tabler 上，没有 window.bootstrap。
        return window.tabler || window.bootstrap || {};
    }

    function showSuccess(message) {
        var container = document.getElementById('bom-paste-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'bom-paste-toast-container';
            container.className = 'toast-container';
            // .toast-container 在样式表里是 position:absolute、z-index:1090，
            // 会被模态框挡住，长页面上还在视口外面。这里用行内样式压过它。
            container.style.cssText = 'position:fixed;top:1rem;left:50%;transform:translateX(-50%);z-index:2000;';
            document.body.appendChild(container);
        }
        var toast = document.createElement('div');
        toast.className = 'toast align-items-center text-bg-success border-0';
        toast.setAttribute('role', 'status');
        var body = document.createElement('div');
        body.className = 'd-flex';
        var text = document.createElement('div');
        text.className = 'toast-body';
        text.textContent = message;
        var close = document.createElement('button');
        close.type = 'button';
        close.className = 'btn-close btn-close-white me-2 m-auto';
        close.setAttribute('data-bs-dismiss', 'toast');
        close.setAttribute('aria-label', '关闭');
        body.appendChild(text);
        body.appendChild(close);
        toast.appendChild(body);
        container.appendChild(toast);
        var Toast = tablerUi().Toast;
        if (!Toast) {
            toast.classList.add('show');
            setTimeout(function () { toast.remove(); }, 2500);
            return;
        }
        toast.addEventListener('hidden.bs.toast', function () { toast.remove(); });
        Toast.getOrCreateInstance(toast, {delay: 2500}).show();
    }

    function normalizePct(raw) {
        var text = String(raw == null ? '' : raw);
        text = text.replace(/[！-～]/g, function (ch) {
            return String.fromCharCode(ch.charCodeAt(0) - 0xFEE0);
        });
        text = text.replace(/[\s%]/g, '');
        if (text.indexOf(',') !== -1 && text.indexOf('.') === -1) {
            text = text.replace(/,/g, '.');
        } else {
            text = text.replace(/,/g, '');
        }
        return text;
    }

    function isValidPct(raw) {
        var text = normalizePct(raw);
        if (!/^\d+(\.\d+)?$/.test(text)) return false;
        var parts = text.split('.');
        if (parts[0].length > 12) return false;
        if (parts[1] && parts[1].length > maxDecimals) return false;
        return true;
    }

    function isBlank(raw) {
        return String(raw == null ? '' : raw).trim() === '';
    }

    function isValidGroup(raw) {
        if (isBlank(raw)) return true;
        return /^[0-9A-Z]{1,2}$/.test(String(raw).trim().toUpperCase());
    }

    function isValidPriority(raw) {
        if (isBlank(raw)) return true;
        var text = normalizePct(raw);
        if (!/^\d+$/.test(text)) return false;
        var number = Number(text);
        return number >= 1 && number <= 99;
    }

    function isValidUsage(raw) {
        if (isBlank(raw)) return true;
        var text = normalizePct(raw);
        if (!isValidPct(text)) return false;
        if (Number(text) > 100) return false;
        var decimals = text.split('.')[1] || '';
        return decimals.length <= 2;
    }

    function groupCellsOk(row) {
        if (!groupMode) return true;
        var group = row.querySelector('.bom-paste-group');
        var strategy = row.querySelector('.bom-paste-strategy');
        var priority = row.querySelector('.bom-paste-priority');
        var usage = row.querySelector('.bom-paste-usage');
        return isValidGroup(group.value)
            && (strategy.value === '' || strategy.value === '1' || strategy.value === '2')
            && !strategy.classList.contains('is-invalid')
            && isValidPriority(priority.value)
            && isValidUsage(usage.value);
    }

    function badge(text, className) {
        var span = document.createElement('span');
        span.className = 'badge ' + className;
        span.textContent = text;
        return span;
    }

    function originalBadge(original) {
        if (!original || !original.value) return badge('未匹配', 'bg-red-lt');
        if (original.method === 'sap_exact' && original.nameMismatch) return badge('名称不一致', 'bg-yellow-lt');
        if (original.method === 'sap_exact') return badge('SAP精确', 'bg-green-lt');
        if (original.method === 'name_fuzzy') {
            return badge('名称 ' + Math.round((original.score || 0) * 100) + '%', 'bg-azure-lt');
        }
        return badge('未匹配', 'bg-red-lt');
    }

    function paintStatus(row) {
        var cell = row.querySelector('.bom-paste-status');
        cell.textContent = '';
        var current = row._match && String(row._match.value);
        if (!current) {
            cell.appendChild(badge('未匹配', 'bg-red-lt'));
            return;
        }
        if (row._original && String(row._original.value || '') === current) {
            cell.appendChild(originalBadge(row._original));
            return;
        }
        cell.appendChild(badge('已手选', 'bg-green-lt'));
    }

    function refreshImport() {
        var rows = tbody.querySelectorAll('tr');
        if (!rows.length) {
            importBtn.disabled = true;
            return;
        }
        var ready = Array.prototype.every.call(rows, function (row) {
            var pct = row.querySelector('.bom-paste-pct');
            return row._match && row._match.value && isValidPct(pct.value) && groupCellsOk(row);
        });
        importBtn.disabled = !ready;
    }

    function clearPreview() {
        tbody.querySelectorAll('select').forEach(function (el) {
            if (el.tomselect) el.tomselect.destroy();
        });
        tbody.textContent = '';
        refreshImport();
    }

    function bindPreviewSelect(row, select, match, suggestions) {
        var ranked = (suggestions || []).map(function (item) {
            return {
                value: String(item.value),
                text: item.text || '',
                stock_qty: Object.prototype.hasOwnProperty.call(item, 'stock_qty') ? item.stock_qty : null,
                score: item.score == null ? 0 : Number(item.score)
            };
        });
        if (match && match.value != null && !ranked.some(function (item) { return item.value === String(match.value); })) {
            ranked.unshift({
                value: String(match.value),
                text: match.text || '',
                stock_qty: Object.prototype.hasOwnProperty.call(match, 'stock_qty') ? match.stock_qty : null,
                score: 1
            });
        }
        initRemoteTomSelect(select, {
            apiUrl: materialApi,
            dropdownParent: 'body',
            rankedSuggestions: ranked,
            showMatchScore: true
        });
        if (!select.tomselect) return;
        // 下拉挂在 body 上，TomSelect 只用 window 的滚动来定位。
        // 本页实际滚动的是 .page-wrapper 和模态框内容，所以主页面或模态框一滚，面板就停在旧位置。
        var modalBody = modalEl.querySelector('.modal-body');
        var pageScroller = document.querySelector('.page-wrapper');
        function placeDropdown() {
            var instance = select.tomselect;
            if (!instance || !instance.isOpen) return;
            var dropdown = instance.dropdown;
            var control = instance.control;
            if (!dropdown || !control) return;
            var box = control.getBoundingClientRect();
            var margin = 12;
            var top = box.bottom + 2;
            if (top + dropdown.offsetHeight > window.innerHeight - margin && box.top > dropdown.offsetHeight + margin) {
                top = box.top - dropdown.offsetHeight - 2;
            }
            dropdown.classList.add('bom-paste-dropdown');
            dropdown.style.position = 'fixed';
            dropdown.style.zIndex = '2000';
            dropdown.style.top = Math.max(margin, top) + 'px';
            dropdown.style.left = Math.max(margin, box.left) + 'px';
            var maxWidth = Math.max(window.innerWidth - box.left - margin, 160);
            dropdown.style.minWidth = Math.min(box.width, maxWidth) + 'px';
            dropdown.style.maxWidth = maxWidth + 'px';
            dropdown.style.width = 'max-content';
        }
        select.tomselect.on('dropdown_open', placeDropdown);
        if (modalBody) modalBody.addEventListener('scroll', placeDropdown);
        if (pageScroller) pageScroller.addEventListener('scroll', placeDropdown);
        window.addEventListener('resize', placeDropdown);
        select.tomselect.on('item_add', function (value) {
            var data = select.tomselect.options[value] || {};
            row._match = {
                value: value,
                text: data.text || '',
                stock_qty: Object.prototype.hasOwnProperty.call(data, 'stock_qty') ? data.stock_qty : null
            };
            paintStatus(row);
            refreshImport();
        });
        select.tomselect.on('item_remove', function () {
            if (select.tomselect.items.length) return;
            row._match = null;
            paintStatus(row);
            refreshImport();
        });
        if (match && match.value != null) {
            var preset = null;
            ranked.forEach(function (item) {
                if (item.value === String(match.value)) preset = item;
            });
            select.tomselect.addOption({
                value: String(match.value),
                text: match.text || '',
                stock_qty: Object.prototype.hasOwnProperty.call(match, 'stock_qty') ? match.stock_qty : null,
                score: preset ? preset.score : 1
            });
            select.tomselect.addItem(String(match.value));
        } else {
            row._match = null;
            paintStatus(row);
        }
    }

    function renderRows(rows) {
        clearPreview();
        rows.forEach(function (item) {
            var row = document.createElement('tr');
            row._original = {
                method: item.method,
                value: item.match ? item.match.value : '',
                nameMismatch: !!item.name_mismatch,
                score: item.score
            };

            row.appendChild(cell(item.sap));
            row.appendChild(cell(item.name));

            var materialCell = document.createElement('td');
            var select = document.createElement('select');
            select.className = 'form-select remote-search';
            select.setAttribute('data-model', 'raw_material');
            materialCell.appendChild(select);
            row.appendChild(materialCell);

            var pctCell = document.createElement('td');
            var pct = document.createElement('input');
            pct.type = 'text';
            pct.className = 'form-control form-control-sm bom-paste-pct';
            pct.value = item.percentage_valid ? item.percentage : (item.percentage_raw || '');
            if (!isValidPct(pct.value)) pct.classList.add('is-invalid');
            pct.addEventListener('input', function () {
                pct.classList.toggle('is-invalid', !isValidPct(pct.value));
                refreshImport();
            });
            pctCell.appendChild(pct);
            row.appendChild(pctCell);

            if (groupMode) appendGroupCells(row, item);

            var statusCell = document.createElement('td');
            statusCell.className = 'bom-paste-status';
            row.appendChild(statusCell);

            var actionCell = document.createElement('td');
            var removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-ghost-danger btn-icon';
            removeBtn.title = '删除此行';
            removeBtn.innerHTML = '<i class="ti ti-trash"></i>';
            removeBtn.addEventListener('click', function () {
                if (select.tomselect) select.tomselect.destroy();
                row.remove();
                refreshImport();
            });
            actionCell.appendChild(removeBtn);
            row.appendChild(actionCell);

            tbody.appendChild(row);
            bindPreviewSelect(row, select, item.match, item.suggestions);
        });
        refreshImport();
    }

    function watchGroupInput(input, valid) {
        input.classList.add('form-control', 'form-control-sm');
        input.classList.toggle('is-invalid', !valid(input.value));
        input.addEventListener('input', function () {
            input.classList.toggle('is-invalid', !valid(input.value));
            refreshImport();
        });
    }

    function appendGroupCells(row, item) {
        var group = document.createElement('input');
        group.type = 'text';
        group.className = 'bom-paste-group';
        group.maxLength = 2;
        group.value = item.alt_group_valid ? (item.alt_group || '') : (item.alt_group_raw || '');
        watchGroupInput(group, isValidGroup);

        var strategy = document.createElement('select');
        strategy.className = 'form-select form-select-sm bom-paste-strategy';
        [
            ['', ''],
            ['1', '按用途可能性'],
            ['2', '100%检查']
        ].forEach(function (pair) {
            var option = document.createElement('option');
            option.value = pair[0];
            option.textContent = pair[1];
            strategy.appendChild(option);
        });
        strategy.value = item.alt_strategy_valid ? (item.alt_strategy || '') : '';
        strategy.classList.toggle('is-invalid', !item.alt_strategy_valid);
        strategy.addEventListener('change', function () {
            strategy.classList.remove('is-invalid');
            refreshImport();
        });

        var priority = document.createElement('input');
        priority.type = 'text';
        priority.className = 'bom-paste-priority';
        priority.value = item.alt_priority_valid ? (item.alt_priority || '') : (item.alt_priority_raw || '');
        watchGroupInput(priority, isValidPriority);

        var usage = document.createElement('input');
        usage.type = 'text';
        usage.className = 'bom-paste-usage';
        usage.value = item.usage_percent_valid
            ? (item.usage_percent || '')
            : (item.usage_percent_raw || '');
        watchGroupInput(usage, isValidUsage);

        [group, strategy, priority, usage].forEach(function (control) {
            var td = document.createElement('td');
            td.appendChild(control);
            row.appendChild(td);
        });
    }

    function cell(text) {
        var td = document.createElement('td');
        td.textContent = text || '';
        return td;
    }

    function emptyBomRows() {
        return Array.prototype.filter.call(
            document.querySelectorAll(rowSelector),
            function (row) {
                if (row.style.display === 'none') return false;
                var deleted = row.querySelector('input[name$="-DELETE"]');
                if (deleted && deleted.checked) return false;
                var select = row.querySelector('select.remote-search[data-model="raw_material"]');
                if (!select || !select.tomselect) return false;
                return !select.tomselect.getValue();
            }
        );
    }

    function writeBomRow(row, item) {
        var select = row.querySelector('select.remote-search[data-model="raw_material"]');
        if (!select || !select.tomselect) return;
        select.tomselect.addOption({
            value: String(item.match.value),
            text: item.match.text || '',
            stock_qty: Object.prototype.hasOwnProperty.call(item.match, 'stock_qty') ? item.match.stock_qty : null
        });
        select.tomselect.addItem(String(item.match.value));
        var pct = row.querySelector(pctSelector);
        if (pct) {
            // 模型允许 6 位小数，输入框原来的 step=0.01 会让多出来的小数过不了提交校验。
            pct.step = 'any';
            pct.value = normalizePct(item.percentage);
            pct.dispatchEvent(new Event('input', {bubbles: true}));
        }
        if (!groupMode) return;
        setNamed(row, 'alt_group', item.alt_group);
        setNamed(row, 'alt_strategy', item.alt_strategy);
        setNamed(row, 'alt_priority', item.alt_priority);
        setNamed(row, 'usage_percent', item.usage_percent);
    }

    function setNamed(row, suffix, value) {
        var input = row.querySelector('[name$="-' + suffix + '"]');
        if (!input) return;
        var text = value == null ? '' : String(value);
        // 策略是本地搜索下拉。只改原生 select，TomSelect 的显示和提交值都不变。
        if (input.tomselect) {
            input.tomselect.setValue(text);
            return;
        }
        input.value = text;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.dispatchEvent(new Event('change', {bubbles: true}));
    }

    function previewItems() {
        return Array.prototype.map.call(tbody.querySelectorAll('tr'), function (row) {
            var pct = row.querySelector('.bom-paste-pct');
            var item = {match: row._match, percentage: pct.value};
            if (!groupMode) return item;
            var group = row.querySelector('.bom-paste-group');
            var strategy = row.querySelector('.bom-paste-strategy');
            var priority = row.querySelector('.bom-paste-priority');
            var usage = row.querySelector('.bom-paste-usage');
            item.alt_group = group.value.trim().toUpperCase();
            item.alt_strategy = strategy.value;
            item.alt_priority = isBlank(priority.value) ? '' : normalizePct(priority.value);
            item.usage_percent = isBlank(usage.value) ? '' : normalizePct(usage.value);
            return item;
        });
    }

    recognizeBtn.addEventListener('click', function () {
        recognizeBtn.disabled = true;
        hideAlert();
        fetch(modalEl.getAttribute('data-url'), {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken(),
                'X-Requested-With': 'XMLHttpRequest',
                'Accept': 'application/json'
            },
            body: JSON.stringify(groupMode ? {text: textarea.value, group_mode: true} : {text: textarea.value})
        }).then(function (response) {
            return response.json().then(function (data) {
                return {ok: response.ok, data: data || {}};
            }, function () {
                return {ok: false, data: {}};
            });
        }).then(function (result) {
            if (!result.ok || result.data.error) {
                showAlert(result.data.error || result.data.message || '识别失败');
                clearPreview();
                return;
            }
            renderRows(result.data.rows || []);
            if (!(result.data.rows || []).length) showAlert('没有可识别的行');
        }).catch(function () {
            showAlert('识别失败');
        }).then(function () {
            recognizeBtn.disabled = false;
        });
    });

    function closePasteModal() {
        var Modal = tablerUi().Modal;
        if (Modal) {
            Modal.getOrCreateInstance(modalEl).hide();
            return;
        }
        modalEl.classList.remove('show');
        modalEl.style.display = 'none';
        modalEl.setAttribute('aria-hidden', 'true');
        document.body.classList.remove('modal-open');
        document.body.style.removeProperty('padding-right');
        document.querySelectorAll('.modal-backdrop').forEach(function (el) { el.remove(); });
    }

    function finishImport(imported) {
        showSuccess('已导入 ' + imported + ' 行到 BOM 明细');
        closePasteModal();
        textarea.value = '';
        try { clearPreview(); } catch (error) {}
    }

    importBtn.addEventListener('click', function () {
        var items = previewItems().filter(function (item) {
            if (!(item.match && item.match.value && isValidPct(item.percentage))) return false;
            if (!groupMode) return true;
            return isValidGroup(item.alt_group)
                && (item.alt_strategy === '' || item.alt_strategy === '1' || item.alt_strategy === '2')
                && isValidPriority(item.alt_priority)
                && isValidUsage(item.usage_percent);
        });
        if (!items.length) return;
        var imported = items.length;
        var written = 0;
        var empties = emptyBomRows();
        var index = 0;
        while (index < items.length && index < empties.length) {
            writeBomRow(empties[index], items[index]);
            written += 1;
            index += 1;
        }
        var addBtn = document.querySelector(addSelector);
        while (index < items.length) {
            if (!addBtn) break;
            var before = document.querySelectorAll(rowSelector).length;
            addBtn.click();
            var rows = document.querySelectorAll(rowSelector);
            if (rows.length <= before) break;
            writeBomRow(rows[rows.length - 1], items[index]);
            written += 1;
            index += 1;
        }
        if (!written) {
            showAlert('导入失败');
            return;
        }
        finishImport(imported);
    });
});
