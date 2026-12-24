from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, IntegerField, Max, Q, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import CreateView, ListView

from app_material.models import MaterialLibrary
from app_quality.filters import QualityMaterialFilter, QualityStandardFilter, representative_versions
from app_quality.forms import (
    ItemFormSet, QualityStandardCreateForm, QualityStandardVersionForm, change_item_formset,
    posted_change_formset,
)
from app_quality.mixins import QualityAccessMixin
from app_quality.models import QualityStandard, StandardType
from app_quality.printing.renderer import QualityStandardSheetRenderer
from app_quality.services import (
    QualityServiceError, compare_versions, delete_draft, ensure_change_available, open_draft,
    prepare_change, submit_version,
)
from common_utils.printing import PrintableMixin


def _item_formset(data, version):
    queryset = version.items.select_related('test_config', 'test_config__category')
    return ItemFormSet(data, instance=version, queryset=queryset, prefix='items')


def _append_unique(bucket, key, value):
    text = (value or '').strip()
    if not text:
        return
    values = bucket.setdefault(key, [])
    if text not in values:
        values.append(text)


def _status_badges(row):
    """与 QualityStandard.approval_label 相同：锁定算审批中，不重复算成现行。"""
    specs = (
        ('pending_count', '审批中', 'bg-yellow-lt'),
        ('current_count', '现行', 'bg-green-lt'),
        ('inactive_count', '未生效', 'bg-secondary-lt'),
    )
    badges = []
    for key, label, css_class in specs:
        count = row[key]
        if not count:
            continue
        if count > 1:
            label = f'{label} {count}'
        badges.append({'label': label, 'css_class': css_class})
    if not badges:
        badges.append({'label': '未生效', 'css_class': 'bg-secondary-lt'})
    return badges


