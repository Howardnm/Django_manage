import logging
from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.urls import reverse
from django.views import View
from django.views.generic import ListView, CreateView, UpdateView, DetailView
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, get_object_or_404
from django.core.exceptions import PermissionDenied
from django.db.models import Subquery, OuterRef, DecimalField, Q

from app_formula.models import LabFormula, FormulaBOM, FormulaTestResult
from app_formula.services.alt_groups import ordered_bom_lines
from app_formula.forms import LabFormulaForm, FormulaBOMFormSet, FormulaTestResultFormSet
from app_formula.utils.filters import LabFormulaFilter
from app_formula.mixins import FormulaAccessMixin
from app_formula.services import FormulaEditPolicy, FormulaVersionError
from app_project.mixins import ProjectAccessMixin
from app_project.models import Project
from app_formula.utils.search_picker_config import for_formula_import, for_process_profile
from common_utils.constants import STD_TABS

logger = logging.getLogger(__name__)


def _stock_totals_for_forms(forms):
    """表单里已选原材料的当前非限制库存合计。没选料的行不参与。"""
    from app_raw_material.models import RawMaterial

    ids = []
    for form in forms:
        raw_id = form['raw_material'].value()
        if raw_id:
            ids.append(raw_id)
    return RawMaterial.unrestricted_stock_totals(ids)


def _return_url(request):
    """编辑页里的 next：校验失败重绘和模式切换继续带着它。

    保存成功不再走这里，见 ``_formula_after_save_url``。
    表单里已经带了 next 时以它为准。校验失败重绘时 Referer 是本页，
    不能拿它把原先的去向盖掉。
    """
    if request.method == 'POST':
        posted = request.POST.get('next', '')
        if posted:
            return posted
    return request.GET.get('next') or request.META.get('HTTP_REFERER', '')


def formula_process_url(formula):
    """配方过程页地址，带上阶段、轮次和配方，落到该配方所在的位置。

    竞品、以及有项目但没有节点的配方，过程页都归在「客户竞品」。
    没有关联项目时返回空串，调用方据此不显示返回按钮。
    """
    if formula.research_project_id and not formula.project_id:
        base = reverse('basic_research_formula_process', kwargs={'pk': formula.research_project_id})
        node = formula.research_node
        if node is None:
            return f'{base}?formula_id={formula.pk}'
        return (
            f'{base}?stage={node.stage_id}&round={node.round}&formula_id={formula.pk}'
        )
    if not formula.project_id:
        return ''
    base = reverse('project_formula_process', kwargs={'pk': formula.project_id})
    if formula.is_competitor or not formula.project_node_id:
        return f'{base}?stage=COMPETITOR&formula_id={formula.pk}'
    node = formula.project_node
    return f'{base}?stage={node.stage}&round={node.round}&formula_id={formula.pk}'


def _formula_after_save_url(formula):
    """保存成功后的去向。有关联项目则打开该配方所在的阶段/轮次，否则回列表。"""
    return formula_process_url(formula) or reverse('formula_list')


def _research_node_display(node):
    """基础研究节点的展示文案。"""
    if not node:
        return None
    return f"{node.stage.name} 第{node.round}轮"


def _alt_kwargs(cleaned):
    """从一行 BOM 的 cleaned_data 取出替代组四列。没有就全部空着。"""
    cleaned = cleaned or {}
    return {
        'alt_group': (cleaned.get('alt_group') or '').strip().upper(),
        'alt_strategy': cleaned.get('alt_strategy') or '',
        'alt_priority': cleaned.get('alt_priority'),
        'usage_percent': cleaned.get('usage_percent'),
    }


def _build_integrity_error_message(e):
    """将 IntegrityError（唯一约束冲突）转为用户友好的错误信息"""
    err_str = str(e)
    if 'uq_test_manual' in err_str:
        return '测试项目重复：同一配方中已存在相同的测试项目，请检查并删除重复的测试行。'
    if 'uq_test_per_order' in err_str:
        return '该工单回写的测试结果已存在，请勿重复录入。'
    return '保存失败，数据违反唯一性约束，请检查输入是否重复。'


def _build_formula_error_message(form, bom_formset=None, test_formset=None):
    """构建详细的字段错误信息（主表单 + BOM明细 + 测试结果；纯文本，多行用 \\n 分隔）"""
    lines = ['保存失败，请修正以下问题：']
    found = False

    for field_name, errs in form.errors.items():
        for e in errs:
            if field_name == '__all__':
                lines.append(f'• {e}')
            else:
                label = form[field_name].label if field_name in form.fields else field_name
                lines.append(f'• {label}: {e}')
            found = True

    for label, formset in [('BOM明细', bom_formset), ('测试结果', test_formset)]:
        if not formset:
            continue
        for e in formset.non_form_errors():
            lines.append(f'• {label}: {e}')
            found = True
        for i, sf in enumerate(formset):
            if not sf.errors:
                continue
            for field_name, errs in sf.errors.items():
                for e in errs:
                    if field_name == '__all__':
                        lines.append(f'• {label} 第{i+1}行: {e}')
                    else:
                        flabel = sf[field_name].label if field_name in sf.fields else field_name
                        lines.append(f'• {label} 第{i+1}行 {flabel}: {e}')
                    found = True

    if not found:
        lines.append('• 请检查各字段的错误提示信息。')

    return '\n'.join(lines)


class FormulaPrepareView(ProjectAccessMixin, View):
    """从项目节点中转：校验项目权限，存储关联信息到 session，跳转配方新增页"""
    permission_required = 'app_project.view_project'

    def post(self, request):
        project_id = request.POST.get('project_id')
        project_node_id = request.POST.get('project_node_id')
        name = request.POST.get('name', '')

        if project_id:
            project = get_object_or_404(Project.objects.select_related('manager'), pk=project_id)
            self.check_object_permission(project)

            if not project.material:
                messages.error(request, f'项目"{project.name}"尚未关联成品材料，请先在项目详情中关联材料后再创建配方。')
                return redirect(reverse('project_detail', kwargs={'pk': project_id}))

        request.session['formula_prepare'] = {
            'project_id': project_id,
            'project_node_id': project_node_id,
            'name': name,
        }
        return redirect(reverse('formula_add'))


class FormulaStartFreshView(FormulaAccessMixin, View):
    """从配方列表页新增配方：清理 session 中残留的 project 关联"""
    permission_required = 'app_formula.view_labformula'

    def get(self, request):
        request.session.pop('formula_prepare', None)
        return redirect('formula_add')


class FormulaImportPrepareView(FormulaAccessMixin, View):
    """将待导入的实验单 code 存入 session，跳转新增页以预填充 formsets（合并该实验单下所有版本的 BOM）"""
    permission_required = 'app_formula.add_labformula'

    def post(self, request):
        experiment_code = request.POST.get('experiment_code')
        if not experiment_code:
            messages.error(request, '请选择要导入的实验单')
            return redirect(reverse('formula_add'))
        # 验证该实验单下至少有一个配方版本，且用户有权限访问
        formulas = LabFormula.objects.filter(code=experiment_code)
        if not formulas.exists():
            messages.error(request, f'实验单「{experiment_code}」不存在')
            return redirect(reverse('formula_add'))
        # 对每个版本的 formula 做权限校验
        for f in formulas:
            self.check_object_permission(f)

        session_data = request.session.get('formula_prepare', {})
        session_data['import_experiment_code'] = experiment_code
        request.session['formula_prepare'] = session_data
        version_count = formulas.count()
        messages.success(request, f'已从实验单「{experiment_code}」（{version_count}个版本）加载 BOM 和测试项目数据，请确认后保存。')
        return redirect(reverse('formula_add'))


