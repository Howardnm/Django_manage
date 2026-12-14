import logging

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, UpdateView, DetailView
from django.http import HttpResponse

from app_basic_research.forms import ResearchProjectForm, ResearchProjectNodeUpdateForm
from app_basic_research.models import (
    ResearchCategory, ResearchProject, ResearchProjectNode,
)
from app_basic_research.utils.filters import ResearchProjectFilter
from app_basic_research.mixins import BasicResearchAccessMixin
from common_utils.constants import STD_TABS

logger = logging.getLogger(__name__)


def _edit_denied_refresh(view, project):
    """非数据所有者：留下 message 并刷新详情页。

    不能把 PermissionDenied 抛回 mixin —— dispatch() 会转成 403 JSON，
    HTMX 吞掉后前端没有任何提示。返回 204 + HX-Refresh 让详情页刷新并显示 message。
    模式与 app_project/views/ProjectNode.py 的同名 helper 一致。
    """
    try:
        view.check_edit_permission(project)
    except PermissionDenied as exc:
        messages.error(view.request, str(exc))
        return HttpResponse(status=204, headers={'HX-Refresh': 'true'})
    return None


# ==========================================
# 1. 预研项目列表
# ==========================================
class ResearchProjectListView(BasicResearchAccessMixin, View):
    """预研列表：仅限研发及管理员，严格部门隔离"""
    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject # 必须显式声明模型，供 Mixin 自动执行 get_queryset

    def get(self, request):
        # 自动探测 'manager' 并执行过滤
        base_qs = self.get_queryset().select_related(
            'manager', 'current_stage',
        ).prefetch_related('nodes').order_by('-created_at')

        filter_set = ResearchProjectFilter(request.GET, queryset=base_qs, request=request)
        queryset = filter_set.qs

        paginator = Paginator(queryset, 10)
        page_obj = paginator.get_page(request.GET.get('page'))

        return render(request, 'apps/app_basic_research/list.html', {
            'page_obj': page_obj,
            'filter': filter_set,
            'current_sort': request.GET.get('sort', ''),
        })


# ==========================================
# 2. 创建预研项目
# ==========================================
class ResearchProjectCreateView(BasicResearchAccessMixin, CreateView):
    """创建预研：需具备 add 权限"""
    permission_required = 'app_basic_research.add_researchproject'
    model = ResearchProject
    form_class = ResearchProjectForm
    template_name = 'apps/app_basic_research/project_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['has_category'] = ResearchCategory.objects.filter(is_active=True).exists()
        return context

    def form_valid(self, form):
        form.instance.manager = self.request.user
        response = super().form_valid(form)

        # 按分类下启用的阶段生成节点
        project = self.object
        stages = list(project.category.stages.filter(is_active=True).order_by('order'))
        nodes = [
            ResearchProjectNode(
                project=project,
                stage=stage,
                order=idx + 1,
                status='DOING' if idx == 0 else 'PENDING',
            )
            for idx, stage in enumerate(stages)
        ]
        ResearchProjectNode.objects.bulk_create(nodes)
        from app_basic_research.utils.signals import _update_project_current_stage
        _update_project_current_stage(project)
        return response

    def get_success_url(self):
        return reverse('basic_research_detail', kwargs={'pk': self.object.pk})


# ==========================================
# 3. 更新预研项目
# ==========================================
class ResearchProjectUpdateView(BasicResearchAccessMixin, UpdateView):
    """更新预研：需具备 change 权限，且仅限本部门"""
    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchProject
    form_class = ResearchProjectForm
    template_name = 'apps/app_basic_research/project_form.html'

    def get_object(self, queryset=None):
        obj = self.get_object_or_deny()      # 内部已做可见性检查
        self.check_edit_permission(obj)      # 打开编辑页也要编辑权
        return obj

    def get_success_url(self):
        return reverse('basic_research_detail', kwargs={'pk': self.object.pk})


