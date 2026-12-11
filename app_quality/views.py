from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from app_quality.filters import QualityFieldFilter, QualityStandardFilter
from app_quality.forms import (
    FieldValueFormSet, ItemFormSet, QualityFieldDefinitionForm, QualityStandardCreateForm,
)
from app_quality.mixins import QualityAccessMixin
from app_quality.models import QualityFieldDefinition, QualityStandard
from app_quality.services import (
    QualityServiceError, compare_versions, delete_draft, ensure_field_rows, open_draft, submit_version,
)


def _item_formset(data, version):
    queryset = version.items.select_related('test_config', 'test_config__category')
    return ItemFormSet(data, instance=version, queryset=queryset, prefix='items')


def _field_formset(data, version):
    queryset = version.field_values.select_related('field')
    return FieldValueFormSet(data, instance=version, queryset=queryset, prefix='fields')


class QualityStandardListView(QualityAccessMixin, ListView):
    permission_required = 'app_quality.view_qualitystandard'
    model = QualityStandard
    template_name = 'apps/app_quality/standard_list.html'
    context_object_name = 'standards'
    paginate_by = 15

    def get_queryset(self):
        qs = super().get_queryset().select_related('material', 'customer', 'current_version', 'created_by')
        self.filterset = QualityStandardFilter(self.request.GET, queryset=qs)
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'filter': self.filterset,
            'page_title': '成品质量标准',
        })
        return context


class QualityStandardCreateView(QualityAccessMixin, CreateView):
    permission_required = 'app_quality.add_qualitystandard'
    model = QualityStandard
    form_class = QualityStandardCreateForm
    template_name = 'apps/app_quality/form_page.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新建质量标准'
        return context

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        try:
            with transaction.atomic():
                self.object = form.save()
                open_draft(self.object, self.request.user)
        except IntegrityError:
            form.add_error(None, '这份标准已经存在。')
            return self.form_invalid(form)
        return redirect('quality_standard_edit', pk=self.object.pk)


class QualityStandardDetailView(QualityAccessMixin, View):
    permission_required = 'app_quality.view_qualitystandard'
    template_name = 'apps/app_quality/standard_detail.html'

    def get(self, request, pk):
        standard = self._get_standard(pk)
        version = standard.current_version
        if version is None:
            version = standard.versions.order_by('-version_no').first()
        groups = version.grouped_items() if version else []
        field_values = []
        if version:
            field_values = version.field_values.select_related('field')
        versions = standard.versions.select_related('created_by', 'workflow_instance')
        draft = standard.versions.filter(status='DRAFT').first()
        return render(request, self.template_name, {
            'page_title': str(standard),
            'standard': standard,
            'version': version,
            'groups': groups,
            'field_values': field_values,
            'versions': versions,
            'draft': draft,
        })

    def _get_standard(self, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related(
            'material', 'customer', 'current_version', 'workflow_instance', 'created_by'))
        standard = get_object_or_404(qs, pk=pk)
        self.check_object_permission(standard)
        return standard


class QualityStandardEditView(QualityAccessMixin, View):
    permission_required = 'app_quality.change_qualitystandard'
    template_name = 'apps/app_quality/standard_form.html'

    def get(self, request, pk):
        standard = self._get_standard(pk)
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is None:
            messages.error(request, '没有可编辑的草稿。')
            return redirect('quality_standard_detail', pk=pk)
        ensure_field_rows(draft)
        return render(request, self.template_name, self._context(standard, draft))

    def post(self, request, pk):
        standard = self._get_standard(pk)
        if request.POST.get('action') == 'open':
            try:
                open_draft(standard, request.user)
            except QualityServiceError as exc:
                messages.error(request, str(exc))
                return redirect('quality_standard_detail', pk=pk)
            return redirect('quality_standard_edit', pk=pk)
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is None:
            messages.error(request, '没有可编辑的草稿。')
            return redirect('quality_standard_detail', pk=pk)
        item_formset = _item_formset(request.POST, draft)
        field_formset = _field_formset(request.POST, draft)
        if item_formset.is_valid() and field_formset.is_valid():
            with transaction.atomic():
                item_formset.save()
                field_formset.save()
            if request.POST.get('action') == 'submit':
                try:
                    submit_version(draft, request.user, request.POST.get('change_reason'))
                except QualityServiceError as exc:
                    messages.error(request, str(exc))
                    return render(request, self.template_name, self._context(
                        standard, draft, item_formset, field_formset, request.POST.get('change_reason', '')))
                messages.success(request, '已提交审批。')
                return redirect('quality_standard_detail', pk=standard.pk)
            messages.success(request, '草稿已保存。')
            return redirect('quality_standard_edit', pk=standard.pk)
        messages.error(request, '保存失败，请修正标出的问题。')
        return render(request, self.template_name, self._context(
            standard, draft, item_formset, field_formset, request.POST.get('change_reason', '')))

    def _get_standard(self, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related('material', 'customer', 'workflow_instance'))
        standard = get_object_or_404(qs, pk=pk)
        self.check_edit_permission(standard)
        return standard

    def _context(self, standard, draft, item_formset=None, field_formset=None, change_reason=''):
        return {
            'page_title': f'编辑标准: {standard}',
            'standard': standard,
            'draft': draft,
            'item_formset': item_formset if item_formset is not None else _item_formset(None, draft),
            'field_formset': field_formset if field_formset is not None else _field_formset(None, draft),
            'change_reason': change_reason,
        }


