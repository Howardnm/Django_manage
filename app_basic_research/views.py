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
from app_basic_research.mixins import BasicResearchAccessMixin, user_can_edit_research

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
            'manager', 'current_stage', 'grade', 'category',
        ).prefetch_related('nodes').order_by('-created_at')

        filter_set = ResearchProjectFilter(request.GET, queryset=base_qs, request=request)
        queryset = filter_set.qs

        paginator = Paginator(queryset, 10)
        page_obj = paginator.get_page(request.GET.get('page'))

        category_tabs = [{'value': '', 'label': '全部'}]
        category_tabs.extend(
            {'value': str(category.pk), 'label': category.name}
            for category in ResearchCategory.objects.filter(is_active=True)
        )

        return render(request, 'apps/app_basic_research/list.html', {
            'page_obj': page_obj,
            'filter': filter_set,
            'current_sort': request.GET.get('sort', ''),
            'category_tabs': category_tabs,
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
        'manager', 'current_stage', 'category', 'grade',
    ).prefetch_related('nodes__stage')

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.object

        from django.contrib.contenttypes.models import ContentType
        from django.db.models import Count
        from app_form_management.models import FormSubmission

        project_ct = ContentType.objects.get_for_model(ResearchProject)
        node_ct = ContentType.objects.get_for_model(ResearchProjectNode)

        project_form_count = FormSubmission.objects.filter(
            content_type=project_ct, object_id=project.pk,
        ).count()

        node_ids = list(project.nodes.values_list('pk', flat=True))
        node_count_pairs = (
            FormSubmission.objects
            .filter(content_type=node_ct, object_id__in=node_ids)
            .values_list('object_id')
            .annotate(cnt=Count('id'))
            .values_list('object_id', 'cnt')
        ) if node_ids else []
        node_form_counts = dict(node_count_pairs)

        nodes = project.cached_nodes
        for node in nodes:
            node.form_count = node_form_counts.get(node.pk, 0)

        context.update({
            'nodes': nodes,
            'total_form_count': project_form_count + sum(node_form_counts.values()),
            'user_can_edit': user_can_edit_research(self.request, project),
            'research_ct_id': project_ct.id,
        })
        return context


class ResearchProjectFileView(BasicResearchAccessMixin, DetailView):
    """项目资料总览：通用资料 + 按节点分组。"""
    permission_required = 'app_basic_research.view_researchproject'
    model = ResearchProject
    template_name = 'apps/app_basic_research/detail/file_list.html'
    context_object_name = 'project'

    queryset = ResearchProject.objects.prefetch_related('nodes__stage')

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = self.object

        from django.contrib.contenttypes.models import ContentType
        from app_attachment.models import Attachment
        from app_attachment.registry import get_attachment_config_for_model

        ct = ContentType.objects.get_for_model(ResearchProject)
        attachments = Attachment.objects.filter(
            content_type=ct, object_id=project.pk, is_deleted=False,
        ).order_by('-uploaded_at')

        nodes = project.cached_nodes
        node_map = {f'node:{n.pk}': n for n in nodes}
        node_index = {n.pk: i for i, n in enumerate(nodes)}
        grouped_files = [{'node': n, 'files': []} for n in nodes]
        general_files = []
        for att in attachments:
            node = node_map.get(att.group_key)
            if node is not None:
                grouped_files[node_index[node.pk]]['files'].append(att)
            else:
                general_files.append(att)
        grouped_files = [g for g in grouped_files if g['files']]

        active = next(
            (n for n in nodes if n.status in ('PENDING', 'DOING', 'PAUSED')),
            None,
        )
        context.update({
            'grouped_files': grouped_files,
            'general_files': general_files,
            'config': get_attachment_config_for_model(ResearchProject),
            'ct_id': ct.id,
            'active_node_id': f'node:{active.pk}' if active else '',
            'user_can_edit': user_can_edit_research(self.request, project),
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
        form = ResearchProjectNodeUpdateForm(instance=node)
        return render(request, self.template_name, {'node': node, 'form': form})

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
        return render(request, self.template_name, {'node': node, 'form': form})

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
