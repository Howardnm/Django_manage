from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView

from app_basic_research.forms import ResearchCategoryForm, ResearchStageFormSet
from app_basic_research.mixins import BasicResearchConfigMixin
from app_basic_research.models import ResearchCategory, ResearchStage


class ResearchCategoryListView(BasicResearchConfigMixin, ListView):
    """分类列表。阶段跟分类一起维护。"""

    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchCategory
    template_name = 'apps/app_basic_research/category_list.html'
    context_object_name = 'categories'

    def get_queryset(self):
        return (
            super().get_queryset()
            .annotate(project_count=Count('projects'), stage_count=Count('stages'))
            .order_by('order', 'name')
        )


class ResearchCategoryCreateView(BasicResearchConfigMixin, CreateView):
    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchCategory
    form_class = ResearchCategoryForm
    template_name = 'apps/app_basic_research/category_form.html'
    success_url = reverse_lazy('basic_research_category_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.method == 'POST':
            context['stage_formset'] = ResearchStageFormSet(self.request.POST)
        else:
            context['stage_formset'] = ResearchStageFormSet()
        return context

    def form_valid(self, form):
        formset = ResearchStageFormSet(self.request.POST)
        if not formset.is_valid():
            return self.form_invalid(form)
        response = super().form_valid(form)
        formset.instance = self.object
        formset.save()
        messages.success(self.request, '分类已添加')
        return response


class ResearchCategoryUpdateView(BasicResearchConfigMixin, UpdateView):
    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchCategory
    form_class = ResearchCategoryForm
    template_name = 'apps/app_basic_research/category_form.html'
    success_url = reverse_lazy('basic_research_category_list')

    def get_object(self, queryset=None):
        obj = self.get_object_or_deny()
        self.check_edit_permission(obj)
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.method == 'POST':
            context['stage_formset'] = ResearchStageFormSet(
                self.request.POST, instance=self.object,
            )
        else:
            context['stage_formset'] = ResearchStageFormSet(instance=self.object)
        return context

    def form_valid(self, form):
        formset = ResearchStageFormSet(self.request.POST, instance=self.object)
        if not formset.is_valid():
            return self.form_invalid(form)
        response = super().form_valid(form)
        formset.save()
        messages.success(self.request, '分类已更新')
        return response


class ResearchCategoryDeleteView(BasicResearchConfigMixin, DeleteView):
    permission_required = 'app_basic_research.change_researchproject'
    model = ResearchCategory
    success_url = reverse_lazy('basic_research_category_list')

    def get_object(self, queryset=None):
        obj = self.get_object_or_deny()
        self.check_edit_permission(obj)
        return obj

    def form_valid(self, form):
        category = self.object
        if category.projects.exists():
            messages.error(self.request, '该分类下已有项目，只能停用，不能删除')
            return redirect(self.success_url)
        used = ResearchStage.objects.filter(
            category=category, nodes__isnull=False,
        ).exists()
        if used:
            messages.error(self.request, '该分类的阶段已被节点引用，只能停用，不能删除')
            return redirect(self.success_url)
        messages.success(self.request, '分类已删除')
        return super().form_valid(form)
