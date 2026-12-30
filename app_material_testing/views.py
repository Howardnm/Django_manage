import logging
from datetime import datetime
from types import SimpleNamespace

from django.views.generic import ListView, DetailView, View
from django.shortcuts import redirect, render, get_object_or_404
from django.contrib import messages
from django.db import models
from django.db.models import Case, Count, OuterRef, Subquery, Value, When
from app_material_testing.mixins import TestingAccessMixin
from app_material_testing.models import TestingTask, TrialTestResult
from app_material_testing.services import TestingTaskService
from common_utils.state_machine import InvalidStateTransition

logger = logging.getLogger(__name__)


# 测试工单状态筛选 Tab
TEST_ORDER_STATUS_TABS = [
    {'value': 'ALL', 'label': '全部状态', 'icon': 'ti ti-filter'},
    {'value': 'PENDING', 'label': '待测试', 'icon': 'ti ti-clock'},
    {'value': 'IN_PROGRESS', 'label': '测试中', 'icon': 'ti ti-microscope'},
    {'value': 'COMPLETED', 'label': '已完成', 'icon': 'ti ti-check'},
    {'value': 'RESULTS_WRITTEN_BACK', 'label': '已回写', 'icon': 'ti ti-file-check'},
]


class TestingTaskListView(TestingAccessMixin, ListView):
    """测试任务列表"""
    permission_required = 'app_material_testing.view_testingtask'
    model = TestingTask
    template_name = 'apps/app_material_testing/list.html'
    context_object_name = 'testing_tasks'
    paginate_by = 20

    def get_queryset(self):
        from app_material_testing.filters import TestingTaskFilter
        qs = super().get_queryset()
        if qs is None:
            return self.model.objects.all()
        from app_trial_production.models import ProductionOrderFormulaDetail
        formula_count_sub = ProductionOrderFormulaDetail.objects.filter(
            production_order_id=OuterRef('production_order_id'),
        ).values('production_order_id').annotate(
            _count=Count('id')).values('_count')
        qs = qs.select_related(
            'production_order', 'production_order__project',
            'production_order__production_base', 'assigned_to',
        ).prefetch_related('test_items').annotate(
            test_item_count=Count('test_items'),
            formula_count=Subquery(formula_count_sub, output_field=models.IntegerField()),
        )
        self.filter = TestingTaskFilter(self.request.GET, queryset=qs)
        qs = self.filter.qs

        # 状态 tab 筛选（卡片头部 tab，非 django_filters 字段）
        status_param = self.request.GET.get('status', '')
        valid_statuses = {s.value for s in TestingTask.Status}
        if status_param == 'ALL':
            pass  # 显示全部状态
        elif status_param in valid_statuses:
            qs = qs.filter(status=status_param)

        if not self.request.GET.get('sort'):
            qs = qs.annotate(
                _status_rank=Case(
                    When(status=TestingTask.Status.PENDING, then=Value(0)),
                    When(status=TestingTask.Status.IN_PROGRESS, then=Value(1)),
                    When(status=TestingTask.Status.COMPLETED, then=Value(2)),
                    When(status=TestingTask.Status.RESULTS_WRITTEN_BACK, then=Value(3)),
                    default=Value(9),
                    output_field=models.IntegerField(),
                ),
            ).order_by('_status_rank', 'created_at')
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = getattr(self, 'filter', None)
        context['current_sort'] = self.request.GET.get('sort', '')
        context['current_status'] = self.request.GET.get('status', 'ALL')
        context['status_tabs'] = TEST_ORDER_STATUS_TABS
        return context