class LabFormulaListView(FormulaAccessMixin, ListView):
    """
    实验配方列表：
    - 准入：app_formula.view_labformula + 研发/管理员身份。
    - 隔离：仅限本部门配方。
    """
    permission_required = 'app_formula.view_labformula'
    model = LabFormula
    template_name = 'apps/app_formula/list.html'
    context_object_name = 'formulas'
    paginate_by = 20

    def get_queryset(self):
        # 1. 调用 Mixin 自动执行部门隔离过滤
        # bom_lines / 色粉条目 供成本计算使用（价格由 FormulaCostCalculator 批量装载，
        # 不比这里 prefetch 价格记录 —— 那会为了算一次成本把全部价格历史拉进内存）
        base_qs = super().get_queryset().select_related(
            'material_type', 'creator', 'process',
            'project__material', 'project_node__project__material'
        ).prefetch_related('bom_lines', 'color_powder_bom__entries')
        
        # 2. 动态指标排序逻辑 (保持原有功能)
        sort_params = self.request.GET.getlist('sort')
        metric_map = {
            'density': ('密度', 'val_density'),
            'ash': ('灰分', 'val_ash'),
            'melt_index': ('熔融', 'val_melt'),
            'tensile': ('拉伸强度', 'val_tensile'),
            'flex_strength': ('弯曲强度', 'val_flex_strength'),
            'flex_modulus': ('弯曲模量', 'val_flex_modulus'),
            'impact': ('冲击', 'val_impact'),
            'hdt': ('热变形', 'val_hdt'),
        }

        # 4. 动态 Annotate
        if sort_params:
            std = self.request.GET.get('std', 'ISO')
            for param in sort_params:
                clean_sort = param.lstrip('-')
                if clean_sort in metric_map:
                    keyword, field_name = metric_map[clean_sort]
                    base_qs = base_qs.annotate(**{
                        field_name: Subquery(
                            FormulaTestResult.objects.filter(
                                formula=OuterRef('pk'),
                                test_config__name__icontains=keyword,
                                test_config__standard__icontains=std,
                                production_order__isnull=True,
                            ).values('value')[:1],
                            output_field=DecimalField()
                        )
                    })

        self.filterset = LabFormulaFilter(self.request.GET, queryset=base_qs, request=self.request)
        return self.filterset.qs.order_by('-created_at') if not sort_params else self.filterset.qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # 性能优化：批量加载测试结果 (逻辑保持不变)
        current_std = self.request.GET.get('std', 'ISO')
        std_keywords = ['ASTM'] if current_std == 'ASTM' else ['ISO', 'GB', 'DIN', 'IEC']

        # 1. 获取当前页的所有配方 ID
        page_formulas = context['formulas'] # 这是一个 list 或 QuerySet
        formula_ids = [f.pk for f in page_formulas]
        
        std_query = Q()
        for k in std_keywords: std_query |= Q(test_config__standard__icontains=k)
        
        results = FormulaTestResult.objects.filter(
            formula_id__in=formula_ids,
            production_order__isnull=True,
        ).filter(
            std_query,
            test_config__name__regex=r'(密度|灰分|熔融|拉伸|弯曲|冲击|热变形)'
        ).select_related('test_config')
        
        data_map = {}
        for res in results:
            fid = res.formula_id
            if fid not in data_map: data_map[fid] = {}
            name = res.test_config.name
            if '密度' in name: data_map[fid]['val_density'] = res.value
            elif '灰分' in name: data_map[fid]['val_ash'] = res.value
            elif '熔融' in name: data_map[fid]['val_melt'] = res.value
            elif '拉伸' in name: data_map[fid]['val_tensile'] = res.value
            elif '弯曲强度' in name: data_map[fid]['val_flex_strength'] = res.value
            elif '弯曲模量' in name: data_map[fid]['val_flex_modulus'] = res.value
            elif '冲击' in name: data_map[fid]['val_impact'] = res.value
            elif '热变形' in name: data_map[fid]['val_hdt'] = res.value

        # 4. 将数据挂载到配方对象上
        for f in page_formulas:
            if f.pk in data_map:
                for key, val in data_map[f.pk].items(): setattr(f, key, val)

        from app_raw_material.models import PriceAvgConfig

        # 预热成本计算器：模板里 20 个 formula.unit_cost 共用一次价格装载
        # （不做的话每个配方各查一遍，20 × 2 次查询）
        from app_formula.services import FormulaCostCalculator
        FormulaCostCalculator.for_formulas(page_formulas)

        context.update({
            'cart_formula_ids': self.request.session.get('cart_formulas_v2', []),
            'filter': self.filterset,
            'current_std': current_std,
            'std_tabs': STD_TABS,
            'current_sort': self.request.GET.get('sort', ''),
            'avg_months': PriceAvgConfig.get().months,
        })
        return context