class QualityStandardDeleteDraftView(QualityAccessMixin, View):
    permission_required = 'app_quality.delete_qualitystandard'

    def post(self, request, pk):
        qs = self.apply_isolation(QualityStandard.objects.all())
        standard = get_object_or_404(qs, pk=pk)
        self.check_edit_permission(standard)
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is None:
            messages.error(request, '没有可删除的草稿。')
            return redirect('quality_standard_detail', pk=pk)
        try:
            kept = delete_draft(draft)
        except QualityServiceError as exc:
            messages.error(request, str(exc))
            return redirect('quality_standard_detail', pk=pk)
        messages.success(request, '草稿已删除。')
        if kept is None:
            return redirect('quality_standard_list')
        return redirect('quality_standard_detail', pk=kept.pk)


class QualityStandardCompareView(QualityAccessMixin, View):
    permission_required = 'app_quality.view_qualitystandard'
    template_name = 'apps/app_quality/standard_compare.html'

    def get(self, request, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related('material', 'customer'))
        standard = get_object_or_404(qs, pk=pk)
        self.check_object_permission(standard)
        versions = list(standard.versions.all())
        left = self._pick(versions, request.GET.get('left'))
        right = self._pick(versions, request.GET.get('right'))
        diff = None
        if left and right and left.pk != right.pk:
            diff = compare_versions(left, right)
        return render(request, self.template_name, {
            'page_title': f'版本对比: {standard}',
            'standard': standard,
            'versions': versions,
            'left': left,
            'right': right,
            'diff': diff,
        })

    def _pick(self, versions, raw_pk):
        if not raw_pk or not str(raw_pk).isdigit():
            return None
        pk = int(raw_pk)
        for version in versions:
            if version.pk == pk:
                return version
        return None


class QualityFieldListView(QualityAccessMixin, ListView):
    """字段目录是模块配置，不按创建人隔离。"""

    permission_required = 'app_quality.view_qualityfielddefinition'
    model = QualityFieldDefinition
    template_name = 'apps/app_quality/field_list.html'
    context_object_name = 'fields'
    paginate_by = 20

    def get_queryset(self):
        self.filterset = QualityFieldFilter(self.request.GET, queryset=QualityFieldDefinition.objects.all())
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({'filter': self.filterset, 'page_title': '标准补充字段'})
        return context


class QualityFieldCreateView(QualityAccessMixin, CreateView):
    permission_required = 'app_quality.add_qualityfielddefinition'
    model = QualityFieldDefinition
    form_class = QualityFieldDefinitionForm
    template_name = 'apps/app_quality/form_page.html'
    success_url = reverse_lazy('quality_field_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增补充字段'
        return context


class QualityFieldUpdateView(QualityAccessMixin, UpdateView):
    permission_required = 'app_quality.change_qualityfielddefinition'
    model = QualityFieldDefinition
    form_class = QualityFieldDefinitionForm
    template_name = 'apps/app_quality/form_page.html'
    success_url = reverse_lazy('quality_field_list')

    def get_queryset(self):
        return QualityFieldDefinition.objects.all()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = f'编辑字段: {self.object.name}'
        return context
