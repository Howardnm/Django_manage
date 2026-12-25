/**
 * TomSelect 远程搜索 — 通用初始化函数
 *
 * 消除项目中散落在各 JS 文件 / 模板内联脚本中的重复初始化代码。
 * 约定优于配置：优先从 HTML data-* 属性读取配置，可通过 opts 覆盖。
 *
 * HTML 约定（均为可选，缺省使用下方默认值）：
 *   <select class="remote-search"
 *           data-model="project"
 *           data-api-url="/trial-production/api/search/"
 *           data-value-field="id"
 *           data-response-key="results"
 *           data-plant-scope="subsidiary"
 *           placeholder="检索项目名称"></select>
 *
 * data-plant-scope="subsidiary" 时，下拉顶部可在「本基地 / 全部工厂」之间切换。
 * 请求分别带 plant_scope=subsidiary 或 plant_scope=all。没有该属性的选择器不带这个参数。
 *
 * @param {Element} el      - 带 .remote-search 类的 <select> 元素
 * @param {Object}  [opts]  - 可选覆盖项：
 *   {string}  apiUrl       - API 端点（默认读取 data-api-url 属性）
 *   {string}  valueField   - 值字段名（默认 'value'）
 *   {string}  responseKey  - JSON 响应中结果数组的 key（默认 null = 直接传整个数组）
 *   {boolean} multi          - 多选模式（默认 false，可从 class .tomselect-multi-remote 自动检测）
 *   {string}  placeholder    - 占位文本（默认读取元素 placeholder 属性）
 *   {string}  dropdownParent    - 下拉挂载点（如 'body'）。缺省不设，避免表格里被裁切的问题复发
 *   {Array}   rankedSuggestions - 空关键词时按给出的 score 从高到低展示，不再拉一份无关列表
 *   {boolean} showMatchScore    - 选项右侧显示匹配度百分比。选中项本身不显示
 */
