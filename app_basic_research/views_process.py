from collections import OrderedDict
from itertools import groupby

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView

from app_basic_research.mixins import BasicResearchAccessMixin
from app_basic_research.models import ResearchProject, ResearchProjectNode
from app_formula.models import LabFormula
from app_formula.services.alt_groups import ordered_bom_lines
from app_project.views.ProjectFormulaProcess import (
    ProjectFormulaProcessView, _latest_testing_tasks, _RETURNABLE_TASK_STATUS,
)

_FORMULA_PREFETCH = (
    'bom_lines__raw_material',
    'test_results__test_config__category',
    'color_powder_bom__entries__raw_material',
)


class ResearchFormulaProcessView(BasicResearchAccessMixin, DetailView):
    """基础研究配方过程页。只看本项目配方，按阶段和轮次分 tab。"""

    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject
    template_name = 'apps/app_basic_research/formula_process.html'
    context_object_name = 'project'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from django.core.exceptions import ObjectDoesNotExist
        from app_raw_material.models import PriceAvgConfig, RawMaterial
        from app_trial_production.models.production_order import ProductionOrderFormulaDetail

        project = self.object
        formulas = list(
            LabFormula.objects.filter(research_project=project)
            .select_related(
                'research_node__stage', 'material_type', 'creator', 'process',
            )
            .prefetch_related(*_FORMULA_PREFETCH)
            .order_by('research_node__order', 'version')
        )

        grouped = OrderedDict()
        for formula in formulas:
            node = formula.research_node
            if node is None or not node.stage.allows_formula:
                continue
            grouped.setdefault(node.stage_id, OrderedDict()).setdefault(node.round, {
                'stage': node.stage_id,
                'stage_display': node.stage.name,
                'round': node.round,
                'node': node,
                'formulas': [],
            })['formulas'].append(formula)
        stage_round_items = [
            item for rounds in grouped.values() for item in rounds.values()
        ]

        active_stage = self.request.GET.get('stage')
        try:
            active_stage = int(active_stage) if active_stage else None
        except (ValueError, TypeError):
            active_stage = None
        active_round = self.request.GET.get('round')
        try:
            active_round = int(active_round) if active_round else None
        except (ValueError, TypeError):
            active_round = None
        active_item = next(
            (item for item in stage_round_items
             if item['stage'] == active_stage
             and (active_round is None or item['round'] == active_round)),
            stage_round_items[0] if stage_round_items else None,
        )
        active_formulas = active_item['formulas'] if active_item else []
        if active_item:
            active_stage = active_item['stage']
            active_round = active_item['round']

        formula_groups = [
            {'code': code, 'formulas': list(items), 'is_collapsed': True}
            for code, items in groupby(
                sorted(active_formulas, key=lambda f: (f.code or '', f.version)),
                key=lambda f: f.code,
            )
        ]
        compare_mode = self.request.GET.get('compare') == '1'
        global_compare = compare_mode and not self.request.GET.get('stage')
        selected_formula = None
        if not compare_mode:
            wanted = self.request.GET.get('formula_id')
            selected_formula = next(
                (f for f in active_formulas if str(f.pk) == wanted), None,
            ) or (active_formulas[0] if active_formulas else None)
            if selected_formula:
                for group in formula_groups:
                    if any(f.pk == selected_formula.pk for f in group['formulas']):
                        group['is_collapsed'] = False

        related_orders = []
        if not compare_mode and active_formulas:
            details = ProductionOrderFormulaDetail.objects.filter(
                formula_id__in=[f.pk for f in active_formulas],
                production_order__research_project=project,
            ).select_related('production_order__creator').order_by(
                '-production_order__created_at',
            )
            seen = set()
            for detail in details:
                order = detail.production_order
                if order.pk in seen:
                    continue
                seen.add(order.pk)
                related_orders.append({
                    'code': order.code,
                    'status': order.get_status_display(),
                    'status_css': order.STATUS_CSS_MAP.get(order.status, 'bg-secondary-lt'),
                    'status_dot': order.STATUS_DOT_MAP.get(order.status, 'bg-secondary'),
                    'creator': order.creator.username,
                    'trial_code': order.trial_code,
                    'created_at': order.created_at,
                    'scheduled_date': order.extrusion_scheduled_date,
                    'scheduled_end': order.extrusion_scheduled_end,
                    'pk': order.pk,
                })

        test_result_tabs, has_test_results = [], False
        if selected_formula:
            test_result_tabs, has_test_results = (
                ProjectFormulaProcessView._build_test_result_tabs(selected_formula)
            )
            for tab in test_result_tabs:
                if tab.get('can_return'):
                    tab['return_url'] = reverse('basic_research_formula_test_return', kwargs={
                        'pk': project.pk, 'formula_pk': selected_formula.pk,
                        'order_pk': tab['order'].pk,
                    })

        compare_formulas = formulas if global_compare else active_formulas
        compare_data = None
        price_trend_series = []
        if compare_mode and compare_formulas:
            from common_utils.comparison_matrix import build_compare_matrices
            from common_utils.serializers.compare import serialize_compare
            columns = [{'type': 'formula', 'obj': f} for f in sorted(
                compare_formulas, key=lambda f: f.created_at,
            )]
            bom_matrix, cpbom_matrix, test_matrix = build_compare_matrices(columns)
            compare_data = serialize_compare(
                columns, (bom_matrix, cpbom_matrix, test_matrix),
                PriceAvgConfig.get().months, None,
            )
        elif active_formulas:
            from app_formula.services import FormulaCostCalculator
            from app_raw_material.models import Plant
            calculator = FormulaCostCalculator.for_formulas(active_formulas)
            if selected_formula:
                price_trend_series = calculator.price_trend_chart(
                    selected_formula, list(Plant.objects.filter(is_active=True)),
                )['series']

        bom_lines, stock_totals = [], {}
        bom_clipboard_main = bom_clipboard_powder = ''
        if selected_formula and not compare_mode:
            from common_utils.formatting import bom_lines_clipboard, exact_decimal, smart_decimal
            bom_lines = ordered_bom_lines(selected_formula)
            material_ids = [line.raw_material_id for line in bom_lines]
            bom_clipboard_main = bom_lines_clipboard(
                bom_lines, smart_decimal, group_mode=selected_formula.is_group_mode,
            )
            try:
                powder = selected_formula.color_powder_bom
            except ObjectDoesNotExist:
                powder = None
            if powder is not None:
                entries = list(powder.entries.all())
                material_ids.extend(entry.raw_material_id for entry in entries)
                bom_clipboard_powder = bom_lines_clipboard(entries, exact_decimal)
            stock_totals = RawMaterial.unrestricted_stock_totals(material_ids)

        context.update({
            'stage_round_items': stage_round_items,
            'active_stage': active_stage,
            'active_round': active_round,
            'active_node': active_item['node'] if active_item else None,
            'active_formulas': active_formulas,
            'formula_groups': formula_groups,
            'total_formula_count': len(formulas),
            'selected_formula': selected_formula,
            'test_result_tabs': test_result_tabs,
            'has_test_results': has_test_results,
            'compare_mode': compare_mode,
            'global_compare': global_compare,
            'compare_data': compare_data,
            'related_orders': related_orders,
            'avg_months': PriceAvgConfig.get().months,
            'stock_totals': stock_totals,
            'bom_lines': bom_lines,
            'bom_clipboard_main': bom_clipboard_main,
            'bom_clipboard_powder': bom_clipboard_powder,
            'price_trend_series': price_trend_series,
            'mean_writeback_url': reverse(
                'basic_research_formula_mean_writeback',
                kwargs={'pk': project.pk, 'formula_code': selected_formula.code},
            ) if selected_formula and selected_formula.code else '',
        })
        return context