# ==========================================
# 4. 预研项目详情
# ==========================================
class ResearchProjectDetailView(BasicResearchAccessMixin, DetailView):
    """详情查看：拦截跨部门访问"""
    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject
    template_name = 'apps/app_basic_research/detail.html'
    context_object_name = 'project'

    queryset = ResearchProject.objects.select_related(
        'manager', 'current_stage', 'category',
    ).prefetch_related(
        'nodes', 'formulas', 'formulas__test_results', 'formulas__test_results__test_config',
        # 成本计算需要 BOM 行与色粉条目（价格由 FormulaCostCalculator 批量装载）
        'formulas__bom_lines', 'formulas__color_powder_bom__entries',
    )

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.object
        current_std = self.request.GET.get('std', 'ISO')

        from app_raw_material.models import PriceAvgConfig

        # 挂载配方物性 (逻辑保持不变)
        # 用 sorted 而非 .order_by()：后者会新建查询、丢掉上面 prefetch 的
        # formulas / test_results / bom_lines 缓存
        related_formulas = sorted(
            project.formulas.all(), key=lambda f: f.created_at, reverse=True
        )
        for f in related_formulas:
            props = {}
            for res in f.test_results.all():
                if res.production_order_id is not None:
                    continue
                if current_std not in res.test_config.standard and 'OTHER' not in res.test_config.standard: continue
                name = res.test_config.name
                if '密度' in name: props['density'] = res.value
                elif '熔融' in name: props['melt'] = res.value
                elif '拉伸' in name: props['tensile'] = res.value
                elif '弯曲强度' in name: props['flex_strength'] = res.value
                elif '弯曲模量' in name: props['flex_modulus'] = res.value
                elif '冲击' in name: props['impact'] = res.value
                elif '热变形' in name: props['hdt'] = res.value
            f.display_props = props

        # 预热成本计算器：模板逐个读 f.unit_cost，共用一次价格装载
        from app_formula.services import FormulaCostCalculator
        FormulaCostCalculator.for_formulas(related_formulas)

        context.update({
            'nodes': project.cached_nodes,
            'related_formulas': related_formulas,
            'current_std': current_std,
            'std_tabs': STD_TABS,
            'cart_formula_ids': self.request.session.get('compare_cart', {}).get('formula', []),
            'avg_months': PriceAvgConfig.get().months,
        })
        return context


# ==========================================
# 5. 节点与附件操作
# ==========================================
class BasicResearchObjectView(BasicResearchAccessMixin, View):
    """内部通用视图：用于检查 project 权限"""
    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchProject # 补全模型声明

    def get_project_and_check(self, project_id):
        project = get_object_or_404(ResearchProject, pk=project_id)
        self.check_object_permission(project)
        return project

class ResearchProjectNodeUpdateView(BasicResearchObjectView):
    template_name = 'apps/app_basic_research/detail/modal_box/_project_progress_update.html'

    def get(self, request, pk):
        node = get_object_or_404(ResearchProjectNode, pk=pk)
        self.check_object_permission(node.project)
        return render(request, self.template_name, {'node': node, 'status_choices': ResearchProjectNode.STATUS_CHOICES})

    def post(self, request, pk):
        node = get_object_or_404(ResearchProjectNode, pk=pk)
        self.check_object_permission(node.project)
        # 写路径补编辑权。HTMX 场景不能 raise（403 JSON 会被吞），改走 204 + HX-Refresh。
        denied = _edit_denied_refresh(self, node.project)
        if denied:
            return denied
        form = ResearchProjectNodeUpdateForm(request.POST, instance=node)
        if form.is_valid():
            form.save()
            return HttpResponse(status=204, headers={'HX-Refresh': 'true'})
        return render(request, self.template_name, {'node': node, 'status_choices': ResearchProjectNode.STATUS_CHOICES, 'form': form})

class ResearchNodeFailedView(BasicResearchObjectView):
    template_name = 'apps/app_basic_research/detail/modal_box/_project_progress_failed.html'

    def get(self, request, pk):
        node = get_object_or_404(ResearchProjectNode, pk=pk)
        self.check_object_permission(node.project)
        return render(request, self.template_name, {'node': node})

    def post(self, request, pk):
        node = get_object_or_404(ResearchProjectNode, pk=pk)
        self.check_object_permission(node.project)
        # 写路径补编辑权。HTMX 场景不能 raise（403 JSON 会被吞），改走 204 + HX-Refresh。
        denied = _edit_denied_refresh(self, node.project)
        if denied:
            return denied
        node.perform_failure_logic(request.POST.get('remark', '实验不通过'))
        return HttpResponse(status=204, headers={'HX-Refresh': 'true'})
