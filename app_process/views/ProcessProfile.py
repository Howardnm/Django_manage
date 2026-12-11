import logging

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import ListView, CreateView, UpdateView, DetailView
from django.db import transaction

from common_utils.search_picker_config import SearchPickerConfig
from app_process.models import ProcessProfile
from app_process.forms import ProcessProfileForm, ProcessProfileMachineFormSet
from app_process.utils.filters import ProcessProfileFilter
from app_process.mixins import ProcessAccessMixin

PROFILE_LINK_PREFETCH = (
    'material_types',
    'machine_links__machine__suitable_materials',
    'machine_links__screw_combinations',
)


def _machine_formset(data, instance):
    if data is None:
        return ProcessProfileMachineFormSet(instance=instance)
    return ProcessProfileMachineFormSet(data, instance=instance)


def _stamp_machine_sort(formset):
    order = 0
    for form in formset.forms:
        cleaned = getattr(form, 'cleaned_data', None) or {}
        if not cleaned or cleaned.get('DELETE') or not cleaned.get('machine'):
            continue
        form.instance.sort_order = order
        order += 1


IMPORT_SESSION_KEY = 'process_profile_import_id'
_IMPORT_SKIP_FIELDS = {'creator', 'created_at'}


def _profile_import_picker():
    """选一条已有工艺方案，确认后提交导入表单。"""
    return SearchPickerConfig.for_custom_url(
        modal_id='modal-import-process-profile',
        modal_title='选择要导入的工艺方案',
        search_url=reverse('common_autocomplete'),
        display_mode='table',
        search_mode='multi',
        modal_size='lg',
        initial_search=True,
        search_model='process',
        page_size=8,
        confirm_text='确认导入',
        search_fields=[
            {'name': 'name', 'type': 'text', 'label': '方案名称', 'placeholder': '名称，支持 * 和 ?'},
            {'name': 'process_type', 'type': 'text', 'label': '工艺类型', 'placeholder': '如：双螺杆挤出'},
            {
                'name': 'material_type', 'type': 'remote-select', 'label': '适用材料类型',
                'model': 'material_type', 'api_url': reverse('common_autocomplete'),
                'value_field': 'value', 'placeholder': '选择材料类型',
            },
            {
                'name': 'machine', 'type': 'remote-select', 'label': '适用机台',
                'model': 'machinemodel', 'api_url': reverse('process_api_search'),
                'value_field': 'value', 'placeholder': '选择机台',
            },
        ],
        table_columns=[
            {'key': 'text', 'title': '方案名称'},
            {'key': 'process_type', 'title': '工艺类型', 'width': '140px'},
            {'key': 'materials', 'title': '适用材料类型'},
            {'key': 'machine', 'title': '适用机台'},
            {'key': 'screw', 'title': '螺杆组合'},
        ],
    )


def _profile_import_initial(source):
    initial = {
        'name': f'{source.name} (副本)',
        'material_types': list(source.material_types.values_list('pk', flat=True)),
    }
    for field in source._meta.concrete_fields:
        if field.primary_key or field.name in _IMPORT_SKIP_FIELDS or field.name == 'name':
            continue
        initial[field.name] = getattr(source, field.attname)
    return initial


def _machine_import_formset(source):
    """预填行不带来源主键，保存时按新增行写入，避免改到来源方案。"""
    rows = []
    for link in source.machine_links.all():
        rows.append({
            'machine': link.machine_id,
            'screw_combinations': list(link.screw_combinations.values_list('pk', flat=True)),
        })
    formset_cls = type(
        'ProcessProfileMachineImportFormSet',
        (ProcessProfileMachineFormSet,),
        {'extra': len(rows) or 1},
    )
    return formset_cls(instance=ProcessProfile(), initial=rows)

logger = logging.getLogger(__name__)


class ProcessProfileListView(ProcessAccessMixin, ListView):
    """工艺方案列表：准入及部门隔离"""
    permission_required = 'app_process.view_processprofile'
    model = ProcessProfile
    template_name = 'apps/app_process/profile/list.html'
    context_object_name = 'profiles'
    paginate_by = 20

    def get_queryset(self):
        # 1. 调用 Mixin 执行部门隔离
        qs = super().get_queryset().select_related('creator').prefetch_related(*PROFILE_LINK_PREFETCH)
        
        # 2. 筛选
        self.filterset = ProcessProfileFilter(self.request.GET, queryset=qs)
        qs = self.filterset.qs.distinct()

        # 3. 排序
        sort_param = self.request.GET.get('sort')
        allowed_sorts = ['name', '-name', 'throughput', '-throughput', 'created_at', '-created_at']
        if sort_param in allowed_sorts:
            qs = qs.order_by(sort_param)
        else:
            qs = qs.order_by('-created_at')
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = self.filterset
        context['current_sort'] = self.request.GET.get('sort', '')
        return context