class ResearchFormulaPrepareView(BasicResearchAccessMixin, View):
    """从基础研究节点中转：校验编辑权，写入 session，跳到配方新增页。"""

    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchProject

    def post(self, request, pk):
        project = get_object_or_404(ResearchProject, pk=pk)
        self.check_object_permission(project)
        self.check_edit_permission(project)
        node = get_object_or_404(
            ResearchProjectNode, pk=request.POST.get('node_id'), project=project,
        )
        if not node.can_add_formula:
            raise PermissionDenied('当前节点不能新增配方')
        request.session['formula_prepare'] = {
            'research_project_id': str(project.pk),
            'research_node_id': str(node.pk),
            'name': request.POST.get('name', ''),
        }
        return redirect(reverse('formula_add'))


class ResearchFormulaMeanWritebackView(BasicResearchAccessMixin, View):
    """同一实验单各版本的工单结果对照，并回写手动录入。

    保存逻辑复用商业项目的 FormulaMeanWritebackView，只换取数范围和回跳地址。
    """

    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject

    def _formulas(self, pk, formula_code):
        from app_project.views.ProjectFormulaProcess import FormulaMeanWritebackView
        project = get_object_or_404(ResearchProject, pk=pk)
        self.check_object_permission(project)
        self.check_edit_permission(project)
        if not formula_code:
            raise Http404
        formulas = list(
            LabFormula.objects.filter(research_project=project, code=formula_code)
            .select_related('material_type')
            .order_by('version', 'pk')
        )
        if not formulas:
            raise Http404
        return project, formulas, FormulaMeanWritebackView

    def get(self, request, pk, formula_code):
        from django.shortcuts import render
        from app_material.models import TestConfig
        project, formulas, view = self._formulas(pk, formula_code)
        # _build_matrices 是实例方法。这里拿到的是类，直接调会把 formulas 当成 self。
        columns, rows = view()._build_matrices(formulas)
        configs = TestConfig.objects.select_related('category').order_by('category__order', 'order')
        return render(request, 'apps/app_project/detail/_test_result_mean_writeback.html', {
            'project': project,
            'formula': formulas[0],
            'formulas': formulas,
            'version_columns': columns,
            'order_colspan': sum(col['span'] for col in columns) + 1,
            'rows': rows,
            'all_test_configs': configs,
            'writeback_config_meta': {
                str(item.pk): {
                    'type': item.data_type,
                    'options': item.get_options_list() if item.data_type == 'SELECT' else [],
                }
                for item in configs
            },
            'process_url': reverse('basic_research_formula_process', kwargs={'pk': project.pk}),
        })

    def post(self, request, pk, formula_code):
        project, formulas, view = self._formulas(pk, formula_code)
        return view.write_back(
            request, formulas,
            reverse('basic_research_formula_process', kwargs={'pk': project.pk})
            + f'?formula_id={formulas[0].pk}',
        )


