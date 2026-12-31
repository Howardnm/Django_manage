import json
import logging
from collections import OrderedDict
from itertools import groupby
from urllib.parse import urlencode

from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.http import JsonResponse
from django.views.generic import ListView, View
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from app_color_center.mixins import ColorCenterAccessMixin
from app_trial_production.models import ProductionOrder
from app_color_center.models import ColorMatchingTask
from app_project.models import Project, ProjectNode, ProjectStage
from app_basic_research.models import ResearchProject
from app_formula.models import LabFormula, ColorPowderBOM
from app_formula.services.bom_paste import recognize_bom_paste
from app_color_center.forms import ColorPowderBOMForm, ColorPowderBOMEntryFormSet
from app_color_center.services import (
    ColorMatchingTaskService, batch_copy_bom, check_order_bom_complete,
    color_bom_counts_as_filled, confirmed_color_formula_ids,
    formula_has_open_color_task,
)
from common_utils.state_machine import InvalidStateTransition

logger = logging.getLogger(__name__)


# 配色任务状态筛选 Tab
COLOR_TASK_STATUS_TABS = [
    {'value': 'ALL', 'label': '全部状态', 'icon': 'ti ti-filter'},
    {'value': 'PENDING', 'label': '待配色', 'icon': 'ti ti-clock'},
    {'value': 'IN_PROGRESS', 'label': '配色中', 'icon': 'ti ti-palette'},
    {'value': 'COMPLETED', 'label': '已完成', 'icon': 'ti ti-check'},
    {'value': 'NOT_REQUIRED', 'label': '无需配色', 'icon': 'ti ti-x'},
]


def _order_color_task(formula_details_qs):
    """明细来自同一张工单时，取出它的配色任务。没有任务则 None。"""
    order = getattr(formula_details_qs, 'instance', None)
    if order is None:
        return None
    return getattr(order, 'color_task', None)


def _formula_for_redirect(formula_id, with_bom=False):
    """取出能在配色页定位的配方。商业项目认 project_node，基础研究认 research_node。"""
    related = ['project_node', 'research_node__stage']
    if with_bom:
        related.append('color_powder_bom')
    formula = LabFormula.objects.filter(pk=formula_id).select_related(*related).first()
    if formula and (formula.project_node_id or formula.research_node_id):
        return formula
    return None


def _first_unfilled_formula(formula_details_qs):
    """首个『色粉还没确认』且能定位的配方（用于跳转定位）；无则 None。

    未完成的配色任务下发之前填的明细，不算已确认。
    """
    task = _order_color_task(formula_details_qs)
    for fd in formula_details_qs.filter(needs_color_matching=True):
        formula = _formula_for_redirect(fd.formula_id, with_bom=True)
        if formula and not color_bom_counts_as_filled(formula, task):
            return formula
    return None


def _first_formula_with_node(formula_details_qs):
    """首个能定位的配方（不区分是否已填 BOM），用于「查看详情」跳转定位。"""
    for fd in formula_details_qs.filter(needs_color_matching=True):
        formula = _formula_for_redirect(fd.formula_id)
        if formula:
            return formula
    return None


def _fill_redirect_params(formula):
    """由未填配方生成 fill 页跳转参数（stage/round/formula_id）。"""
    if not formula:
        return ''
    if formula.project_node_id:
        stage = formula.project_node.stage
        round_no = formula.project_node.round
    elif formula.research_node_id:
        stage = formula.research_node.stage_id
        round_no = formula.research_node.round
    else:
        return ''
    return f"stage={stage}&round={round_no}&formula_id={formula.pk}"