class ProcessProfileDetailView(ProcessAccessMixin, DetailView):
    """工艺详情：拦截跨部门"""
    permission_required = 'app_process.view_processprofile'
    model = ProcessProfile
    template_name = 'apps/app_process/profile/detail.html'
    context_object_name = 'profile'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_queryset(self):
        return super().get_queryset().select_related('creator').prefetch_related(*PROFILE_LINK_PREFETCH)


class ProcessProfileCreateView(ProcessAccessMixin, CreateView):
    """新增工艺：绑定创建人"""
    permission_required = 'app_process.add_processprofile'
    model = ProcessProfile
    form_class = ProcessProfileForm
    template_name = 'apps/app_process/profile/form.html'

    def _consume_import_source(self):
        """同一次请求只读一次 session，刷新新增页不再重复导入。"""
        if hasattr(self, '_import_source'):
            return self._import_source
        pk = self.request.session.pop(IMPORT_SESSION_KEY, None)
        source = None
        if pk:
            source = ProcessProfile.objects.filter(pk=pk).prefetch_related(
                'material_types', 'machine_links__screw_combinations',
            ).first()
            if source is None:
                messages.error(self.request, '要导入的工艺方案不存在')
            else:
                try:
                    self.check_object_permission(source)
                except PermissionDenied:
                    messages.error(self.request, '无权导入该工艺方案')
                    source = None
        self._import_source = source
        return source

    def get_initial(self):
        initial = super().get_initial()
        source = self._consume_import_source()
        if source:
            initial.update(_profile_import_initial(source))
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增工艺方案'
        context['search_picker'] = _profile_import_picker()
        if 'machine_formset' not in context:
            source = self._consume_import_source()
            if source:
                context['machine_formset'] = _machine_import_formset(source)
            else:
                context['machine_formset'] = _machine_formset(None, self.object or ProcessProfile())
        return context

    def post(self, request, *args, **kwargs):
        self.object = None
        form = self.get_form()
        formset = _machine_formset(request.POST, ProcessProfile())
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                form.instance.creator = request.user
                self.object = form.save()
                formset.instance = self.object
                _stamp_machine_sort(formset)
                formset.save()
            messages.success(request, "工艺方案已添加")
            return redirect(self.get_success_url())
        return self.render_to_response(self.get_context_data(form=form, machine_formset=formset))

    def get_success_url(self):
        return reverse('process_profile_detail', kwargs={'pk': self.object.pk})


class ProcessProfileImportPrepareView(ProcessAccessMixin, View):
    """把选中的工艺方案记入 session，跳到新增页预填。不修改来源方案。"""
    permission_required = 'app_process.add_processprofile'

    def post(self, request):
        raw_pk = request.POST.get('source_profile')
        if not str(raw_pk).isdigit():
            messages.error(request, '请选择要导入的工艺方案')
            return redirect('process_profile_add')
        source = get_object_or_404(ProcessProfile, pk=int(raw_pk))
        self.check_object_permission(source)
        request.session[IMPORT_SESSION_KEY] = source.pk
        messages.success(request, f'已从工艺方案「{source.name}」加载数据，请确认后保存。')
        return redirect('process_profile_add')


class ProcessProfileUpdateView(ProcessAccessMixin, UpdateView):
    """编辑工艺：拦截跨部门"""
    permission_required = 'app_process.change_processprofile'
    model = ProcessProfile
    form_class = ProcessProfileForm
    template_name = 'apps/app_process/profile/form.html'

    def get_object(self, queryset=None):
        obj = self.get_object_or_deny()      # 内部已做可见性检查
        self.check_edit_permission(obj)      # 打开编辑页也要编辑权
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '编辑工艺方案'
        context['search_picker'] = _profile_import_picker()
        if 'machine_formset' not in context:
            context['machine_formset'] = _machine_formset(None, self.object)
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        formset = _machine_formset(request.POST, self.object)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                self.object = form.save()
                formset.instance = self.object
                _stamp_machine_sort(formset)
                formset.save()
            messages.success(request, "工艺方案已更新")
            return redirect(self.get_success_url())
        return self.render_to_response(self.get_context_data(form=form, machine_formset=formset))

    def get_success_url(self):
        return reverse('process_profile_detail', kwargs={'pk': self.object.pk})