function initRemoteTomSelect(el, opts) {
    if (!window.TomSelect) return;
    if (el.tomselect) return; // 防止重复初始化

    opts = opts || {};

    var modelType = el.getAttribute('data-model');
    if (!modelType) return;

    // ── 配置解析：约定优于配置 ──
    var apiUrl = opts.apiUrl || el.getAttribute('data-api-url') || '';
    var valueField = opts.valueField || el.getAttribute('data-value-field') || 'value';
    var responseKey = opts.responseKey !== undefined ? opts.responseKey : (el.getAttribute('data-response-key') || null);
    var isMulti = opts.multi || el.classList.contains('tomselect-multi-remote');
    var placeholder = opts.placeholder || el.getAttribute('placeholder') || '请输入关键词搜索...';
    var rankedSuggestions = opts.rankedSuggestions || null;
    var showMatchScore = !!opts.showMatchScore;
    var requestId = 0;
    // 仅原材料下拉：默认只查用户所属基地的工厂，可切到全部。其他 data-model 不带这个属性。
    var plantScope = el.getAttribute('data-plant-scope') === 'subsidiary';
    var scopeMode = 'subsidiary';

    function foldText(value) {
        return String(value || '').replace(/[！-～]/g, function (ch) {
            return String.fromCharCode(ch.charCodeAt(0) - 0xFEE0);
        }).replace(/\s+/g, '').toLowerCase();
    }

    function matchScore(query, text) {
        var left = foldText(query);
        var right = foldText(text);
        if (!left || !right) return 0;
        if (left === right) return 1;
        if (right.indexOf(left) !== -1) return 0.75 + 0.25 * (left.length / right.length);
        if (left.length < 2 || right.length < 2) return 0;
        function grams(value) {
            var counts = {};
            var index;
            for (index = 0; index < value.length - 1; index++) {
                var gram = value.slice(index, index + 2);
                counts[gram] = (counts[gram] || 0) + 1;
            }
            return counts;
        }
        var leftGrams = grams(left);
        var rightGrams = grams(right);
        var overlap = 0;
        var total = 0;
        Object.keys(leftGrams).forEach(function (gram) {
            total += leftGrams[gram];
            if (rightGrams[gram]) overlap += Math.min(leftGrams[gram], rightGrams[gram]);
        });
        Object.keys(rightGrams).forEach(function (gram) { total += rightGrams[gram]; });
        return total ? (2 * overlap) / total : 0;
    }

    function byScore(rows, query) {
        var ranked = (rows || []).map(function (row) {
            var copy = Object.assign({}, row);
            copy.score = matchScore(query, copy.text);
            return copy;
        });
        ranked.sort(function (a, b) { return (b.score || 0) - (a.score || 0); });
        return ranked;
    }

    function isWildcard(query) {
        return query.indexOf('*') !== -1 || query.indexOf('?') !== -1;
    }

    function paintPlantScopeBar(dropdown) {
        if (!dropdown) return;
        dropdown.querySelectorAll('.plant-scope-bar button').forEach(function (button) {
            var active = button.getAttribute('data-scope') === scopeMode;
            button.classList.toggle('btn-primary', active);
            button.classList.toggle('btn-outline-secondary', !active);
        });
    }

    function mountPlantScopeBar(self) {
        var dropdown = self.dropdown;
        if (!dropdown) return;
        if (dropdown.querySelector('.plant-scope-bar')) {
            paintPlantScopeBar(dropdown);
            return;
        }
        var bar = document.createElement('div');
        bar.className = 'plant-scope-bar d-flex gap-1 px-2 py-1 border-bottom';
        bar.appendChild(scopeButton('本基地', 'subsidiary'));
        bar.appendChild(scopeButton('全部工厂', 'all'));
        dropdown.insertBefore(bar, self.dropdown_content);
        paintPlantScopeBar(dropdown);

        function scopeButton(label, mode) {
            var button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn btn-sm';
            button.textContent = label;
            button.setAttribute('data-scope', mode);
            // mousedown 先拦住，避免点按钮时 TomSelect 把下拉关掉。
            button.addEventListener('mousedown', function (event) {
                event.preventDefault();
                event.stopPropagation();
            });
            button.addEventListener('click', function (event) {
                event.preventDefault();
                event.stopPropagation();
                if (scopeMode === mode) return;
                scopeMode = mode;
                paintPlantScopeBar(dropdown);
                // clearOptions 会把 lastQuery 清成 null。若之后用 lastQuery 去 load，
                // 实际请求的是空关键词，只带回前 35 条，再被输入框里的字筛掉，下拉就空了。
                var query = self.inputValue() || '';
                self.clearOptions();
                delete self.loadedSearches[query];
                self.load(query);
                // load 只把 loading 加一，转圈要等 refreshOptions 才会画进下拉。
                // 不在这里刷一次的话，请求回来之前面板里还是上一批物料。
                if (self.loading) {
                    self.refreshOptions(true);
                }
            });
            return button;
        }
    }

    // ── 构造 TomSelect 配置 ──
    var config = {
        valueField: valueField,
        labelField: 'text',
        searchField: ['text', '_match'],
        copyClassesToDropdown: false,
        create: false,
        preload: 'focus',
        placeholder: placeholder,
        // 空关键词也要请求。默认 shouldLoad 会把空串丢掉，聚焦和清空后就没有默认列表。
        shouldLoad: function (query) {
            if (!query) {
                delete this.loadedSearches[''];
            }
            return true;
        },
        onDropdownOpen: function () {
            if (this.dropdown_content) {
                this.dropdown_content.style.maxHeight = '22rem';
            }
            if (plantScope) mountPlantScopeBar(this);
        },
        load: function (query, callback) {
            var self = this;
            if (rankedSuggestions && !query) {
                self.clearOptions();
                rankedSuggestions.forEach(function (row) {
                    if (self.options[row.value]) self.options[row.value].score = row.score;
                });
                callback(rankedSuggestions.map(function (row) { return Object.assign({}, row); }));
                return;
            }
            var current = ++requestId;
            var scopeQuery = '';
            if (plantScope) {
                scopeQuery = scopeMode === 'all' ? '&plant_scope=all' : '&plant_scope=subsidiary';
            }
            var url = apiUrl + '?model=' + modelType + '&q=' + encodeURIComponent(query) + scopeQuery;
            fetch(url)
                .then(function (r) { return r.json(); })
                .then(function (json) {
                    if (current !== requestId) {
                        // 仍要回调，否则 TomSelect 的 loading 计数不减、转圈不消失。
                        // 传空数组，避免把上一批结果冲掉。
                        callback([]);
                        return;
                    }
                    var rows = responseKey ? json[responseKey] : json;
                    // 空关键词和通配符都先清掉未选项，避免上次结果混进这批。
                    // 通配符结果若 id 已在池子里，addOption 不会覆盖，_match 写不进去。
                    if (!query || isWildcard(query)) {
                        self.clearOptions();
                        if (isWildcard(query)) {
                            (rows || []).forEach(function (row) { row._match = query; });
                        }
                    }
                    if (rankedSuggestions && query && !isWildcard(query)) {
                        rows = byScore(rows, query);
                        Object.keys(self.options).forEach(function (key) {
                            self.options[key].score = matchScore(query, self.options[key].text);
                        });
                    }
                    callback(rows);
                })
                .catch(function () { callback(); });
        },
        score: function (query) {
            if (rankedSuggestions) {
                // 0 会被 TomSelect 藏掉，所以最低留一个极小正数。分高的排在上面。
                return function (item) {
                    var score = Number(item.score);
                    return score > 0 ? score : 0.0001;
                };
            }
            if (!query || isWildcard(query)) {
                return function () { return 1; };
            }
            return this.sifter.getScoreFunction(query, this.getSearchOptions());
        },
        render: {
            option: function (data, escape) {
                return '<div>' + escape(data.text) + '</div>';
            },
            item: function (data, escape) {
                return '<div>' + escape(data.text) + '</div>';
            },
            no_results: function () {
                return '<div class="no-results p-2 text-muted small">无匹配结果</div>';
            },
            loading: function () {
                return '<div class="spinner-border spinner-border-sm text-muted m-2"></div>';
            }
        }
    };

    // ── 多选模式 ──
    if (isMulti) {
        config.mode = 'multi';
        config.plugins = ['remove_button'];
    }

    // 模态框里才需要把下拉挂到 body，否则 Bootstrap 的 overflow 会裁切。
    // 主表不传这个参数，保持原样。
    if (opts.dropdownParent) {
        config.dropdownParent = opts.dropdownParent;
    }

    if (showMatchScore) {
        config.render.option = function (data, escape) {
            var percent = '';
            if (data.score != null && Number(data.score) > 0) {
                percent = '<span class="text-muted ms-2">' + Math.round(Number(data.score) * 100) + '%</span>';
            }
            return '<div class="d-flex justify-content-between gap-2"><span>' + escape(data.text) + '</span>' + percent + '</div>';
        };
    }

    new TomSelect(el, config);
}


