/**
 * 注塑组合包编辑表：新增行、删除行、按所选模具刷新穴数。
 * 只服务 mold_package/form.html，不碰工单上的模具矩阵。
 */
document.addEventListener('DOMContentLoaded', function () {
    var totalForms = document.getElementById('id_items-TOTAL_FORMS');
    var tbody = document.getElementById('mold-package-body');
    var template = document.getElementById('package-row-template');
    var addBtn = document.getElementById('add-package-row');
    if (!totalForms || !tbody || !template || !addBtn) return;

    function cavityOf(row) {
        var select = row.querySelector('.mold-select');
        var cell = row.querySelector('.cavity-cell');
        if (!select || !cell) return;
        var option = select.options[select.selectedIndex];
        cell.textContent = option && option.dataset.cavity ? option.dataset.cavity + ' 穴' : '—';
    }

    tbody.querySelectorAll('.mold-package-row').forEach(cavityOf);

    tbody.addEventListener('change', function (event) {
        if (!event.target.classList.contains('mold-select')) return;
        var row = event.target.closest('.mold-package-row');
        if (row) cavityOf(row);
    });

    addBtn.addEventListener('click', function () {
        var index = parseInt(totalForms.value, 10);
        var html = template.innerHTML.replace(/__prefix__/g, index);
        tbody.insertAdjacentHTML('beforeend', html);
        totalForms.value = index + 1;
        var row = tbody.querySelectorAll('.mold-package-row')[index];
        if (row && window.TomSelect && typeof initLocalTomSelectAll === 'function') {
            initLocalTomSelectAll(row);
        }
    });

    tbody.addEventListener('click', function (event) {
        var button = event.target.closest('.delete-package-row');
        if (!button) return;
        var row = button.closest('.mold-package-row');
        if (!row) return;
        var select = row.querySelector('.mold-select');
        if (select && select.tomselect) select.tomselect.destroy();
        var checkbox = row.querySelector('input[type=checkbox][name$="-DELETE"]');
        if (checkbox) checkbox.checked = true;
        row.style.display = 'none';
    });
});