class _ColorProjectContextMixin:
    """项目配色页共享上下文构建逻辑（非权限，仅供 GET 详情 / POST 失败重渲染复用）。

    与权限无关，故不以（外部）权限 Mixin 形式存在；下划线前缀表示模块内部私有。
    基础研究页只覆盖下面的钩子，GET/POST 仍走这里。
    """

    STAGE_ORDER = ProjectNode.FORMULA_STAGES
    color_page_url_name = 'color_center:project'
    color_save_url_name = 'color_center:project_save'
    project_detail_url_name = 'project_detail'

    def _resolve_project(self):
        if not hasattr(self, '_project'):
            self._project = get_object_or_404(
                Project.objects.select_related('material'),
                pk=self.kwargs['project_pk'])
        return self._project

    def _project_material(self, project):
        return project.material if project else None

    def _formula_node(self, formula):
        return formula.project_node

    def _stage_key(self, node):
        return node.stage

    def _stage_label(self, node):
        return dict(ProjectStage.choices)[node.stage]

    def _stage_sort_key(self, node):
        try:
            return self.STAGE_ORDER.index(node.stage)
        except ValueError:
            return len(self.STAGE_ORDER)

    def _formula_belongs(self, formula, project):
        return formula.project_id == project.pk

    def _requested_stage(self, request, source):
        return source.get('stage', self.STAGE_ORDER[0])

    def _fetch_formulas(self, project, material):
        project_formulas = LabFormula.objects.filter(
            project=project, project_node__isnull=False,
        ).select_related(
            'project_node', 'material_type', 'creator', 'process', 'project',
        ).prefetch_related(
            'bom_lines__raw_material__category',
            'test_results__test_config__category',
            # 色粉条目必须一起 prefetch：模板读 color_powder_bom.cost，
            # 只 prefetch color_powder_bom 的话每个配方仍会为 entries 打一次查询
            'color_powder_bom__entries__raw_material__category',
        ).order_by('version')

        material_formulas = LabFormula.objects.none()
        # 同一成品材料下其他项目的配方只给配色团队（bypass_role_groups），研发只看当前项目。
        if material and ColorCenterAccessMixin.user_has_bypass(self.request.user):
            material_formulas = LabFormula.objects.filter(
                project__material=material, project_node__isnull=False,
            ).exclude(
                pk__in=project_formulas.values_list('pk', flat=True),
            ).select_related(
                'project', 'project_node', 'material_type', 'creator', 'process',
            ).prefetch_related(
                'bom_lines__raw_material__category',
                'test_results__test_config__category',
                'color_powder_bom',
            ).order_by('version')

        formulas = sorted(
            list(project_formulas) + list(material_formulas),
            key=lambda f: (f.version if f.version else 1),
        )

        # 预热成本计算器：模板多处读 color_powder_bom.cost（侧边栏/对比表/填充页），
        # 共用一次价格装载
        from app_formula.services import FormulaCostCalculator
        FormulaCostCalculator.for_formulas(formulas)

        return formulas

    def _build_color_powder_bom_matrix(self, formulas):
        if not formulas:
            return [], []
        formulas = sorted(formulas, key=lambda f: f.created_at)
        columns = [{'type': 'formula', 'obj': f} for f in formulas]
        all_raw_materials = set()
        cpbom_map = {}
        for f in formulas:
            cpbom_map[f.id] = {}
            bom = getattr(f, 'color_powder_bom', None)
            if bom:
                # 只用 .all()：.select_related() 会新建查询、丢掉 prefetch 缓存
                for entry in bom.entries.all():
                    all_raw_materials.add(entry.raw_material)
                    cpbom_map[f.id][entry.raw_material_id] = entry
        sorted_raw_materials = sorted(all_raw_materials, key=lambda x: (x.category.order, x.name))
        cpbom_matrix = []
        for rm in sorted_raw_materials:
            row = {'item': rm, 'values': []}
            for col in columns:
                entry = cpbom_map.get(col['obj'].id, {}).get(rm.id)
                if entry:
                    row['values'].append({
                        'percentage': entry.percentage,
                        'feeding_port': entry.get_feeding_port_display(),
                        'is_pre_mix': entry.is_pre_mix,
                        'pre_mix_order': entry.pre_mix_order,
                        'pre_mix_time': entry.pre_mix_time,
                        'weighing_scale': entry.get_weighing_scale_display(),
                        'is_empty': False,
                    })
                else:
                    row['values'].append({'is_empty': True})
            cpbom_matrix.append(row)
        return columns, cpbom_matrix

    def _build_stage_groups(self, all_formulas):
        """按阶段/轮次分组，返回 (stage_round_items, all_stage_formulas)"""
        stage_grouped = OrderedDict()
        stage_meta = {}
        all_stage_formulas = []
        for f in all_formulas:
            node = self._formula_node(f)
            if not node:
                continue
            all_stage_formulas.append(f)
            s = self._stage_key(node)
            stage_meta.setdefault(s, node)
            if s not in stage_grouped:
                stage_grouped[s] = OrderedDict()
            r = node.round
            if r not in stage_grouped[s]:
                stage_grouped[s][r] = []
            stage_grouped[s][r].append(f)

        stage_round_items = []
        for stage in sorted(stage_grouped, key=lambda key: self._stage_sort_key(stage_meta[key])):
            for r in sorted(stage_grouped[stage].keys()):
                stage_round_items.append({
                    'stage': stage,
                    'stage_display': self._stage_label(stage_meta[stage]),
                    'round': r,
                    'formulas': stage_grouped[stage][r],
                })
        return stage_round_items, all_stage_formulas

    def _resolve_active_formulas(self, request, stage_round_items, source=None):
        """根据请求参数定位当前活跃阶段/轮次，返回 (active_stage, active_round, active_formulas)"""
        source = request.GET if source is None else source
        active_stage = self._requested_stage(request, source)
        try:
            active_round = int(source.get('round')) if source.get('round') else None
        except (ValueError, TypeError):
            active_round = None

        active_item = None
        for item in stage_round_items:
            if item['stage'] == active_stage and (active_round is None or item['round'] == active_round):
                active_item = item
                break
        if active_item is None and stage_round_items:
            active_item = stage_round_items[0]

        if active_item:
            return active_item['stage'], active_item['round'], active_item['formulas']
        return active_stage, active_round, []

    def _build_formula_groups(self, active_formulas, selected_formula):
        """按 code 聚合配方组，并展开选中配方所在组。返回 formula_groups 列表。

        所有实验单一律折叠（含只有一个版本的），侧边栏形态保持统一 ——
        与配方过程页 ProjectFormulaProcessView 的做法一致。
        """
        active_formulas_sorted = sorted(active_formulas, key=lambda f: (f.code or '', f.version))
        formula_groups = []
        for code, items in groupby(active_formulas_sorted, key=lambda f: f.code):
            formula_groups.append({
                'code': code,
                'formulas': list(items),
                'is_collapsed': True,
            })

        if selected_formula:
            for g in formula_groups:
                if any(f.pk == selected_formula.pk for f in g['formulas']):
                    g['is_collapsed'] = False
                    break
        return formula_groups

    def _page_urls(self, project):
        return {
            'color_save_url': reverse(self.color_save_url_name, kwargs={'project_pk': project.pk}),
            'project_detail_url': reverse(self.project_detail_url_name, kwargs={'pk': project.pk}),
        }

    def _build_base_context(self):
        """构建 GET/POST 共享的基础上下文"""
        project = self._resolve_project()
        self.check_object_permission(project)
        material = self._project_material(project)
        all_formulas = self._fetch_formulas(project, material)
        stage_round_items, all_stage_formulas = self._build_stage_groups(all_formulas)

        # 本项目实验单都能补色粉，不看有没有工单、有没有勾需要配色。
        # 别的项目带过来的历史配方不在这里。
        color_formula_ids = {
            formula.pk for formula in all_formulas
            if self._formula_belongs(formula, project)
        }

        return {
            'project': project,
            'material': material,
            'stage_round_items': stage_round_items,
            'all_stage_formulas': all_stage_formulas,
            'all_formulas': all_formulas,
            'color_formula_ids': color_formula_ids,
            'confirmed_color_formula_ids': confirmed_color_formula_ids(all_formulas),
            **self._page_urls(project),
        }