def _attach_material_list_fields(rows, standards):
    """当前页补 K3、产品类别和状态。只读这一页的成品，不进全表聚合。"""
    material_ids = [row['material_id'] for row in rows]
    k3_by_material = {}
    category_by_material = {}
    if material_ids:
        versions = (
            representative_versions(standards)
            .filter(standard__material_id__in=material_ids)
            .annotate(
                _type_order=Case(
                    When(standard__standard_type=StandardType.INTERNAL, then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField(),
                ),
            )
            .order_by('standard__material_id', '_type_order', 'standard__customer__company_name', 'standard_id')
            .values_list('standard__material_id', 'k3_code', 'product_category')
        )
        for material_id, k3_code, product_category in versions:
            _append_unique(k3_by_material, material_id, k3_code)
            _append_unique(category_by_material, material_id, product_category)
    for row in rows:
        k3_values = k3_by_material.get(row['material_id'], [])
        category_values = category_by_material.get(row['material_id'], [])
        row['k3_display'] = '、'.join(k3_values) if k3_values else '—'
        row['category_display'] = '、'.join(category_values) if category_values else (row['category_name'] or '—')
        row['status_badges'] = _status_badges(row)


class QualityStandardListView(QualityAccessMixin, ListView):
    permission_required = 'app_quality.view_qualitystandard'
    model = QualityStandard
    template_name = 'apps/app_quality/standard_list.html'
    context_object_name = 'materials'
    paginate_by = 15

    def get_queryset(self):
        qs = super().get_queryset()
        self.filterset = QualityMaterialFilter(self.request.GET, queryset=qs)
        return (
            self.filterset.qs.order_by()
            .values('material_id')
            .annotate(
                grade_name=Max('material__grade_name'),
                sap_material_code=Max('material__sap_material_code'),
                material_color_name=Max('material__material_color_name'),
                category_name=Max('material__category__name'),
                standard_count=Count('id'),
                customer_count=Count('customer', distinct=True),
                pending_count=Count('id', filter=Q(workflow_instance__isnull=False)),
                current_count=Count('id', filter=Q(workflow_instance__isnull=True, current_version__isnull=False)),
                inactive_count=Count('id', filter=Q(workflow_instance__isnull=True, current_version__isnull=True)),
            )
            .order_by('grade_name', 'material_id')
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        materials = list(context['materials'])
        _attach_material_list_fields(materials, self.filterset.qs)
        context['materials'] = materials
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

    def get_initial(self):
        initial = super().get_initial()
        material_id = self.request.GET.get('material')
        if material_id and str(material_id).isdigit():
            initial['material'] = material_id
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新建质量标准'
        raw_id = self.request.POST.get('material') or self.request.GET.get('material')
        if raw_id and str(raw_id).isdigit():
            context['prefill_material'] = MaterialLibrary.objects.filter(pk=int(raw_id)).first()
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
        return redirect('quality_standard_edit', material_pk=self.object.material_id, pk=self.object.pk)


def _attach_standard_version_fields(standards, material):
    """每份标准挂上代表版本的表头。产品类别为空时回退材料类型名。"""
    versions = {
        version.standard_id: version
        for version in representative_versions(standards)
    }
    fallback = material.category.name if material.category_id else ''
    rows = list(standards)
    for standard in rows:
        version = versions.get(standard.pk)
        category = (version.product_category if version else '').strip()
        standard.k3_display = ((version.k3_code if version else '').strip()) or '—'
        standard.category_display = category or fallback or '—'
        standard.technical_code_display = ((version.technical_code if version else '').strip()) or '—'
        standard.release_type_display = version.get_release_type_display() if version else '—'
    return rows


class QualityStandardMaterialView(QualityAccessMixin, View):
    permission_required = 'app_quality.view_qualitystandard'
    template_name = 'apps/app_quality/standard_material.html'

    def get(self, request, material_pk):
        standards = self.apply_isolation(
            QualityStandard.objects.filter(material_id=material_pk).select_related(
                'material', 'material__category', 'customer'))
        if not standards.exists():
            raise Http404
        material = standards.first().material
        filterset = QualityStandardFilter(request.GET, queryset=standards)
        rows = filterset.qs.annotate(
            type_order=Case(
                When(standard_type=StandardType.INTERNAL, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            ),
        ).order_by('type_order', 'customer__company_name', 'pk')
        rows = _attach_standard_version_fields(rows, material)
        return render(request, self.template_name, {
            'page_title': material.grade_name,
            'material': material,
            'standards': rows,
            'filter': filterset,
        })


class QualityStandardDetailView(QualityAccessMixin, View):
    permission_required = 'app_quality.view_qualitystandard'
    template_name = 'apps/app_quality/standard_detail.html'

    def get(self, request, material_pk, pk):
        standard = self._get_standard(material_pk, pk)
        version = self._requested_version(standard, request.GET.get('version'))
        if version is None:
            version = standard.current_version
        if version is None:
            version = standard.versions.order_by('-version_no').first()
        groups = version.grouped_items() if version else []
        versions = standard.versions.select_related('created_by', 'workflow_instance')
        draft = standard.versions.filter(status='DRAFT').first()
        return render(request, self.template_name, {
            'page_title': str(standard),
            'standard': standard,
            'version': version,
            'groups': groups,
            'versions': versions,
            'draft': draft,
        })

    def _requested_version(self, standard, raw_pk):
        """审批页带来的版本号。不属于本标准就当没带，回退到现行版。"""
        if not raw_pk or not str(raw_pk).isdigit():
            return None
        return standard.versions.filter(pk=int(raw_pk)).first()

    def _get_standard(self, material_pk, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related(
            'material', 'material__category', 'customer', 'current_version',
            'workflow_instance', 'created_by'))
        standard = get_object_or_404(qs, pk=pk, material_id=material_pk)
        self.check_object_permission(standard)
        return standard


class QualityStandardPrintView(PrintableMixin, QualityStandardDetailView):
    """打印当前正在看的那一版。权限与详情页相同。"""

    def get(self, request, material_pk, pk):
        standard = self._get_standard(material_pk, pk)
        version = self._requested_version(standard, request.GET.get('version'))
        if version is None:
            version = standard.current_version
        if version is None:
            version = standard.versions.order_by('-version_no').first()
        if version is None:
            raise Http404
        self.standard = standard
        self.version = version
        return self.render_print_response()

    def get_print_renderer(self):
        return QualityStandardSheetRenderer(standard=self.standard, version=self.version)


class QualityStandardEditView(QualityAccessMixin, View):
    permission_required = 'app_quality.change_qualitystandard'
    template_name = 'apps/app_quality/standard_form.html'

    def get(self, request, material_pk, pk):
        standard = self._get_standard(material_pk, pk)
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is not None:
            return render(request, self.template_name, self._context(standard, draft))
        try:
            draft, items = prepare_change(standard, request.user)
        except QualityServiceError as exc:
            messages.error(request, str(exc))
            return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
        return render(request, self.template_name, self._context(
            standard, draft, item_formset=change_item_formset(draft, items)))

    def post(self, request, material_pk, pk):
        standard = self._get_standard(material_pk, pk)
        if request.POST.get('action') == 'open':
            if standard.current_version_id and not standard.versions.filter(status='DRAFT').exists():
                return redirect('quality_standard_edit', material_pk=material_pk, pk=pk)
            try:
                open_draft(standard, request.user)
            except QualityServiceError as exc:
                messages.error(request, str(exc))
                return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
            return redirect('quality_standard_edit', material_pk=material_pk, pk=pk)
        creating = False
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is None:
            creating = True
            try:
                draft, _items = prepare_change(standard, request.user)
            except QualityServiceError as exc:
                messages.error(request, str(exc))
                return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
            version_form = QualityStandardVersionForm(request.POST, instance=draft)
            item_formset = posted_change_formset(request.POST, draft)
        else:
            version_form = QualityStandardVersionForm(request.POST, instance=draft)
            item_formset = _item_formset(request.POST, draft)
        if not (version_form.is_valid() and item_formset.is_valid()):
            messages.error(request, '保存失败，请修正标出的问题。')
            return self._render_edit(request, standard, draft, version_form, item_formset)
        if request.POST.get('action') == 'submit' and not (request.POST.get('change_reason') or '').strip():
            messages.error(request, '请填写变更原因。')
            return self._render_edit(request, standard, draft, version_form, item_formset)
        try:
            with transaction.atomic():
                if creating:
                    locked = QualityStandard.objects.select_for_update().get(pk=standard.pk)
                    ensure_change_available(locked)
                version_form.save()
                item_formset.save()
                if request.POST.get('action') == 'submit':
                    submit_version(draft, request.user, request.POST.get('change_reason'))
        except IntegrityError:
            messages.error(request, '已有未提交的草稿。')
            return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
        except QualityServiceError as exc:
            messages.error(request, str(exc))
            if str(exc) in ('已有未提交的草稿。', '该标准正在审批，不能编辑。'):
                return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
            if creating and draft.pk:
                draft.pk = None
                version_form = QualityStandardVersionForm(request.POST, instance=draft)
                item_formset = posted_change_formset(request.POST, draft)
            return self._render_edit(request, standard, draft, version_form, item_formset)
        if request.POST.get('action') == 'submit':
            messages.success(request, '已提交审批。')
        else:
            messages.success(request, '草稿已保存。')
        return redirect('quality_standard_detail', material_pk=material_pk, pk=standard.pk)

    def _render_edit(self, request, standard, draft, version_form, item_formset):
        return render(request, self.template_name, self._context(
            standard, draft, version_form, item_formset, request.POST.get('change_reason', '')))

    def _get_standard(self, material_pk, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related(
            'material', 'material__category', 'customer', 'workflow_instance'))
        standard = get_object_or_404(qs, pk=pk, material_id=material_pk)
        self.check_edit_permission(standard)
        return standard

    def _context(self, standard, draft, version_form=None, item_formset=None, change_reason=''):
        return {
            'page_title': f'编辑标准: {standard}',
            'standard': standard,
            'draft': draft,
            'version_form': version_form if version_form is not None else QualityStandardVersionForm(instance=draft),
            'item_formset': item_formset if item_formset is not None else _item_formset(None, draft),
            'change_reason': change_reason,
        }


class QualityStandardDeleteDraftView(QualityAccessMixin, View):
    permission_required = 'app_quality.delete_qualitystandard'

    def post(self, request, material_pk, pk):
        qs = self.apply_isolation(QualityStandard.objects.all())
        standard = get_object_or_404(qs, pk=pk, material_id=material_pk)
        self.check_edit_permission(standard)
        draft = standard.versions.filter(status='DRAFT').first()
        if draft is None:
            messages.error(request, '没有可删除的草稿。')
            return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
        try:
            kept = delete_draft(draft)
        except QualityServiceError as exc:
            messages.error(request, str(exc))
            return redirect('quality_standard_detail', material_pk=material_pk, pk=pk)
        messages.success(request, '草稿已删除。')
        if kept is None:
            return redirect('quality_standard_list')
        return redirect('quality_standard_detail', material_pk=kept.material_id, pk=kept.pk)


class QualityStandardCompareView(QualityAccessMixin, View):
    permission_required = 'app_quality.view_qualitystandard'
    template_name = 'apps/app_quality/standard_compare.html'

    def get(self, request, material_pk, pk):
        qs = self.apply_isolation(QualityStandard.objects.select_related('material', 'customer'))
        standard = get_object_or_404(qs, pk=pk, material_id=material_pk)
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