class TestingTaskDetailView(TestingAccessMixin, DetailView):
    """测试任务详情"""
    permission_required = 'app_material_testing.view_testingtask'
    model = TestingTask
    template_name = 'apps/app_material_testing/detail.html'
    context_object_name = 'testing_task'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            return self.model.objects.all()
        return qs.select_related(
            'production_order__project', 'production_order__project_node',
            'assigned_to',
        ).prefetch_related(
            'test_items', 'test_results__test_config', 'test_results__formula',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from app_formula.models import LabFormula

        formulas = list(LabFormula.objects.filter(
            code=self.object.production_order.trial_code,
            project=self.object.production_order.project,
        ).order_by('version'))
        context['formulas'] = formulas

        # Build matrix rows for efficient template rendering
        test_items = list(self.object.test_items.all())
        results_qs = list(self.object.test_results.all())
        results_dict = {}
        for r in results_qs:
            results_dict[(r.test_config_id, r.formula_id)] = r

        matrix_rows = []
        for item in test_items:
            row = {'test_config': item, 'cells': []}
            for f in formulas:
                result = results_dict.get((item.pk, f.pk))
                row['cells'].append(result)
            first_result = next(
                (r for r in results_qs if r.test_config_id == item.pk), None)
            row['test_date'] = first_result.test_date if first_result else None
            first_formula_result = (
                results_dict.get((item.pk, formulas[0].pk))
                if formulas else None
            )
            row['is_written_back'] = (
                first_formula_result.is_written_back
                if first_formula_result else False
            )
            matrix_rows.append(row)

        context['matrix_rows'] = matrix_rows
        context['can_fill_results'] = (
            self.object.status != TestingTask.Status.RESULTS_WRITTEN_BACK
        )
        context['can_writeback'] = (
            self.object.test_results.exists()
            and self.object.status != TestingTask.Status.RESULTS_WRITTEN_BACK
        )

        # 项目历史测试结果
        project = self.object.production_order.project
        if project:
            historical = TestingTask.objects.filter(
                production_order__project=project,
            ).select_related(
                'production_order', 'assigned_to',
            ).prefetch_related(
                'test_results__test_config', 'test_results__formula',
            ).order_by('-created_at')
            groups = {}
            for task in historical:
                code = task.production_order.trial_code
                if code not in groups:
                    groups[code] = {'code': code, 'tasks': []}
                groups[code]['tasks'].append(task)
            context['historical_test_groups'] = list(groups.values())
        return context


def _posted_date(raw):
    """只接受 YYYY-MM-DD，非法日期不回填进 date 输入框。"""
    if not raw:
        return ''
    try:
        datetime.strptime(str(raw), '%Y-%m-%d')
    except ValueError:
        return ''
    return str(raw)


class FillResultsView(TestingAccessMixin, View):
    """填写测试结果矩阵"""
    permission_required = 'app_material_testing.change_testingtask'
    template_name = 'apps/app_material_testing/fill_results.html'

    def _get_task(self):
        task = get_object_or_404(
            TestingTask.objects.select_related('production_order'),
            pk=self.kwargs['pk'])
        self.check_object_permission(task)
        return task

    def _get_formulas(self, task):
        from app_formula.models import LabFormula
        return list(LabFormula.objects.filter(
            code=task.production_order.trial_code,
            project=task.production_order.project,
        ).order_by('version'))

    def _build_matrix(self, task):
        """Build read-only matrix for GET display — single bulk query, no N+1."""
        formulas = self._get_formulas(task)
        # Batch fetch all results, index by (test_config_id, formula_id)
        all_results = TrialTestResult.objects.filter(testing_task=task)
        results_dict = {(r.test_config_id, r.formula_id): r for r in all_results}

        matrix = []
        for item in task.test_items.all():
            row = {'test_config': item, 'formula_results': [], 'test_date': None, 'remark': ''}
            for f in formulas:
                result = results_dict.get((item.pk, f.pk))
                if result is None:
                    result = TrialTestResult(
                        testing_task=task, test_config=item, formula=f)
                row['formula_results'].append({'formula': f, 'result': result})
                if result:
                    row['test_date'] = result.test_date
                    row['remark'] = result.remark
            matrix.append(row)
        return matrix, formulas

    def _pending_rows(self, task, data, formulas):
        """校验失败时，把本次新加、尚未入库的行留在页面上。

        已在任务里的 id 和查不到的 id 也留一行（可删），但不再画输入框，
        避免和原行的 value_{tc}_{formula} 重名，把已填值盖掉。
        """
        if not hasattr(data, 'getlist'):
            return []
        raw_ids = []
        seen = set()
        for raw in data.getlist('added_test_config'):
            if raw in (None, ''):
                continue
            try:
                tc_id = int(raw)
            except (TypeError, ValueError):
                continue
            if tc_id in seen:
                continue
            seen.add(tc_id)
            raw_ids.append(tc_id)
        if not raw_ids:
            return []

        from app_material.models import TestConfig
        configs = {tc.pk: tc for tc in TestConfig.objects.filter(pk__in=raw_ids)}
        on_task = set(task.test_items.values_list('pk', flat=True))
        rows = []
        for tc_id in raw_ids:
            tc = configs.get(tc_id)
            already = tc_id in on_task
            editable = tc is not None and not already
            formula_results = []
            for formula in formulas:
                if editable:
                    result = SimpleNamespace(
                        value=data.get(f'value_{tc_id}_{formula.pk}') or '',
                        value_text=data.get(f'value_text_{tc_id}_{formula.pk}') or '',
                    )
                else:
                    result = SimpleNamespace(value='', value_text='')
                formula_results.append({
                    'formula': formula,
                    'result': result,
                    'locked': not editable,
                })
            rows.append({
                'test_config': tc,
                'raw_id': tc_id,
                'pending': True,
                'already_on_task': already,
                'formula_results': formula_results,
                'test_date': None,
                'test_date_input': _posted_date(data.get(f'test_date_{tc_id}')) if editable else '',
                'remark': (data.get(f'remark_{tc_id}') or '') if editable else '',
            })
        return rows

    def _page_context(self, task, data=None):
        matrix, formulas = self._build_matrix(task)
        if data is not None:
            matrix.extend(self._pending_rows(task, data, formulas))
        return {
            'testing_task': task,
            'results_matrix': matrix,
            'formulas': formulas,
            'can_add_test_item': task.status != TestingTask.Status.RESULTS_WRITTEN_BACK,
        }

    def get(self, request, pk):
        task = self._get_task()
        return render(request, self.template_name, self._page_context(task))

    def post(self, request, pk):
        task = self._get_task()               # 内部已做可见性检查（GET 也要用）
        self.check_edit_permission(task)      # 写路径补编辑权
        if task.status == TestingTask.Status.RESULTS_WRITTEN_BACK:
            messages.warning(request, '测试结果已回写，无法再修改')
            return redirect('material_testing:detail', pk=pk)

        from app_material_testing.forms import TestResultMatrixForm
        form = TestResultMatrixForm(request.POST, testing_task=task)
        if not form.is_valid():
            for error in form.errors.get('__all__', []):
                messages.error(request, str(error))
            return render(
                request, self.template_name,
                self._page_context(task, request.POST),
            )

        # NOTE: test_date 和 remark 按测试项行（per test_config）解析，同一测试项的
        # 所有配方版本共享相同的测试日期和备注。TrialTestResult 模型中这些字段是 per-cell，
        # 但实际使用场景中同一测试项的日期/备注通常相同，此设计为有意的 UI 简化。
        results_matrix = form.cleaned_data['results_matrix']
        added_ids = form.cleaned_data.get('added_test_config_ids') or []
        from django.db import transaction
        with transaction.atomic():
            # 新项同时记到任务和工单。工单上的清单是以后创建测试任务的来源，
            # 只加在任务上的话，工单详情里的待测项目会对不上。add 不覆盖原有项。
            if added_ids:
                task.test_items.add(*added_ids)
                task.production_order.test_items.add(*added_ids)
            TestingTaskService.fill_results(task, results_matrix, request.user)
        messages.success(request, '测试结果已保存')
        return redirect('material_testing:detail', pk=pk)


class WriteBackView(TestingAccessMixin, View):
    """测试结果回写"""
    permission_required = 'app_material_testing.change_testingtask'

    def post(self, request, pk):
        task = get_object_or_404(TestingTask, pk=pk)
        self.check_object_permission(task)
        self.check_edit_permission(task)      # 写路径补编辑权
        if task.status == TestingTask.Status.RESULTS_WRITTEN_BACK:
            messages.warning(request, '测试结果已回写，无需重复操作')
            return redirect('material_testing:detail', pk=pk)

        try:
            written = TestingTaskService.write_back_results(task, request.user)
            if written:
                messages.success(request, f'已将 {written} 条测试结果回写到配方')
            else:
                messages.warning(request, '没有可回写的测试结果')
        except InvalidStateTransition as e:
            logger.exception(f"Write-back failed for task {task.pk}")
            messages.error(request, f'回写测试结果失败：{e}')
        return redirect('material_testing:detail', pk=pk)


class ForceCompleteWriteBackView(TestingAccessMixin, View):
    """手动完成并回写 — 数据缺失时强制结束任务，回写已填结果。"""
    permission_required = 'app_material_testing.change_testingtask'

    def post(self, request, pk):
        task = get_object_or_404(TestingTask, pk=pk)
        self.check_object_permission(task)
        self.check_edit_permission(task)      # 写路径补编辑权
        if task.status == TestingTask.Status.RESULTS_WRITTEN_BACK:
            messages.warning(request, '测试任务已回写，无需重复操作')
            return redirect('material_testing:detail', pk=pk)

        try:
            written = TestingTaskService.force_complete_and_writeback(task, request.user)
            messages.success(request, f'测试任务已手动完成，回写 {written} 条测试结果')
        except InvalidStateTransition as e:
            logger.exception(f"Force complete failed for task {task.pk}")
            messages.error(request, f'手动完成失败：{e}')
        return redirect('material_testing:detail', pk=pk)