class TaskListView(ColorCenterAccessMixin, ListView):
    """配色任务列表 — 按排产工单展示配色任务状态"""
    permission_required = 'app_color_center.view_colormatchingtask'
    model = ProductionOrder
    template_name = 'apps/app_color_center/task_list.html'
    context_object_name = 'orders'
    paginate_by = 20

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            qs = self.model.objects.all()
        qs = qs.filter(
            formula_details__needs_color_matching=True,
        ).exclude(
            status__in=[ProductionOrder.Status.DRAFT,
                        ProductionOrder.Status.WORKFLOW_RUNNING,
                        ProductionOrder.Status.ACCEPTED,
                        ProductionOrder.Status.CANCELED],
        ).select_related(
            'project', 'research_project', 'creator', 'production_base', 'color_task',
        ).distinct()
        from app_color_center.filters import ColorTaskFilter
        self.filter = ColorTaskFilter(self.request.GET, queryset=qs)
        qs = self.filter.qs

        # 配色状态 tab 筛选（卡片头部 tab，非 django_filters 字段）
        status_param = self.request.GET.get('status', '')
        valid_statuses = {s.value for s in ColorMatchingTask.Status}
        if status_param == 'ALL':
            pass  # 显示全部状态
        elif status_param in valid_statuses:
            qs = qs.filter(color_task__status=status_param)

        if not self.request.GET.get('sort'):
            qs = qs.annotate(
                _status_rank=Case(
                    When(color_task__status=ColorMatchingTask.Status.PENDING, then=Value(0)),
                    When(color_task__status=ColorMatchingTask.Status.IN_PROGRESS, then=Value(1)),
                    When(color_task__status=ColorMatchingTask.Status.COMPLETED, then=Value(2)),
                    When(color_task__status=ColorMatchingTask.Status.NOT_REQUIRED, then=Value(3)),
                    default=Value(9),
                    output_field=IntegerField(),
                ),
            ).order_by('_status_rank', 'created_at')
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = self.filter
        context['current_sort'] = self.request.GET.get('sort', '')
        context['current_status'] = self.request.GET.get('status', 'ALL')
        context['status_tabs'] = COLOR_TASK_STATUS_TABS
        # 预计算当前页工单的配色完成进度 + 跳转参数
        context['order_stats'], context['order_redirect_params'], context['order_detail_params'] = \
            self._compute_order_stats(context['page_obj'])
        return context

    @staticmethod
    def _compute_order_stats(page_obj):
        order_stats = {}
        order_redirect_params = {}
        order_detail_params = {}
        for o in page_obj:
            total = 0
            done = 0
            task = getattr(o, 'color_task', None)
            for fd in o.formula_details.filter(needs_color_matching=True):
                total += 1
                formula = LabFormula.objects.filter(
                    pk=fd.formula_id).select_related('color_powder_bom').first()
                if formula and color_bom_counts_as_filled(formula, task):
                    done += 1
            order_stats[o.pk] = {'total': total, 'done': done}
            order_redirect_params[o.pk] = _fill_redirect_params(
                _first_unfilled_formula(o.formula_details))
            # 「查看详情」跳转定位：优先未填配方，已完成时回退首个带节点配方
            order_detail_params[o.pk] = order_redirect_params[o.pk] or _fill_redirect_params(
                _first_formula_with_node(o.formula_details))
        return order_stats, order_redirect_params, order_detail_params