class ResearchFormulaTestReturnView(BasicResearchAccessMixin, View):
    """把当前工单 tab 的测试任务退回测试中。"""

    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject

    def post(self, request, pk, formula_pk, order_pk):
        from django.contrib import messages
        from common_utils.state_machine import InvalidStateTransition
        from app_formula.models import FormulaTestResult

        project = get_object_or_404(ResearchProject, pk=pk)
        self.check_object_permission(project)
        self.check_edit_permission(project)
        formula = get_object_or_404(
            LabFormula, pk=formula_pk, research_project=project,
        )

        def finish(level, text, ok):
            getattr(messages, level)(request, text)
            return JsonResponse(
                {'status': 'success' if ok else 'error', 'message': text},
                status=200 if ok else 400,
            )

        if not FormulaTestResult.objects.filter(
            formula=formula, production_order_id=order_pk,
        ).exists():
            return finish('error', '该工单在当前配方上没有已回写的测试结果，不能退回', False)

        from app_material_testing.models import TestingTask
        from app_material_testing.services import TestingTaskService
        task = TestingTask.objects.filter(
            production_order_id=order_pk,
        ).select_related('production_order').order_by('-created_at', '-pk').first()
        if task is None or task.status not in _RETURNABLE_TASK_STATUS:
            return finish('error', '该工单没有可退回的测试任务', False)
        try:
            TestingTaskService.return_to_in_progress(task, request.user)
        except ValueError as exc:
            return finish('warning', str(exc), False)
        except InvalidStateTransition:
            return finish('error', '测试任务状态已变化，请刷新后重试', False)
        return finish(
            'success',
            f'工单 {task.production_order.code} 的测试任务已退回测试中',
            True,
        )