/**
 * 批量初始化容器内所有 .remote-search 元素
 *
 * @param {Element} container - 父容器 DOM 元素
 * @param {Object}  [opts]    - 传递给 initRemoteTomSelect 的配置
 */
function initRemoteTomSelectAll(container, opts) {
    container.querySelectorAll('.remote-search').forEach(function (el) {
        initRemoteTomSelect(el, opts);
    });
}


/**
 * 销毁容器内所有 TomSelect 实例（用于 HTMX beforeSwap 等场景）
 *
 * @param {Element} container - 父容器 DOM 元素
 */
function destroyTomSelectAll(container) {
    container.querySelectorAll('.remote-search').forEach(function (el) {
        if (el.tomselect) {
            el.tomselect.destroy();
        }
    });
}


/* ================================================================
   TomSelect 本地搜索 — 通用初始化函数
   与远程搜索共享统一的 render / onDropdownOpen UI 配置

   Tabler 布局由 .page-wrapper 滚动，window.scrollY 恒为 0，
   因此全局不使用 dropdownParent: 'body'，统一走 CSS 定位。
   仅当显式传入 opts.dropdownParent 时才启用。
================================================================ */
/**
 * 初始化单个本地搜索 TomSelect
 *
 * @param {Element} el      - 带 .form-select-search 类的 <select> 元素
 * @param {Object}  [opts]  - 可选覆盖项：
 *   {string|false} dropdownParent - 强制设置（'body' 或 false 禁用）
 *   {string}  placeholder         - 占位文本
 *   {function} onChange           - 选项变更回调
 *   {Array}   plugins             - TomSelect 插件列表
 */
function initLocalTomSelect(el, opts) {
    if (!window.TomSelect) return;
    if (el.tomselect) return; // 防止重复初始化

    opts = opts || {};

    var placeholder = opts.placeholder || el.getAttribute('placeholder') || '输入搜索...';

    var config = {
        copyClassesToDropdown: false,
        controlInput: '<input>',
        create: false,
        placeholder: placeholder,
        // ── 与远程搜索统一的 UI 配置 ──
        onDropdownOpen: function () {
            if (this.dropdown_content) {
                this.dropdown_content.style.maxHeight = '22rem';
            }
        },
        render: {
            option: function (data, escape) {
                return '<div>' + escape(data.text) + '</div>';
            },
            item: function (data, escape) {
                return '<div>' + escape(data.text) + '</div>';
            },
            no_results: function (data, escape) {
                return '<div class="no-results p-2 text-muted small">无匹配结果</div>';
            }
        }
    };

    // ── dropdownParent 决策 ──
    // Tabler 布局由 .page-wrapper 滚动，window.scrollY 恒为 0，
    // 因此全局禁用 dropdownParent: 'body'，统一使用 CSS 定位
    // 仅当显式传入 opts.dropdownParent 时才设置
    if (opts.dropdownParent) {
        config.dropdownParent = opts.dropdownParent;
    }

    // 合并自定义选项
    if (opts.onChange) config.onChange = opts.onChange;
    if (opts.plugins) config.plugins = opts.plugins;

    new TomSelect(el, config);
}


/**
 * 批量初始化容器内所有 .form-select-search 元素
 *
 * @param {Element} container - 父容器 DOM 元素
 * @param {Object}  [opts]    - 传递给 initLocalTomSelect 的配置
 */
function initLocalTomSelectAll(container, opts) {
    container.querySelectorAll('.form-select-search').forEach(function (el) {
        initLocalTomSelect(el, opts);
    });
}


/**
 * 销毁容器内所有本地搜索 TomSelect 实例（用于 HTMX beforeSwap 等场景）
 *
 * @param {Element} container - 父容器 DOM 元素
 */
function destroyLocalTomSelectAll(container) {
    container.querySelectorAll('.form-select-search').forEach(function (el) {
        if (el.tomselect) {
            el.tomselect.destroy();
        }
    });
}