class LabFormulaDetailView(FormulaAccessMixin, DetailView):
    """配方详情：需有查看权限，且仅限本部门。"""
    permission_required = 'app_formula.view_labformula'
    model = LabFormula
    template_name = 'apps/app_formula/detail.html'
    context_object_name = 'formula'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_queryset(self):
        return super().get_queryset().select_related(
            'material_type', 'creator', 'process',
            'project', 'project__material',
            'project_node', 'project_node__project__material'
        ).prefetch_related(
            'bom_lines__raw_material__category',
            'bom_lines__raw_material__price_records',
            'test_results__test_config',
            'research_project', 'research_node'
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        sorted_results = self.object.test_results.filter(production_order__isnull=True).select_related('test_config', 'test_config__category').order_by(
            'test_config__category__order', 'test_config__order'
        )
        context['sorted_test_results'] = sorted_results

        from app_formula.services import FormulaCostCalculator
        from app_raw_material.models import Plant, PriceAvgConfig, RawMaterial

        # 一个计算器覆盖「走势图 + 各工厂成本」，共享同一份价格数据
        formula = self.object
        calculator = FormulaCostCalculator.for_formulas([formula])
        context['avg_months'] = PriceAvgConfig.get().months

        active_plants = list(Plant.objects.filter(is_active=True))
        chart = calculator.price_trend_chart(formula, active_plants)
        context['price_trend_series'] = chart['series']

        # 各工厂成本（仅纳入全部BOM材料都有价格的工厂）
        plant_costs = []
        for plant in active_plants:
            cost = calculator.predicted_cost(formula, plant)
            if cost is None:
                continue  # 该工厂缺少某原材料价格，跳过
            trend_data = chart['by_plant'].get(str(plant), [])
            plant_costs.append({
                'plant': plant,
                'predicted': cost,
                'avg': calculator.unit_cost(formula, plant),
                'has_trend': len(trend_data) >= 2,
            })
        context['plant_costs'] = plant_costs
        from common_utils.formatting import bom_lines_clipboard, smart_decimal
        bom_lines = ordered_bom_lines(formula)
        context['bom_lines'] = bom_lines
        context['stock_totals'] = RawMaterial.unrestricted_stock_totals(
            line.raw_material_id for line in bom_lines
        )
        context['bom_clipboard_text'] = bom_lines_clipboard(
            bom_lines, smart_decimal, group_mode=formula.is_group_mode,
        )

        return context


class LabFormulaCreateView(FormulaAccessMixin, CreateView):
    """创建配方：需有增加权限，且通常仅限研发。"""
    permission_required = 'app_formula.add_labformula'

    def _group_mode(self):
        if self.request.method == 'POST':
            return self.request.POST.get('edit_mode') == 'group'
        return self.request.GET.get('mode') == 'group'
    model = LabFormula
    form_class = LabFormulaForm
    template_name = 'apps/app_formula/form.html'

    def get(self, request, *args, **kwargs):
        """鉴权通过后，校验项目材料是否已关联"""
        session_data = request.session.get('formula_prepare', {})
        project_id = session_data.get('project_id')
        if project_id:
            from app_project.models import Project
            project = get_object_or_404(Project.objects.only('name', 'material'), pk=project_id)
            if not project.material:
                from django.contrib import messages
                from django.urls import reverse
                messages.error(request, f'项目"{project.name}"尚未关联成品材料，请先在项目详情中关联材料后再创建配方。')
                return redirect(reverse('project_detail', kwargs={'pk': project_id}))
        return super().get(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        session_data = self.request.session.get('formula_prepare', {})
        if session_data.get('project_id'):
            initial['project'] = session_data['project_id']
        if session_data.get('project_node_id'):
            initial['project_node'] = session_data['project_node_id']
        if session_data.get('name'):
            initial['name'] = session_data['name']
        if session_data.get('research_project_id'):
            initial['research_project'] = session_data['research_project_id']
        if session_data.get('research_node_id'):
            initial['research_node'] = session_data['research_node_id']

        # 根据项目关联的成品材料预填基材类型和颜色字段
        if session_data.get('project_id'):
            try:
                project = Project.objects.select_related('material').only(
                    'material__category_id',
                    'material__material_color_name',
                    'material__pantone_code',
                    'material__rgb_value',
                ).get(pk=session_data['project_id'])
                if project.material:
                    initial['material_type'] = initial.get('material_type') or project.material.category_id
                    initial['material_color_name'] = initial.get('material_color_name') or project.material.material_color_name
                    initial['pantone_code'] = initial.get('pantone_code') or project.material.pantone_code
                    initial['rgb_value'] = initial.get('rgb_value') or project.material.rgb_value
            except Project.DoesNotExist:
                pass

        # 从导入实验单预填充基础信息（取版本号最大的配方）
        import_experiment_code = session_data.get('import_experiment_code')
        if import_experiment_code:
            try:
                source = LabFormula.objects.filter(code=import_experiment_code).order_by('-version').only(
                    'name', 'material_type_id', 'process_id', 'description',
                    'material_color_name', 'pantone_code', 'rgb_value',
                ).first()
                if source:
                    # 基础信息：全量导入（不含关联信息）
                    initial['name'] = initial.get('name') or source.name
                    initial['material_type'] = initial.get('material_type') or source.material_type_id
                    initial['process'] = initial.get('process') or source.process_id
                    initial['description'] = initial.get('description') or source.description
                    initial['material_color_name'] = initial.get('material_color_name') or source.material_color_name
                    initial['pantone_code'] = initial.get('pantone_code') or source.pantone_code
                    initial['rgb_value'] = initial.get('rgb_value') or source.rgb_value
                    # 关联信息不导入：project / project_node / research_project / research_node 保持原样
            except LabFormula.DoesNotExist:
                pass

        return initial

    def _get_session_data(self):
        return self.request.session.get('formula_prepare', {})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增实验配方'
        context['group_mode'] = self._group_mode()
        context['show_import_button'] = True
        context['enable_multi_column'] = True
        # 新建页操作的是尚不存在的实验单，不可能被工单引用 → 无限制
        context['edit_policy'] = FormulaEditPolicy.unrestricted()
        context['search_picker'] = for_formula_import()
        context['process_profile_picker'] = for_process_profile()
        session_data = self._get_session_data()
        project_node_id = session_data.get('project_node_id')
        project_id = session_data.get('project_id')

        # 与中转页同一套项目可见性：同部门同工作组、协同/销售成员、组织负责人。
        # 工单那套「负责人或项目成员」会把同组同事的关联静默清掉。
        project = None
        project_denied = False
        if project_id:
            from app_project.mixins import ProjectAccessMixin
            from app_project.models import Project
            project = (
                Project.objects.select_related('manager')
                .prefetch_related('members', 'sales_members')
                .filter(pk=project_id)
                .first()
            )
            if project is not None:
                checker = ProjectAccessMixin()
                checker.request = self.request
                try:
                    checker.check_object_permission(project)
                except PermissionDenied:
                    project = None
                    project_denied = True

        # 获取项目节点阶段，用于控制 is_mature 勾选
        if project_node_id and project:
            try:
                from app_project.models import ProjectNode
                node = ProjectNode.objects.only('stage', 'round', 'project__name', 'project_id').get(
                    pk=project_node_id, project=project
                )
                context['project_node_stage'] = node.stage
                context['can_be_mature'] = node.can_be_mature
                context['project_node_display'] = str(node)
            except ProjectNode.DoesNotExist:
                context['project_node_stage'] = None
                context['project_node_display'] = None
        else:
            context['project_node_stage'] = None
            context['project_node_display'] = None
            # 清除失效的 session 数据
            if project_node_id and not project:
                session_data.pop('project_node_id', None)
                self.request.session['formula_prepare'] = session_data

        # 锁定显示：项目名
        if project:
            context['project_name'] = project.name
        else:
            context['project_name'] = None
            if project_id:
                session_data.pop('project_id', None)
                self.request.session['formula_prepare'] = session_data
                if project_denied:
                    messages.warning(
                        self.request,
                        '当前账号看不到该项目，项目关联已取消。',
                    )

        # 锁定显示：基础研究项目和节点
        research_project_id = session_data.get('research_project_id')
        research_node_id = session_data.get('research_node_id')
        research_project = None
        research_node = None
        if research_project_id:
            from app_basic_research.models import ResearchProject, ResearchProjectNode
            research_project = ResearchProject.objects.filter(pk=research_project_id).only('name').first()
            if research_project and research_node_id:
                research_node = (
                    ResearchProjectNode.objects.filter(pk=research_node_id, project_id=research_project.pk)
                    .select_related('stage').first()
                )
        context['research_project_name'] = research_project.name if research_project else None
        context['research_node_display'] = _research_node_display(research_node)
        if self.request.POST:
            context['bom_formset'] = FormulaBOMFormSet(self.request.POST, prefix='bom')
            context['test_formset'] = FormulaTestResultFormSet(self.request.POST, prefix='test')
        else:
            import_experiment_code = session_data.get('import_experiment_code')
            if import_experiment_code:
                try:
                    source_formulas = list(LabFormula.objects.filter(
                        code=import_experiment_code
                    ).prefetch_related(
                        'bom_lines__raw_material__category',
                        'test_results__test_config__category',
                    ).order_by('version'))
                    if not source_formulas:
                        raise LabFormula.DoesNotExist()

                    source_count = len(source_formulas)

                    if source_count > 1 and not self._group_mode():
                        # 多版本 → 多列模式：每个源版本一列，用户可调整各列百分比
                        from collections import OrderedDict

                        # 构建 BOM 并集 (按 raw_material_id + feeding_port 去重)
                        bom_union = OrderedDict()
                        bom_index_map = {}
                        for f in source_formulas:
                            for b in f.bom_lines.all():
                                key = (b.raw_material_id, b.feeding_port)
                                if key not in bom_union:
                                    bom_index_map[key] = len(bom_union)
                                    bom_union[key] = {
                                        'feeding_port': b.feeding_port,
                                        'weighing_scale': b.weighing_scale,
                                        'raw_material': b.raw_material,
                                        'is_tail': b.is_tail,
                                        'is_pre_mix': b.is_pre_mix,
                                        'pre_mix_order': b.pre_mix_order,
                                        'pre_mix_time': b.pre_mix_time,
                                        'percentage': Decimal('0'),
                                    }

                        # column 0 = 第一个源版本的 percentage
                        primary = source_formulas[0]
                        for b in primary.bom_lines.all():
                            key = (b.raw_material_id, b.feeding_port)
                            if key in bom_union:
                                bom_union[key]['percentage'] = b.percentage

                        FormulaBOMFormSet.extra = max(len(bom_union), 1)
                        context['bom_formset'] = FormulaBOMFormSet(prefix='bom', initial=list(bom_union.values()))
                        context['bom_index_map'] = bom_index_map

                        # 构建测试并集 (按 test_config_id 去重)
                        test_union = OrderedDict()
                        test_index_map = {}
                        for f in source_formulas:
                            for t in f.test_results.filter(production_order__isnull=True):
                                if t.test_config_id not in test_union:
                                    test_index_map[t.test_config_id] = len(test_union)
                                    test_union[t.test_config_id] = {
                                        'test_config': t.test_config,
                                        'test_date': t.test_date,
                                        'remark': t.remark,
                                    }
                        # column 0 = 第一个源版本的测试值
                        for t in primary.test_results.filter(production_order__isnull=True):
                            if t.test_config_id in test_union:
                                if t.test_config.data_type == 'NUMBER':
                                    test_union[t.test_config_id]['value'] = t.value
                                elif t.test_config.data_type == 'SELECT':
                                    test_union[t.test_config_id]['value_text'] = t.value_text
                                    test_union[t.test_config_id]['value_select'] = t.value_text
                                else:
                                    test_union[t.test_config_id]['value_text'] = t.value_text

                        FormulaTestResultFormSet.extra = max(len(test_union), 1)
                        context['test_formset'] = FormulaTestResultFormSet(prefix='test', initial=list(test_union.values()))
                        context['test_index_map'] = test_index_map

                        # 构建 variant_data (非 column 0 的百分比和测试数值)
                        variant_map = {}
                        for col_idx, f in enumerate(source_formulas):
                            if col_idx == 0:
                                continue
                            for b in f.bom_lines.all():
                                key = (b.raw_material_id, b.feeding_port)
                                if key in bom_index_map:
                                    idx = bom_index_map[key]
                                    variant_map[f'bom-{idx}-percentage_col{col_idx}'] = str(b.percentage)
                            for t in f.test_results.filter(production_order__isnull=True):
                                if t.test_config_id in test_index_map:
                                    idx = test_index_map[t.test_config_id]
                                    if t.test_config.data_type == 'NUMBER' and t.value is not None:
                                        variant_map[f'test-{idx}-value_col{col_idx}'] = str(t.value)
                                    elif t.value_text:
                                        variant_map[f'test-{idx}-value_text_col{col_idx}'] = t.value_text

                        context['variant_data'] = variant_map
                        context['enable_multi_column'] = True
                        context['num_columns'] = source_count
                        context['formula_columns'] = source_formulas
                        # 设置列标签（显示源版本号）
                        context['column_labels'] = [f'v{f.version}' for f in source_formulas]
                    else:
                        # 单列。组合物料一次只带一个版本，优先带已有替代组的那一版。
                        chosen = source_formulas[0]
                        if self._group_mode():
                            for candidate in reversed(source_formulas):
                                if any((line.alt_group or '').strip() for line in candidate.bom_lines.all()):
                                    chosen = candidate
                                    break
                        bom_initial = [{
                            'feeding_port': b.feeding_port, 'weighing_scale': b.weighing_scale,
                            'raw_material': b.raw_material, 'percentage': b.percentage,
                            'alt_group': b.alt_group, 'alt_strategy': b.alt_strategy,
                            'alt_priority': b.alt_priority, 'usage_percent': b.usage_percent,
                            'is_tail': b.is_tail, 'is_pre_mix': b.is_pre_mix,
                            'pre_mix_order': b.pre_mix_order, 'pre_mix_time': b.pre_mix_time,
                        } for b in chosen.bom_lines.all()]
                        FormulaBOMFormSet.extra = max(len(bom_initial), 1)
                        context['bom_formset'] = FormulaBOMFormSet(prefix='bom', initial=bom_initial)
                        test_initial = [{'test_config': r.test_config} for r in chosen.test_results.filter(production_order__isnull=True)]
                        FormulaTestResultFormSet.extra = max(len(test_initial), 1)
                        context['test_formset'] = FormulaTestResultFormSet(prefix='test', initial=test_initial)
                        context['num_columns'] = 1

                except LabFormula.DoesNotExist:
                    FormulaBOMFormSet.extra = 6
                    FormulaTestResultFormSet.extra = 9
                    context['bom_formset'] = FormulaBOMFormSet(prefix='bom', queryset=LabFormula.objects.none())
                    context['test_formset'] = FormulaTestResultFormSet(prefix='test', queryset=LabFormula.objects.none())
                    context['num_columns'] = 1
            else:
                FormulaBOMFormSet.extra = 6
                FormulaTestResultFormSet.extra = 9
                context['bom_formset'] = FormulaBOMFormSet(prefix='bom', queryset=LabFormula.objects.none())
                context['test_formset'] = FormulaTestResultFormSet(prefix='test', queryset=LabFormula.objects.none())
                context['num_columns'] = 1
        if self.request.POST:
            # 只有当没有导入多版本实验单时，才用 POST 中的 num_columns 覆盖
            if 'num_columns' not in context or context['num_columns'] == 1:
                context['num_columns'] = int(self.request.POST.get('num_columns', 1))
            if self._group_mode():
                context['num_columns'] = 1
                context['group_mode'] = True
            if 'variant_data' not in context:
                context['variant_data'] = {k: v for k, v in self.request.POST.items() if '_col' in k}
        else:
            # 只有在没有导入数据时，才将 num_columns 重置为 1
            if 'num_columns' not in context:
                context['num_columns'] = 1
        context['next_url'] = _return_url(self.request)
        context['bom_formset'].group_mode = self._group_mode()
        context['stock_totals'] = _stock_totals_for_forms(context['bom_formset'])
        return context

    @staticmethod
    def _column_has_data(col_idx, bom_rows, test_rows, post_data):
        """检查变体列 col_idx 是否有任何非空数据"""
        for row in bom_rows:
            pct = post_data.get(f"bom-{row['form_idx']}-percentage_col{col_idx}", '').strip()
            if pct:
                return True
        for row in test_rows:
            for suffix in ('value', 'value_text', 'value_select'):
                val = post_data.get(f"test-{row['form_idx']}-{suffix}_col{col_idx}", '').strip()
                if val:
                    return True
        return False

    def _create_formula_variants(self, form, bom_formset, test_formset):
        """多列批量创建配方，返回 created_formulas 列表"""
        num_columns = 1 if self._group_mode() else int(self.request.POST.get('num_columns', 1))
        project = form.cleaned_data.get('project')
        project_node = form.cleaned_data.get('project_node')

        bom_rows = []
        for i, bom_form in enumerate(bom_formset):
            if (not bom_form.cleaned_data) or bom_form.cleaned_data.get('DELETE'):
                continue
            bom_rows.append({
                'feeding_port': bom_form.cleaned_data['feeding_port'],
                'weighing_scale': bom_form.cleaned_data['weighing_scale'],
                'raw_material': bom_form.cleaned_data['raw_material'],
                'is_tail': bom_form.cleaned_data.get('is_tail', False),
                'is_pre_mix': bom_form.cleaned_data.get('is_pre_mix', False),
                'pre_mix_order': bom_form.cleaned_data.get('pre_mix_order', 0),
                'pre_mix_time': bom_form.cleaned_data.get('pre_mix_time', 0),
                'form_idx': i,
            })

        test_rows = []
        for j, test_form in enumerate(test_formset):
            if (not test_form.cleaned_data) or test_form.cleaned_data.get('DELETE'):
                continue
            test_rows.append({
                'test_config': test_form.cleaned_data['test_config'],
                'test_date': test_form.cleaned_data.get('test_date'),
                'remark': test_form.cleaned_data.get('remark', ''),
                'form_idx': j,
            })

        post_data = self.request.POST
        created = []
        # 生成批次共享实验单号
        from django.utils import timezone
        today_str = timezone.now().strftime('%Y%m%d')
        prefix = f"L{today_str}"
        last_formula = LabFormula.objects.filter(code__startswith=prefix).order_by('code').last()
        if last_formula:
            try:
                last_seq = int(last_formula.code.split('-')[-1])
                new_seq = last_seq + 1
            except (ValueError, IndexError):
                new_seq = 1
        else:
            new_seq = 1
        shared_code = f"{prefix}-{new_seq:02d}"
        with transaction.atomic():
            versions = list(range(1, num_columns + 1))

            for col_idx in range(num_columns):
                if col_idx > 0 and not self._column_has_data(col_idx, bom_rows, test_rows, post_data):
                    break

                formula = LabFormula(
                    name=form.cleaned_data['name'],
                    material_type=form.cleaned_data['material_type'],
                    process=form.cleaned_data.get('process'),
                    project=project,
                    project_node=project_node,
                    research_project=form.cleaned_data.get('research_project'),
                    research_node=form.cleaned_data.get('research_node'),
                    is_mature=form.cleaned_data.get('is_mature', False),
                    is_group_mode=self._group_mode(),
                    description=form.cleaned_data.get('description', ''),
                    material_color_name=form.cleaned_data.get('material_color_name', ''),
                    pantone_code=form.cleaned_data.get('pantone_code', ''),
                    rgb_value=form.cleaned_data.get('rgb_value', ''),
                    creator=self.request.user,
                    version=versions[col_idx],
                    code=shared_code,
                )
                formula.save()

                for row in bom_rows:
                    cleaned = bom_formset.forms[row['form_idx']].cleaned_data
                    if col_idx == 0:
                        percentage = cleaned['percentage']
                        alt = _alt_kwargs(cleaned)
                    else:
                        pct_str = post_data.get(f"bom-{row['form_idx']}-percentage_col{col_idx}", '')
                        try:
                            percentage = Decimal(pct_str) if pct_str else Decimal('0')
                        except (InvalidOperation, ValueError):
                            percentage = Decimal('0')
                        alt = _alt_kwargs({})
                    if percentage == 0:
                        continue
                    FormulaBOM.objects.create(
                        formula=formula,
                        feeding_port=row['feeding_port'],
                        weighing_scale=row['weighing_scale'],
                        raw_material=row['raw_material'],
                        percentage=percentage,
                        is_tail=row['is_tail'],
                        is_pre_mix=row['is_pre_mix'],
                        pre_mix_order=row['pre_mix_order'],
                        pre_mix_time=row['pre_mix_time'],
                        **alt,
                    )

                for row in test_rows:
                    test_config = row['test_config']
                    if col_idx == 0:
                        tf = test_formset.forms[row['form_idx']]
                        value = tf.cleaned_data.get('value')
                        value_text = tf.cleaned_data.get('value_text', '')
                        value_select = tf.cleaned_data.get('value_select', '')
                        if test_config.data_type == 'SELECT':
                            value_text = value_select or value_text
                    else:
                        val_str = post_data.get(f"test-{row['form_idx']}-value_col{col_idx}", '')
                        text_str = post_data.get(f"test-{row['form_idx']}-value_text_col{col_idx}", '')
                        select_str = post_data.get(f"test-{row['form_idx']}-value_select_col{col_idx}", '')
                        try:
                            value = Decimal(val_str) if val_str else None
                        except (InvalidOperation, ValueError):
                            value = None
                        if test_config.data_type == 'SELECT':
                            value_text = select_str or text_str
                        elif test_config.data_type == 'TEXT':
                            value_text = text_str
                        else:
                            value_text = ''
                    if value is not None or value_text:
                        FormulaTestResult.objects.create(
                            formula=formula,
                            test_config=test_config,
                            value=value,
                            value_text=value_text,
                            test_date=row['test_date'],
                            remark=row['remark'],
                        )

                created.append(formula)

        return created

    def form_invalid(self, form):
        messages.error(self.request, _build_formula_error_message(form))
        return super().form_invalid(form)

    def form_valid(self, form):
        context = self.get_context_data()
        bom_formset = context['bom_formset']
        test_formset = context['test_formset']
        if not (bom_formset.is_valid() and test_formset.is_valid()):
            messages.error(self.request, _build_formula_error_message(form, bom_formset, test_formset))
            return self.render_to_response(self.get_context_data(form=form))
        try:
            created = self._create_formula_variants(form, bom_formset, test_formset)
        except IntegrityError as e:
            messages.error(self.request, _build_integrity_error_message(e))
            return self.render_to_response(self.get_context_data(form=form))
        # 项目和节点只放在 session 里，页面上那两个字段又不提交。
        # 失败重绘还要靠它回填，成功落库之后再清。
        self.request.session.pop('formula_prepare', None)
        self.object = created[0]
        count = len(created)
        if count == 1:
            messages.success(self.request, "配方已创建")
        else:
            messages.success(self.request,
                f"已创建 {count} 个配方变体 (版本 {created[0].version} ~ {created[-1].version})")
        return redirect(self.get_success_url())

    def get_success_url(self):
        return _formula_after_save_url(self.object)


class LabFormulaUpdateView(FormulaAccessMixin, UpdateView):
    """编辑配方：需有修改权限，且仅限本部门。"""
    permission_required = 'app_formula.change_labformula'
    model = LabFormula
    form_class = LabFormulaForm
    template_name = 'apps/app_formula/form.html'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    # ── 实验单分组与编辑策略 ──

    _experiment_formulas_cache = None

    def experiment_formulas(self):
        """本实验单（同 code）下的全部配方版本，按版本号升序。

        单号取**数据库**中的值而非 ``self.object.code``：``form.is_valid()`` 会
        通过 ``construct_instance`` 就地改写 ``self.object``，被改写过的字段在
        ``form_valid`` 里读出来是脏的。用它分组会查不到任何版本，让分级判断
        静默退化成 L1（= 绕过全部锁定）。

        结果按请求缓存（视图实例每请求新建）。结构变更发生在策略判定之后，
        因此缓存不会被写坏。
        """
        if self._experiment_formulas_cache is None:
            pk = self.object.pk
            code = LabFormula.objects.filter(pk=pk).values_list('code', flat=True).first()
            self._experiment_formulas_cache = list(
                LabFormula.objects.filter(code=code)
                .prefetch_related(
                    'bom_lines__raw_material__category',
                    'test_results__test_config__category',
                )
                .order_by('version')
            )
        return self._experiment_formulas_cache

    def edit_policy(self):
        """当前实验单的编辑分级（L1/L2/L3），由关联工单状态推导。见 FormulaEditPolicy。"""
        return FormulaEditPolicy.resolve(self.experiment_formulas())

    def submitted_column_ids(self):
        """读取客户端提交的「列顺序 → 版本标识」列表（空串 = 尚未保存的新列）。

        旧页面兼容：旧版编辑页用 ``formula_ids`` 提交它渲染出来的那几列。它从不
        增删版本，所以这份列表精确等于页面上实际显示的列 —— 不能用"本实验单现有
        的全部版本"去顶替，否则页面渲染时还不存在的版本会被按空列处理、
        静默清掉它已有的 BOM 与测试数据。
        """
        return (self.request.POST.getlist('column_formula_ids')
                or self.request.POST.getlist('formula_ids'))

    def _group_mode(self):
        """保存之后模式就定了。地址栏和 POST 都不能再改。"""
        return bool(self.object.is_group_mode)

    def _experiment_has_group(self):
        for formula in self.experiment_formulas():
            for line in formula.bom_lines.all():
                if (line.alt_group or '').strip():
                    return True
        return False

    def _fill_group_formsets(self, context):
        """一次只编辑当前版本。表单集挂在这一版上，不再做跨版本并集。"""
        has_bom = self.object.bom_lines.exists()
        has_tests = self.object.test_results.filter(production_order__isnull=True).exists()
        # extra 是类属性。并排模式会把它改大，这里必须先收回来，否则会多出空行。
        FormulaBOMFormSet.extra = 0 if has_bom else 1
        FormulaTestResultFormSet.extra = 0 if has_tests else 1
        if self.request.POST:
            context['bom_formset'] = FormulaBOMFormSet(
                self.request.POST, instance=self.object, prefix='bom')
            context['test_formset'] = FormulaTestResultFormSet(
                self.request.POST, instance=self.object, prefix='test')
        else:
            context['bom_formset'] = FormulaBOMFormSet(instance=self.object, prefix='bom')
            context['test_formset'] = FormulaTestResultFormSet(instance=self.object, prefix='test')
        context['group_mode'] = True
        context['group_locked'] = self._experiment_has_group()
        context['formula_versions'] = self.experiment_formulas()
        context['enable_multi_column'] = False
        context['batch_edit_mode'] = False
        context['num_columns'] = 1
        context['column_ids'] = [self.object.pk]
        context['formula_columns'] = [self.object]

    def formulas_for_columns(self, column_ids):
        """把列标识还原成配方对象列表，顺序与列一致；新增列用 None 占位。"""
        def _as_pk(value):
            return int(value) if value and value.isdigit() else None

        pks = [pk for pk in map(_as_pk, column_ids) if pk]
        by_pk = {f.pk: f for f in LabFormula.objects.filter(pk__in=pks)}
        return [by_pk.get(_as_pk(value)) for value in column_ids]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        policy = self.edit_policy()
        context['edit_policy'] = policy
        context['page_title'] = '编辑实验配方'
        # 导入会重写 BOM 与测试项目，L3 下必须一并封禁
        context['show_import_button'] = policy['can_edit_content']
        context['search_picker'] = for_formula_import()
        if policy['can_edit_content']:
            context['process_profile_picker'] = for_process_profile()
        context['project_node_stage'] = self.object.project_node.stage if self.object.project_node else None
        context['can_be_mature'] = self.object.project_node.can_be_mature if self.object.project_node else True
        context['project_name'] = self.object.project.name if self.object.project else None
        context['project_node_display'] = str(self.object.project_node) if self.object.project_node else None
        context['research_project_name'] = (
            self.object.research_project.name if self.object.research_project_id else None
        )
        context['research_node_display'] = (
            _research_node_display(self.object.research_node) if self.object.research_node_id else None
        )
        context['formula_process_url'] = formula_process_url(self.object)
        context['group_mode'] = self._group_mode()
        context['group_locked'] = self._experiment_has_group()
        context['formula_versions'] = self.experiment_formulas()

        if context['group_mode']:
            self._fill_group_formsets(context)
            if not policy['can_edit_content']:
                self._lock_readonly_forms(context)
            context['next_url'] = _return_url(self.request)
            context['stock_totals'] = _stock_totals_for_forms(context['bom_formset'])
            return context

        # 每个配方版本一列。单版本实验单同样走这条路径 —— 否则编辑页加不出新版本。
        # 下面的 else 分支是防御性兜底：self.object 自身必然是一个版本，
        # all_formulas 不会为空，正常走不到那里。
        if not self.request.POST:
            all_formulas = self.experiment_formulas()
            if all_formulas:
                context['enable_multi_column'] = True
                context['batch_edit_mode'] = True
                context['num_columns'] = len(all_formulas)
                context['formula_columns'] = all_formulas
                # 列顺序 → 版本标识（模板渲染成隐藏域，提交时按同一顺序回传）
                context['column_ids'] = [f.pk for f in all_formulas]

                # 构建 BOM 并集 (按 raw_material_id + feeding_port 去重)
                from collections import OrderedDict
                bom_union = OrderedDict()
                bom_index_map = {}
                for f in all_formulas:
                    for b in f.bom_lines.all():
                        key = (b.raw_material_id, b.feeding_port)
                        if key not in bom_union:
                            bom_index_map[key] = len(bom_union)
                            bom_union[key] = {
                                'feeding_port': b.feeding_port,
                                'weighing_scale': b.weighing_scale,
                                'raw_material': b.raw_material,
                                'is_tail': b.is_tail,
                                'is_pre_mix': b.is_pre_mix,
                                'pre_mix_order': b.pre_mix_order,
                                'pre_mix_time': b.pre_mix_time,
                                'percentage': Decimal('0'),
                            }

                # column 0 用主配方的实际 percentage
                primary = all_formulas[0]
                for b in primary.bom_lines.all():
                    key = (b.raw_material_id, b.feeding_port)
                    if key in bom_union:
                        bom_union[key]['percentage'] = b.percentage

                FormulaBOMFormSet.extra = max(len(bom_union), 1)
                context['bom_formset'] = FormulaBOMFormSet(prefix='bom', initial=list(bom_union.values()))
                context['bom_index_map'] = bom_index_map

                # 构建测试并集 (按 test_config_id 去重)
                test_union = OrderedDict()
                test_index_map = {}
                for f in all_formulas:
                    for t in f.test_results.filter(production_order__isnull=True):
                        if t.test_config_id not in test_union:
                            test_index_map[t.test_config_id] = len(test_union)
                            test_union[t.test_config_id] = {
                                'test_config': t.test_config,
                                'test_date': t.test_date,
                                'remark': t.remark,
                            }

                # column 0 用主配方的实际测试值
                for t in primary.test_results.filter(production_order__isnull=True):
                    if t.test_config_id in test_union:
                        if t.test_config.data_type == 'NUMBER':
                            test_union[t.test_config_id]['value'] = t.value
                        elif t.test_config.data_type == 'SELECT':
                            test_union[t.test_config_id]['value_text'] = t.value_text
                            test_union[t.test_config_id]['value_select'] = t.value_text
                        else:
                            test_union[t.test_config_id]['value_text'] = t.value_text

                FormulaTestResultFormSet.extra = max(len(test_union), 1)
                context['test_formset'] = FormulaTestResultFormSet(prefix='test', initial=list(test_union.values()))
                context['test_index_map'] = test_index_map

                # 构建 variant_data (非 column 0 的百分比和测试数值)
                variant_map = {}
                for col_idx, f in enumerate(all_formulas):
                    if col_idx == 0:
                        continue
                    for b in f.bom_lines.all():
                        key = (b.raw_material_id, b.feeding_port)
                        if key in bom_index_map:
                            idx = bom_index_map[key]
                            variant_map[f"bom-{idx}-percentage_col{col_idx}"] = str(b.percentage)
                    for t in f.test_results.filter(production_order__isnull=True):
                        if t.test_config_id in test_index_map:
                            idx = test_index_map[t.test_config_id]
                            if t.test_config.data_type == 'NUMBER' and t.value is not None:
                                variant_map[f"test-{idx}-value_col{col_idx}"] = str(t.value)
                            elif t.value_text:
                                variant_map[f"test-{idx}-value_text_col{col_idx}"] = t.value_text

                context['variant_data'] = variant_map
            else:
                # 防御性兜底：self.object 自身必然是一个版本，experiment_formulas()
                # 不会为空。真走到这里说明数据异常（例如单号为空），
                # 给一套空表单集让页面能渲染出来，而不是 500。
                FormulaBOMFormSet.extra = 1
                FormulaTestResultFormSet.extra = 1
                context['enable_multi_column'] = False
                context['num_columns'] = 1
                context['column_ids'] = []
                context['formula_columns'] = []
                context['bom_formset'] = FormulaBOMFormSet(
                    prefix='bom', queryset=FormulaBOM.objects.none())
                context['test_formset'] = FormulaTestResultFormSet(
                    prefix='test', queryset=FormulaTestResult.objects.none())
        else:
            # POST 回显（校验失败重渲染）：按提交的列标识逐位还原，
            # 保序、且保留尚未保存的新列 —— 否则用户刚填的新列会凭空消失。
            # 完全拿不到列标识时只影响**渲染**（按库中现状画出来），
            # 写入路径仍会拒绝这种请求（见 _update_formula_variants 的空列表检查）。
            column_ids = (self.submitted_column_ids()
                          or [str(f.pk) for f in self.experiment_formulas()])
            context['enable_multi_column'] = True
            context['batch_edit_mode'] = True
            context['num_columns'] = len(column_ids)
            context['column_ids'] = column_ids
            context['bom_formset'] = FormulaBOMFormSet(self.request.POST, prefix='bom')
            context['test_formset'] = FormulaTestResultFormSet(self.request.POST, prefix='test')
            context['variant_data'] = {k: v for k, v in self.request.POST.items() if '_col' in k}
            context['formula_columns'] = self.formulas_for_columns(column_ids)

        if not policy['can_edit_content']:
            self._lock_readonly_forms(context)

        context['next_url'] = _return_url(self.request)
        context['stock_totals'] = _stock_totals_for_forms(context['bom_formset'])
        return context

    @staticmethod
    def _lock_readonly_forms(context):
        """L3 只读：把主表单与两个表单集的所有字段设为 disabled。

        Django 的 ``BoundField`` 会据此输出 ``disabled`` 属性；表单集同时关掉
        ``can_delete``，模板里的删除按钮随之消失。前端只负责展示，
        真正的拦截在 ``form_valid`` 的 L3 短路与 ``_update_formula_variants`` 的结构守卫。
        """
        forms = [context.get('form')]
        for formset in (context.get('bom_formset'), context.get('test_formset')):
            if formset is None:
                continue
            formset.can_delete = False
            forms.extend(formset.forms)
        for form in forms:
            if form is None:
                continue
            for field in form.fields.values():
                field.disabled = True

    def _update_formula_variants(self, form, bom_formset, test_formset):
        """批量更新：共享字段来自 column 0，variant 数据来自各列。

        一列 = 一个配方版本。列标识为空表示新增版本；库中存在但未提交的版本会被
        删除；发生增删后按列顺序重排版本号。列数**只认提交的列标识个数**，
        不再用 POST 里的 num_columns —— 两者不一致时按 num_columns 重建列会
        静默清空对应版本的数据。
        """
        column_ids = self.submitted_column_ids()
        post_data = self.request.POST
        policy = self.edit_policy()

        if self._experiment_has_group():
            raise FormulaVersionError('这个实验单已经有替代组，请切换到组合物料模式再保存。')

        if not column_ids:
            raise FormulaVersionError('没有收到任何配方版本列，请刷新页面后重试。')

        def _as_pk(value):
            return int(value) if value and value.isdigit() else None

        submitted_pks = [pk for pk in map(_as_pk, column_ids) if pk]
        pending_pks = set(submitted_pks)
        if len(submitted_pks) != len(pending_pks):
            raise FormulaVersionError('同一个配方版本被放进了多个列，请刷新页面后重试。')

        existing = self.experiment_formulas()
        existing_ids = {f.pk for f in existing}
        if pending_pks - existing_ids:
            raise FormulaVersionError('提交的数据包含不属于本实验单的配方版本，已拒绝。')

        has_new_column = any(_as_pk(value) is None for value in column_ids)
        structural_change = has_new_column or pending_pks != existing_ids

        # 版本结构冻结（L2）：提交的版本集合必须与库中完全一致。
        # 前端在 L2 不渲染增删按钮，但请求可以手搓 —— 服务端必须自己拦。
        # （L3 已在 form_valid 里整体短路，走不到这里。）
        if structural_change and not policy['can_manage_versions']:
            raise FormulaVersionError(
                f'该实验单已被工单 {"、".join(policy["blocking_order_codes"])} 引用且已提交审批，'
                '版本结构已冻结，不能增删配方版本。'
            )

        # pk 来自客户端 POST，不可信 —— 逐个补一次编辑权限校验
        for formula in existing:
            self.check_edit_permission(formula)

        bom_rows = []
        for i, bf in enumerate(bom_formset):
            if (not bf.cleaned_data) or bf.cleaned_data.get('DELETE'):
                continue
            bom_rows.append({
                'feeding_port': bf.cleaned_data['feeding_port'],
                'weighing_scale': bf.cleaned_data['weighing_scale'],
                'raw_material': bf.cleaned_data['raw_material'],
                'is_tail': bf.cleaned_data.get('is_tail', False),
                'is_pre_mix': bf.cleaned_data.get('is_pre_mix', False),
                'pre_mix_order': bf.cleaned_data.get('pre_mix_order', 0),
                'pre_mix_time': bf.cleaned_data.get('pre_mix_time', 0),
                'form_idx': i,
            })

        test_rows = []
        for j, tf in enumerate(test_formset):
            if (not tf.cleaned_data) or tf.cleaned_data.get('DELETE'):
                continue
            test_rows.append({
                'test_config': tf.cleaned_data['test_config'],
                'test_date': tf.cleaned_data.get('test_date'),
                'remark': tf.cleaned_data.get('remark', ''),
                'form_idx': j,
            })

        updated = []
        formula_map = {f.pk: f for f in existing}
        experiment_code = existing[0].code

        with transaction.atomic():
            # 1. 结构变更 → 建立于旧版本结构上的草稿工单整体作废（级联清干净引用路径）。
            #    这一步必须早于删版本，否则会撞上工单侧的 PROTECT 外键。
            if structural_change:
                removed_orders = FormulaEditPolicy.delete_removable_orders(existing)
                if removed_orders:
                    messages.warning(
                        self.request,
                        f'版本结构已变更，以下关联的草稿工单已一并删除，请按新结构重新建单：'
                        f'{"、".join(removed_orders)}'
                    )

            # 2. 删除未提交的版本
            for formula in existing:
                if formula.pk not in pending_pks:
                    formula.delete()

            for col_idx, column_id in enumerate(column_ids):
                pk = _as_pk(column_id)
                if pk is None:
                    formula = LabFormula(
                        code=experiment_code,
                        creator=self.request.user,
                        # 临时高位版本号，收尾时由 renumber() 统一重排
                        version=FormulaEditPolicy.staging_version(col_idx),
                        # 项目/节点不在下面那份共享字段赋值里（已有版本从
                        # formula_map 取实例、原值还在，新增版本是新建对象），
                        # 漏掉会让新版本成为无项目的孤儿，从项目的配方过程页消失。
                        # 取表单的初始值 —— 编辑页上这两个字段是 disabled，
                        # cleaned_data 即当前实验单的关联；**不要读 session**，
                        # 那里可能残留着上一次「新增配方」留下的别的项目。
                        project=form.cleaned_data.get('project'),
                        project_node=form.cleaned_data.get('project_node'),
                        research_project=form.cleaned_data.get('research_project'),
                        research_node=form.cleaned_data.get('research_node'),
                        is_group_mode=existing[0].is_group_mode,
                    )
                else:
                    formula = formula_map[pk]

                formula.name = form.cleaned_data['name']
                formula.material_type = form.cleaned_data['material_type']
                formula.process = form.cleaned_data.get('process')
                formula.is_mature = form.cleaned_data.get('is_mature', False)
                formula.description = form.cleaned_data.get('description', '')
                formula.material_color_name = form.cleaned_data.get('material_color_name', '')
                formula.pantone_code = form.cleaned_data.get('pantone_code', '')
                formula.rgb_value = form.cleaned_data.get('rgb_value', '')
                formula.save()

                # 从 Attachment 表获取旧测试报告
                from django.contrib.contenttypes.models import ContentType
                from app_attachment.models import Attachment
                ct = ContentType.objects.get_for_model(FormulaTestResult)
                old_reports = {}
                for t in formula.test_results.filter(production_order__isnull=True):
                    att = Attachment.objects.filter(
                        content_type=ct, object_id=t.pk,
                        category='REPORT', is_deleted=False,
                    ).first()
                    if att:
                        old_reports[t.test_config_id] = att.file
                formula.bom_lines.all().delete()
                formula.test_results.filter(production_order__isnull=True).delete()

                for row in bom_rows:
                    if col_idx == 0:
                        pct = bom_formset.forms[row['form_idx']].cleaned_data['percentage']
                    else:
                        pct_str = post_data.get(f"bom-{row['form_idx']}-percentage_col{col_idx}", '')
                        try:
                            pct = Decimal(pct_str) if pct_str else Decimal('0')
                        except InvalidOperation:
                            pct = Decimal('0')
                    if pct == 0:
                        continue
                    FormulaBOM.objects.create(
                        formula=formula,
                        feeding_port=row['feeding_port'],
                        weighing_scale=row['weighing_scale'],
                        raw_material=row['raw_material'],
                        percentage=pct,
                        is_tail=row['is_tail'],
                        is_pre_mix=row['is_pre_mix'],
                        pre_mix_order=row['pre_mix_order'],
                        pre_mix_time=row['pre_mix_time'],
                    )

                for row in test_rows:
                    tc = row['test_config']
                    if col_idx == 0:
                        tf = test_formset.forms[row['form_idx']]
                        value = tf.cleaned_data.get('value')
                        value_text = tf.cleaned_data.get('value_text', '')
                        value_select = tf.cleaned_data.get('value_select', '')
                        if tc.data_type == 'SELECT':
                            value_text = value_select or value_text
                    else:
                        val_str = post_data.get(f"test-{row['form_idx']}-value_col{col_idx}", '')
                        text_str = post_data.get(f"test-{row['form_idx']}-value_text_col{col_idx}", '')
                        select_str = post_data.get(f"test-{row['form_idx']}-value_select_col{col_idx}", '')
                        try:
                            value = Decimal(val_str) if val_str else None
                        except InvalidOperation:
                            value = None
                        if tc.data_type == 'SELECT':
                            value_text = select_str or text_str
                        elif tc.data_type == 'TEXT':
                            value_text = text_str
                        else:
                            value_text = ''
                    if value is not None or value_text:
                        new_result = FormulaTestResult.objects.create(
                            formula=formula,
                            test_config=tc,
                            value=value,
                            value_text=value_text,
                            test_date=row['test_date'],
                            remark=row['remark'],
                        )
                        # 复制旧的测试报告附件到新记录
                        if tc.pk in old_reports:
                            Attachment.objects.create(
                                content_type=ct, object_id=new_result.pk,
                                category='REPORT', file=old_reports[tc.pk],
                                display_name=f'测试报告_{new_result.pk}',
                            )

                updated.append(formula)

            # 3. 收尾：按列顺序把版本号重排为连续的 1..N
            FormulaEditPolicy.renumber(updated)

        return updated

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if request.POST.get('add_empty_version'):
            messages.error(request, '组合物料模式不能新增版本。')
            return redirect(request.get_full_path())
        return super().post(request, *args, **kwargs)

    def _update_group_version(self, form, bom_formset, test_formset):
        """共享表头写到每个版本。BOM 和手动测试只重写当前这一版。"""
        existing = self.experiment_formulas()
        for formula in existing:
            self.check_edit_permission(formula)
        cleaned = form.cleaned_data
        target = next(formula for formula in existing if formula.pk == self.object.pk)

        from django.contrib.contenttypes.models import ContentType
        from app_attachment.models import Attachment
        ct = ContentType.objects.get_for_model(FormulaTestResult)
        old_reports = {}
        for result in target.test_results.filter(production_order__isnull=True):
            attachment = Attachment.objects.filter(
                content_type=ct, object_id=result.pk,
                category='REPORT', is_deleted=False,
            ).first()
            if attachment:
                old_reports[result.test_config_id] = attachment.file

        with transaction.atomic():
            for formula in existing:
                formula.name = cleaned['name']
                formula.material_type = cleaned['material_type']
                formula.process = cleaned.get('process')
                formula.is_mature = cleaned.get('is_mature', False)
                formula.description = cleaned.get('description', '')
                formula.material_color_name = cleaned.get('material_color_name', '')
                formula.pantone_code = cleaned.get('pantone_code', '')
                formula.rgb_value = cleaned.get('rgb_value', '')
                formula.research_project = cleaned.get('research_project')
                formula.research_node = cleaned.get('research_node')
                formula.save()

            target.bom_lines.all().delete()
            target.test_results.filter(production_order__isnull=True).delete()
            for bom_form in bom_formset:
                if not bom_form.cleaned_data or bom_form.cleaned_data.get('DELETE'):
                    continue
                percentage = bom_form.cleaned_data.get('percentage') or Decimal('0')
                if percentage == 0:
                    continue
                FormulaBOM.objects.create(
                    formula=target,
                    feeding_port=bom_form.cleaned_data['feeding_port'],
                    weighing_scale=bom_form.cleaned_data['weighing_scale'],
                    raw_material=bom_form.cleaned_data['raw_material'],
                    percentage=percentage,
                    is_tail=bom_form.cleaned_data.get('is_tail', False),
                    is_pre_mix=bom_form.cleaned_data.get('is_pre_mix', False),
                    pre_mix_order=bom_form.cleaned_data.get('pre_mix_order') or 0,
                    pre_mix_time=bom_form.cleaned_data.get('pre_mix_time') or 0,
                    **_alt_kwargs(bom_form.cleaned_data),
                )
            for test_form in test_formset:
                if not test_form.cleaned_data or test_form.cleaned_data.get('DELETE'):
                    continue
                test_config = test_form.cleaned_data.get('test_config')
                if not test_config:
                    continue
                value = test_form.cleaned_data.get('value')
                value_text = test_form.cleaned_data.get('value_text', '')
                if test_config.data_type == 'SELECT':
                    value_text = test_form.cleaned_data.get('value_select') or value_text
                if value is None and not value_text:
                    continue
                new_result = FormulaTestResult.objects.create(
                    formula=target,
                    test_config=test_config,
                    value=value,
                    value_text=value_text,
                    test_date=test_form.cleaned_data.get('test_date'),
                    remark=test_form.cleaned_data.get('remark', ''),
                )
                if test_config.pk in old_reports:
                    Attachment.objects.create(
                        content_type=ct, object_id=new_result.pk,
                        category='REPORT', file=old_reports[test_config.pk],
                        display_name=f'测试报告_{new_result.pk}',
                    )
        self.object = target

    def form_invalid(self, form):
        messages.error(self.request, _build_formula_error_message(form))
        return super().form_invalid(form)

    def form_valid(self, form):
        self.check_edit_permission(self.object)

        # L3（已投产）整页拒绝写入，必须在此短路：
        # 编辑页在 L3 是只读的，变体列的百分比不会随表单提交，
        # 若继续走"整体删除 + 重建"，会把各变体 BOM 全部读成 0 并覆盖掉。
        policy = self.edit_policy()
        if policy['tier'] == FormulaEditPolicy.TIER_L3:
            messages.error(
                self.request,
                f'该实验单已投产（工单 {"、".join(policy["blocking_order_codes"])}），'
                '已整体锁定，不可编辑。如需补录测试数据，请使用配方过程页的「均值回写」。'
            )
            return redirect(self.request.get_full_path())

        context = self.get_context_data()
        bom_formset = context['bom_formset']
        test_formset = context['test_formset']
        if not (bom_formset.is_valid() and test_formset.is_valid()):
            messages.error(self.request, _build_formula_error_message(form, bom_formset, test_formset))
            return self.render_to_response(self.get_context_data(form=form))

        try:
            if self._group_mode():
                self._update_group_version(form, bom_formset, test_formset)
                messages.success(self.request, f"已保存配方 v{self.object.version}")
            else:
                # 编辑页的并排路径：所有版本统一按列处理（含单版本实验单）。
                # 旧版「单配方」分支已删除 —— 它靠 form.save() 落库，而模板从不提交
                # code 字段，会把实验单号清空触发放 LabFormula.save() 的单号重生成，
                # 导致配方脱离原实验单的版本分组。
                updated = self._update_formula_variants(form, bom_formset, test_formset)
                self.object = updated[0]
                messages.success(self.request, f"已更新 {len(updated)} 个配方")
        except FormulaVersionError as e:
            messages.error(self.request, str(e))
            return self.render_to_response(self.get_context_data(form=form))
        except IntegrityError as e:
            messages.error(self.request, _build_integrity_error_message(e))
            return self.render_to_response(self.get_context_data(form=form))

        return redirect(self.get_success_url())

    def get_success_url(self):
        return _formula_after_save_url(self.object)




class FormulaImportFromView(FormulaAccessMixin, View):
    """从指定实验单导入（合并所有版本）到目标实验单的所有配方版本：基础信息 + BOM 明细(合并去重) + 测试项目(仅配置，不含结果)；关联信息/测试结果不导入"""
    permission_required = 'app_formula.change_labformula'

    def post(self, request, pk):
        target = get_object_or_404(LabFormula, pk=pk)
        self.check_object_permission(target)

        # 导入会重建 BOM 明细与测试项目，属于"内容编辑"，L3（已投产）下必须一并封禁
        policy = FormulaEditPolicy.resolve(LabFormula.objects.filter(code=target.code))
        if policy['tier'] == FormulaEditPolicy.TIER_L3:
            messages.error(
                request,
                f'实验单「{target.code}」已投产（工单 {"、".join(policy["blocking_order_codes"])}），'
                '不可再导入数据。'
            )
            return redirect(reverse('formula_edit', kwargs={'pk': pk}))

        experiment_code = request.POST.get('experiment_code')
        if not experiment_code:
            messages.error(request, '请选择要导入的实验单')
            return redirect(reverse('formula_edit', kwargs={'pk': pk}))

        # 源：被选中的实验单下所有版本
        source_formulas = list(
            LabFormula.objects.filter(code=experiment_code)
            .prefetch_related('bom_lines', 'test_results')
            .order_by('version')
        )
        if not source_formulas:
            messages.error(request, f'实验单「{experiment_code}」不存在')
            return redirect(reverse('formula_edit', kwargs={'pk': pk}))
        for f in source_formulas:
            self.check_object_permission(f)

        # 目标：与当前编辑配方同 code 的所有版本（批量编辑模式下的兄弟配方）
        targets = list(LabFormula.objects.filter(code=target.code).order_by('version'))
        for t in targets:
            self.check_object_permission(t)
            self.check_edit_permission(t)

        # 取源实验单中版本号最大的配方作为基础信息模板
        source = max(source_formulas, key=lambda f: f.version)

        # BOM 明细合并去重（所有源版本合并，按 key 去重，percentage 取均值）
        bom_merged = {}  # key: (feeding_port, weighing_scale, raw_material_id)
        for f in source_formulas:
            for bom in f.bom_lines.all():
                key = (bom.feeding_port, bom.weighing_scale, bom.raw_material_id)
                if key in bom_merged:
                    existing = bom_merged[key]
                    existing['percentage_sum'] += bom.percentage
                    existing['count'] += 1
                    if (bom.alt_group or '').strip():
                        existing['alt_group'] = bom.alt_group
                        existing['alt_strategy'] = bom.alt_strategy
                        existing['alt_priority'] = bom.alt_priority
                        existing['usage_percent'] = bom.usage_percent
                else:
                    bom_merged[key] = {
                        'feeding_port': bom.feeding_port,
                        'weighing_scale': bom.weighing_scale,
                        'raw_material': bom.raw_material,
                        'percentage_sum': bom.percentage,
                        'count': 1,
                        'is_tail': bom.is_tail,
                        'is_pre_mix': bom.is_pre_mix,
                        'pre_mix_order': bom.pre_mix_order,
                        'pre_mix_time': bom.pre_mix_time,
                        'alt_group': bom.alt_group,
                        'alt_strategy': bom.alt_strategy,
                        'alt_priority': bom.alt_priority,
                        'usage_percent': bom.usage_percent,
                    }

        # 测试项目合并去重（所有源版本按 test_config 去重）
        seen_test_configs = set()
        test_configs = []
        for f in source_formulas:
            for test in f.test_results.filter(production_order__isnull=True):
                if test.test_config_id not in seen_test_configs:
                    seen_test_configs.add(test.test_config_id)
                    test_configs.append(test.test_config)

        total_bom = 0
        total_tests = 0
        target_count = 0

        with transaction.atomic():
            for target_formula in targets:
                # 基础信息全量导入（不含关联信息，取源最新版本）
                target_formula.name = source.name
                target_formula.material_type = source.material_type
                target_formula.process = source.process
                target_formula.description = source.description
                target_formula.material_color_name = source.material_color_name
                target_formula.pantone_code = source.pantone_code
                target_formula.rgb_value = source.rgb_value
                target_formula.save(update_fields=[
                    'name', 'material_type', 'process', 'description',
                    'material_color_name', 'pantone_code', 'rgb_value',
                ])

                # 清除旧 BOM 和旧测试项目（手动录入部分），再导入新数据
                target_formula.bom_lines.all().delete()
                target_formula.test_results.filter(production_order__isnull=True).delete()

                for data in bom_merged.values():
                    avg_pct = data['percentage_sum'] / data['count']
                    FormulaBOM.objects.create(
                        formula=target_formula,
                        feeding_port=data['feeding_port'],
                        weighing_scale=data['weighing_scale'],
                        raw_material=data['raw_material'],
                        percentage=avg_pct,
                        is_tail=data['is_tail'],
                        is_pre_mix=data['is_pre_mix'],
                        pre_mix_order=data['pre_mix_order'],
                        pre_mix_time=data['pre_mix_time'],
                        alt_group=data.get('alt_group') or '',
                        alt_strategy=data.get('alt_strategy') or '',
                        alt_priority=data.get('alt_priority'),
                        usage_percent=data.get('usage_percent'),
                    )

                for tc in test_configs:
                    FormulaTestResult.objects.create(
                        formula=target_formula,
                        test_config=tc,
                    )

                total_bom += len(bom_merged)
                total_tests += len(test_configs)
                target_count += 1

        source_version_count = len(source_formulas)
        messages.success(
            request,
            f'已从实验单「{experiment_code}」（{source_version_count}个版本）'
            f'导入到 {target_count} 个目标配方（{target.code}），'
            f'共 {len(bom_merged)} 项 BOM（去重后）、{len(test_configs)} 个测试项目'
        )
        return redirect(reverse('formula_edit', kwargs={'pk': pk}))
