from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView

from app_mold_injection.forms import MoldPackageForm, MoldPackageItemFormSet
from app_mold_injection.mixins import MoldManageAccessMixin
from app_mold_injection.models import (
    MoldRequirementPackage, MoldRequirementPackageItem, MoldType,
)


def specimen_molds():
    """工单创建页预填的同一批模具：可用的测试样条模具。"""
    return MoldType.objects.filter(
        status=MoldType.Status.AVAILABLE, mold_type=MoldType.MoldTypeChoices.TEST_SPECIMEN,
    ).order_by('mold_code')


def package_rows(package=None):
    """编辑表的初始行。样条模具在前，包里已有但不在这批里的模具补在后面。"""
    quantities = {}
    extra_ids = []
    if package is not None and package.pk:
        for item in package.items.all():
            quantities[item.mold_id] = item.quantity
            extra_ids.append(item.mold_id)
    rows = [{'mold': mold.pk, 'quantity': quantities.get(mold.pk, 0)} for mold in specimen_molds()]
    present = {row['mold'] for row in rows}
    leftovers = MoldType.objects.filter(pk__in=extra_ids).exclude(pk__in=present).order_by('mold_code')
    rows.extend({'mold': mold.pk, 'quantity': quantities[mold.pk]} for mold in leftovers)
    return rows


def mold_choices():
    return MoldType.objects.order_by('mold_code')


class MoldPackageFormMixin:
    def get_formset(self):
        package = getattr(self, 'object', None)
        kwargs = {'prefix': 'items', 'mold_queryset': mold_choices()}
        if self.request.method == 'POST':
            return MoldPackageItemFormSet(self.request.POST, **kwargs)
        return MoldPackageItemFormSet(initial=package_rows(package), **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['item_formset'] = kwargs.get('item_formset') or self.get_formset()
        return context

    def _save_items(self, package, formset):
        package.items.all().delete()
        MoldRequirementPackageItem.objects.bulk_create([
            MoldRequirementPackageItem(package=package, mold=mold, quantity=quantity)
            for mold, quantity in formset.kept_items()
        ])


class MoldPackageListView(MoldManageAccessMixin, ListView):
    """注塑组合包列表：全员共享"""
    permission_required = 'app_mold_injection.view_moldrequirementpackage'
    model = MoldRequirementPackage
    template_name = 'apps/app_mold_injection/mold_package/list.html'
    context_object_name = 'packages'
    paginate_by = 20

    def get_queryset(self):
        return self.model.objects.select_related('creator').annotate(
            item_count=Count('items'),
        ).order_by('name')


class MoldPackageCreateView(MoldManageAccessMixin, MoldPackageFormMixin, CreateView):
    """新增组合包：创建人记当前用户"""
    permission_required = 'app_mold_injection.add_moldrequirementpackage'
    model = MoldRequirementPackage
    form_class = MoldPackageForm
    template_name = 'apps/app_mold_injection/mold_package/form.html'
    success_url = reverse_lazy('mold_injection:mold_package_list')

    def get_queryset(self):
        return self.model.objects.all()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增注塑组合包'
        return context

    def form_valid(self, form):
        formset = self.get_formset()
        if not formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, item_formset=formset))
        with transaction.atomic():
            form.instance.creator = self.request.user
            self.object = form.save()
            self._save_items(self.object, formset)
        messages.success(self.request, '注塑组合包已添加')
        return super().form_valid(form)


class MoldPackageUpdateView(MoldManageAccessMixin, MoldPackageFormMixin, UpdateView):
    """编辑组合包：不改创建人"""
    permission_required = 'app_mold_injection.change_moldrequirementpackage'
    model = MoldRequirementPackage
    form_class = MoldPackageForm
    template_name = 'apps/app_mold_injection/mold_package/form.html'
    success_url = reverse_lazy('mold_injection:mold_package_list')

    def get_queryset(self):
        return self.model.objects.prefetch_related('items')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '编辑注塑组合包'
        return context

    def form_valid(self, form):
        formset = self.get_formset()
        if not formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, item_formset=formset))
        with transaction.atomic():
            self.object = form.save()
            self._save_items(self.object, formset)
        messages.success(self.request, '注塑组合包已更新')
        return super().form_valid(form)


class MoldPackageDeleteView(MoldManageAccessMixin, DeleteView):
    """删除组合包。确认由列表页的浏览器弹窗完成，只接受 POST。"""
    permission_required = 'app_mold_injection.delete_moldrequirementpackage'
    model = MoldRequirementPackage
    success_url = reverse_lazy('mold_injection:mold_package_list')
    http_method_names = ['post']

    def get_queryset(self):
        return self.model.objects.all()

    def form_valid(self, form):
        messages.success(self.request, '注塑组合包已删除')
        return super().form_valid(form)