class ProjectListPageView(ColorCenterAccessMixin, ListView):
    """配色项目列表 — 按项目维度聚合"""
    permission_required = 'app_color_center.view_colormatchingtask'
    model = Project
    template_name = 'apps/app_color_center/project_list.html'
    context_object_name = 'projects'
    paginate_by = 10

    def get_queryset(self):
        # 配色中心已关闭部门隔离（enforce_dept_isolation=False），此处按角色全量可见，无需 L4 过滤。
        # 有关联配方的项目都列出，不看有没有工单、也不看是否勾了需要配色。
        project_ids = LabFormula.objects.exclude(
            project_id=None,
        ).values('project_id')
        qs = Project.objects.filter(
            pk__in=project_ids,
        ).select_related('manager', 'material')
        from app_color_center.filters import ColorProjectFilter
        self.filter = ColorProjectFilter(self.request.GET, queryset=qs)
        qs = self.filter.qs.order_by('-created_at')
        # 研发按项目负责人隔离、配色中心人员跳过（复用基类 L4/L5 配置）
        return self.apply_isolation(qs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = self.filter
        context['current_sort'] = self.request.GET.get('sort', '')
        context['project_stats'] = self._compute_project_stats(context['page_obj'])
        return context

    @staticmethod
    def _compute_project_stats(page_obj):
        """分母是项目工单里勾了「需要配色」的配方明细数，分子是其中已确认的。"""
        from app_trial_production.models import ProductionOrderFormulaDetail

        projects = list(page_obj)
        if not projects:
            return {}
        details = ProductionOrderFormulaDetail.objects.filter(
            production_order__project__in=projects,
            needs_color_matching=True,
        ).select_related(
            'production_order__color_task',
        ).prefetch_related('formula__color_powder_bom__entries')
        project_stats = {
            project.pk: {'total': 0, 'done': 0} for project in projects
        }
        for detail in details:
            stats = project_stats.get(detail.production_order.project_id)
            if stats is None:
                continue
            stats['total'] += 1
            task = getattr(detail.production_order, 'color_task', None)
            if color_bom_counts_as_filled(detail.formula, task):
                stats['done'] += 1
        return project_stats


class ResearchProjectListPageView(ColorCenterAccessMixin, ListView):
    """基础研究配色列表 — 有配方的研究项目都列出。"""
    permission_required = 'app_color_center.view_colormatchingtask'
    model = ResearchProject
    template_name = 'apps/app_color_center/research_project_list.html'
    context_object_name = 'projects'
    paginate_by = 10

    def get_queryset(self):
        project_ids = LabFormula.objects.exclude(
            research_project_id=None,
        ).values('research_project_id')
        qs = ResearchProject.objects.filter(
            pk__in=project_ids,
        ).select_related('manager', 'category')
        from app_color_center.filters import ColorResearchProjectFilter
        self.filter = ColorResearchProjectFilter(self.request.GET, queryset=qs)
        qs = self.filter.qs.order_by('-created_at')
        return self.apply_isolation(qs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = self.filter
        context['current_sort'] = self.request.GET.get('sort', '')
        context['project_stats'] = self._compute_project_stats(context['page_obj'])
        return context

    @staticmethod
    def _compute_project_stats(page_obj):
        """分母是研究项目工单里勾了「需要配色」的配方明细数，分子是其中已确认的。"""
        from app_trial_production.models import ProductionOrderFormulaDetail

        projects = list(page_obj)
        if not projects:
            return {}
        details = ProductionOrderFormulaDetail.objects.filter(
            production_order__research_project__in=projects,
            needs_color_matching=True,
        ).select_related(
            'production_order__color_task',
        ).prefetch_related('formula__color_powder_bom__entries')
        project_stats = {
            project.pk: {'total': 0, 'done': 0} for project in projects
        }
        for detail in details:
            stats = project_stats.get(detail.production_order.research_project_id)
            if stats is None:
                continue
            stats['total'] += 1
            task = getattr(detail.production_order, 'color_task', None)
            if color_bom_counts_as_filled(detail.formula, task):
                stats['done'] += 1
        return project_stats


class _ResearchColorMixin(_ColorProjectContextMixin):
    """基础研究配色页。阶段是外键，没有成品材料，也不看其他项目的配方。"""

    color_page_url_name = 'color_center:research_project'
    color_save_url_name = 'color_center:research_project_save'
    project_detail_url_name = 'basic_research_detail'

    def _resolve_project(self):
        if not hasattr(self, '_project'):
            self._project = get_object_or_404(
                ResearchProject.objects.select_related('category', 'manager'),
                pk=self.kwargs['project_pk'])
        return self._project

    def _project_material(self, project):
        return None

    def _formula_node(self, formula):
        return formula.research_node

    def _stage_key(self, node):
        return node.stage_id

    def _stage_label(self, node):
        return node.stage.name

    def _stage_sort_key(self, node):
        return (node.stage.order, node.stage_id)

    def _formula_belongs(self, formula, project):
        return formula.research_project_id == project.pk

    def _requested_stage(self, request, source):
        raw = source.get('stage')
        try:
            return int(raw) if raw else None
        except (ValueError, TypeError):
            return None

    def _fetch_formulas(self, project, material):
        formulas = list(LabFormula.objects.filter(
            research_project=project, research_node__isnull=False,
        ).select_related(
            'research_node__stage', 'material_type', 'creator', 'process',
        ).prefetch_related(
            'bom_lines__raw_material__category',
            'test_results__test_config__category',
            'color_powder_bom__entries__raw_material__category',
        ).order_by('version'))

        from app_formula.services import FormulaCostCalculator
        FormulaCostCalculator.for_formulas(formulas)
        return formulas


class ProjectColorView(ColorCenterAccessMixin, _ColorProjectContextMixin, View):
    """项目配色页（GET）— 含配方侧边栏 + BOM 展示/填写 + 对比模式"""
    permission_required = 'app_color_center.view_colormatchingtask'
    template_name = 'apps/app_color_center/fill.html'

    def get(self, request, *args, **kwargs):
        ctx = self._build_base_context()
        stage_round_items = ctx['stage_round_items']
        all_stage_formulas = ctx['all_stage_formulas']

        active_stage, active_round, active_formulas = self._resolve_active_formulas(
            request, stage_round_items)

        # 选中配方
        compare_mode = request.GET.get('compare') == '1'
        global_compare = compare_mode and not request.GET.get('stage')
        selected_formula = None
        selected_formula_id = request.GET.get('formula_id')
        if selected_formula_id and not compare_mode:
            try:
                selected_formula = next(f for f in active_formulas if str(f.pk) == selected_formula_id)
            except StopIteration:
                pass
        if not selected_formula and active_formulas:
            selected_formula = active_formulas[0]

        formula_groups = self._build_formula_groups(active_formulas, selected_formula)

        # 对比模式矩阵
        compare_formulas = all_stage_formulas if global_compare else active_formulas
        cpbom_columns, cpbom_matrix = [], []
        if compare_mode and compare_formulas:
            cpbom_columns, cpbom_matrix = self._build_color_powder_bom_matrix(compare_formulas)

        # 写权限：无 change_colormatchingtask 权限的用户不展示填写/编辑表单。
        # 复用 AccessMixin 的 L1/L2 管控 + 写视图已声明的 L3 权限码，避免重复硬编码。
        # （原 ColorCenterWriteMixin 已合并进 ColorCenterAccessMixin，两者配置逐字段相同）
        can_write = ColorCenterAccessMixin.user_can(
            request.user, ProjectColorSaveView.permission_required)

        # BOM 表单 / 只读展示
        bom_form = None
        entry_formset = None
        bom_entries = None
        readonly = False
        if selected_formula:
            bom = getattr(selected_formula, 'color_powder_bom', None)
            # 还挂着未完成的配色任务时，有写权限直接进编辑，不必再点「修改」。
            open_task = (
                not compare_mode
                and formula_has_open_color_task(selected_formula)
            )
            if bom:
                bom_entries = bom.entries.select_related('raw_material__category').order_by('id')
                # 有写权限且显式进入编辑态时才展示表单，否则只读
                if can_write and (request.GET.get('edit') == '1' or open_task):
                    bom_form = ColorPowderBOMForm(instance=bom)
                    entry_formset = ColorPowderBOMEntryFormSet(instance=bom, prefix='entries')
                    readonly = False
                else:
                    readonly = True
            elif can_write:
                # 无 BOM 且有写权限 → 首次填写表单
                bom_form = ColorPowderBOMForm(instance=None)
                entry_formset = ColorPowderBOMEntryFormSet(instance=None, prefix='entries')
                readonly = False
            else:
                # 无 BOM 且无写权限 → 无表单、无只读条目
                readonly = True

        stock_totals = {}
        bom_clipboard_text = ''
        if not compare_mode and entry_formset is not None:
            from app_raw_material.models import RawMaterial
            stock_totals = RawMaterial.unrestricted_stock_totals(
                form['raw_material'].value()
                for form in entry_formset
                if form['raw_material'].value()
            )
        elif readonly and not compare_mode and bom_entries is not None:
            bom_entries = list(bom_entries)
            from app_raw_material.models import RawMaterial
            from app_color_center.units import percentage_to_grams
            from common_utils.formatting import bom_lines_clipboard
            stock_totals = RawMaterial.unrestricted_stock_totals(
                entry.raw_material_id for entry in bom_entries
            )
            bom_clipboard_text = bom_lines_clipboard(
                bom_entries,
                lambda value: format(percentage_to_grams(value), 'f'),
            )

        context = {
            'project': ctx['project'],
            'material': ctx['material'],
            'color_save_url': ctx['color_save_url'],
            'project_detail_url': ctx['project_detail_url'],
            'stage_round_items': stage_round_items,
            'active_stage': active_stage,
            'active_round': active_round,
            'active_formulas': active_formulas,
            'formula_groups': formula_groups,
            'total_formula_count': len(all_stage_formulas),
            'selected_formula': selected_formula,
            'compare_mode': compare_mode,
            'global_compare': global_compare,
            'cpbom_columns': cpbom_columns,
            'cpbom_matrix': cpbom_matrix,
            'bom_form': bom_form,
            'entry_formset': entry_formset,
            'bom_entries': bom_entries,
            'bom_clipboard_text': bom_clipboard_text,
            'stock_totals': stock_totals,
            'readonly': readonly,
            'can_write': can_write,
            'color_formula_ids': ctx['color_formula_ids'],
            'confirmed_color_formula_ids': ctx['confirmed_color_formula_ids'],
        }
        return render(request, self.template_name, context)


class ProjectColorSaveView(ColorCenterAccessMixin, _ColorProjectContextMixin, View):
    """项目配色页（POST）— 保存色粉 BOM + 批量复制 + 推进配色任务"""
    permission_required = 'app_color_center.change_colormatchingtask'
    template_name = 'apps/app_color_center/fill.html'

    def post(self, request, *args, **kwargs):
        formula_id = request.POST.get('formula_id')
        selected_formula = get_object_or_404(LabFormula, pk=formula_id)

        project = self._resolve_project()
        self.check_object_permission(project)
        self.check_edit_permission(project)   # 写路径补编辑权（内部已含可见性前置）
        if not self._formula_belongs(selected_formula, project):
            raise PermissionDenied("配方不属于当前项目")

        # 绑定到已有 BOM（或带 formula 的未保存实例），待校验通过后才真正落库，
        # 避免校验失败时留下 0 条目的空 BOM。
        bom = getattr(selected_formula, 'color_powder_bom', None)
        if bom is None:
            bom = ColorPowderBOM(formula=selected_formula)
        bom_form = ColorPowderBOMForm(request.POST, instance=bom)
        entry_formset = ColorPowderBOMEntryFormSet(request.POST, instance=bom, prefix='entries')

        if bom_form.is_valid() and entry_formset.is_valid():
            # 先取关联工单 ID（batch_copy + 任务推进都需要），避免在循环中重复查询
            from app_trial_production.models import ProductionOrderFormulaDetail
            order_ids = list(ProductionOrderFormulaDetail.objects.filter(
                formula=selected_formula,
            ).values_list('production_order_id', flat=True))
            first_order_id = order_ids[0] if order_ids else None

            with transaction.atomic():
                bom = bom_form.save(commit=False)
                bom.filled_by = request.user
                bom.save()
                entry_formset.instance = bom
                entry_formset.save()

                # 批量保存/覆盖：将该配方的 BOM 复制到同实验单号下其他需配色的配方
                batch_mode = request.POST.get('batch_save_mode', '')
                if batch_mode in ('save', 'overwrite'):
                    trial_code = selected_formula.code
                    overwrite = (batch_mode == 'overwrite')
                    copied = batch_copy_bom(
                        selected_formula, trial_code, request.user,
                        overwrite=overwrite,
                        production_order_id=first_order_id,
                    )
                    if copied:
                        label = '覆盖' if overwrite else '复制'
                        messages.success(request, f'已批量{label}色粉BOM到 {copied} 个配方版本')

                # BOM 保存后自动推进关联工单的 ColorMatchingTask
                for order_id in order_ids:
                    try:
                        task = ColorMatchingTask.objects.get(production_order_id=order_id)
                    except ColorMatchingTask.DoesNotExist:
                        continue
                    # 已经完成的跳过。没勾需要配色的工单也不推进：
                    # 那种工单没有需配色明细，完成检查会空过，误判成配色完成。
                    if task.status in (
                        ColorMatchingTask.Status.COMPLETED,
                        ColorMatchingTask.Status.NOT_REQUIRED,
                    ):
                        continue
                    if not task.production_order.formula_details.filter(
                        needs_color_matching=True,
                    ).exists():
                        continue
                    if task.status == ColorMatchingTask.Status.PENDING:
                        try:
                            ColorMatchingTaskService.start_task(task, request.user)
                        except InvalidStateTransition as e:
                            logger.warning(f"ColorMatchingTask start failed: order={order_id}, {e}")
                            messages.warning(request, f'工单配色任务启动异常：{e}')
                            continue
                    # 检查该工单所有需配色的配方 BOM 是否都已填完
                    if check_order_bom_complete(task.production_order):
                        try:
                            ColorMatchingTaskService.complete_task(task, request.user)
                        except InvalidStateTransition as e:
                            logger.warning(f"ColorMatchingTask complete failed: order={order_id}, {e}")
                            messages.warning(request, f'工单配色任务完成异常：{e}')

            messages.success(request, f'配方 {selected_formula.name} v{selected_formula.version} 色粉BOM已保存')

            # 保存后回跳：携带 stage/round/formula_id 定位到刚保存的配方
            url = reverse(self.color_page_url_name, kwargs={'project_pk': project.pk})
            node = self._formula_node(selected_formula)
            params = {
                'formula_id': str(selected_formula.pk),
            }
            if node:
                params['stage'] = self._stage_key(node)
                params['round'] = node.round
            return redirect(f'{url}?{urlencode(params)}')

        # POST 失败：完整重建上下文，保留阶段/轮次导航和已有 BOM 数据
        ctx = self._build_base_context()
        stage_round_items = ctx['stage_round_items']
        all_stage_formulas = ctx['all_stage_formulas']

        # 校验失败时按当前配方的节点回到对应阶段，表单没有提交 stage
        node = self._formula_node(selected_formula)
        posted = request.POST.copy()
        if node and not posted.get('stage'):
            posted['stage'] = str(self._stage_key(node))
            posted['round'] = str(node.round)
        active_stage, active_round, active_formulas = self._resolve_active_formulas(
            request, stage_round_items, source=posted)
        if not active_formulas:
            active_formulas = all_stage_formulas

        formula_groups = self._build_formula_groups(active_formulas, selected_formula)
        from app_raw_material.models import RawMaterial

        # 已有的 BOM entries（从已保存的 BOM 读取；未落库的实例无法访问反向关系）
        existing_bom = getattr(selected_formula, 'color_powder_bom', None)
        bom_entries = None
        if existing_bom and existing_bom.pk:
            bom_entries = existing_bom.entries.select_related('raw_material__category').order_by('id')

        return render(request, self.template_name, {
            'project': ctx['project'],
            'material': ctx['material'],
            'color_save_url': ctx['color_save_url'],
            'project_detail_url': ctx['project_detail_url'],
            'stage_round_items': stage_round_items,
            'active_stage': active_stage,
            'active_round': active_round,
            'active_formulas': active_formulas,
            'formula_groups': formula_groups,
            'total_formula_count': len(all_stage_formulas),
            'selected_formula': selected_formula,
            'compare_mode': False,
            'global_compare': False,
            'cpbom_columns': [],
            'cpbom_matrix': [],
            'bom_form': bom_form,
            'entry_formset': entry_formset,
            'bom_entries': bom_entries,
            'stock_totals': RawMaterial.unrestricted_stock_totals(
                form['raw_material'].value()
                for form in entry_formset
                if form['raw_material'].value()
            ),
            'readonly': False,
            'color_formula_ids': ctx['color_formula_ids'],
            'confirmed_color_formula_ids': ctx['confirmed_color_formula_ids'],
        })


class ResearchColorView(_ResearchColorMixin, ProjectColorView):
    """基础研究配色页（GET）。填写和对比沿用产品项目配色页。"""


class ResearchColorSaveView(_ResearchColorMixin, ProjectColorSaveView):
    """基础研究配色页（POST）。保存校验与任务推进沿用产品项目配色页。"""


_MAX_PASTE_TEXT = 100_000


class ColorBomPasteRecognizeView(ColorCenterAccessMixin, View):
    """识别粘贴的 SAP / 名称 / G/25KG。只读，不写库。

    配色人员没有配方新增/编辑权限，不能走 formula_bom_paste。
    第三列按本页单位原样返回，换算仍由保存时的 clean_percentage 完成。
    """

    permission_required = 'app_color_center.change_colormatchingtask'

    def post(self, request, *args, **kwargs):
        try:
            payload = json.loads(request.body.decode() or '{}')
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'error': '请求格式不正确'}, status=400)
        text = payload.get('text', '')
        if not isinstance(text, str):
            return JsonResponse({'error': '请求格式不正确'}, status=400)
        if len(text) > _MAX_PASTE_TEXT:
            return JsonResponse({'error': '内容过长'}, status=400)
        try:
            result = recognize_bom_paste(text, request.user)
        except PermissionDenied:
            return JsonResponse({'error': '没有原材料查询权限'}, status=403)
        return JsonResponse(result, status=400 if result.get('error') else 200)