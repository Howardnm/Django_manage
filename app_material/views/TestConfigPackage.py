from django.contrib import messages
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView
from django.db.models import Count

from app_material.forms import TestConfigPackageForm
from app_material.mixins import MaterialAccessMixin
from app_material.models.material import TestConfig, TestConfigPackage
from app_material.services.test_configs import group_test_configs


def posted_test_config_ids(request):
    """POST 里勾选的测试项目，只留库里真实存在的 id。"""
    raw = [pk for pk in request.POST.getlist('test_configs') if str(pk).isdigit()]
    if not raw:
        return []
    return list(TestConfig.objects.filter(pk__in=raw).values_list('pk', flat=True))


def selected_test_ids(request, package=None):
    """表单回显用的勾选集合。校验失败时用本次提交，不用库里的旧值。"""
    if request.method == 'POST':
        return {int(pk) for pk in request.POST.getlist('test_configs') if str(pk).isdigit()}
    if package is not None and package.pk:
        return set(package.test_configs.values_list('pk', flat=True))
    return set()


class TestConfigPackageFormMixin:
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['grouped_test_items'] = group_test_configs()
        context['selected_test_ids'] = selected_test_ids(self.request, getattr(self, 'object', None))
        return context

    def _reject_without_items(self, form):
        valid_ids = posted_test_config_ids(self.request)
        if valid_ids:
            return valid_ids
        form.add_error(None, '请至少选择一个测试项目')
        return None


class TestConfigPackageListView(MaterialAccessMixin, ListView):
    """测试组合包列表：全员共享"""
    permission_required = 'app_material.view_testconfigpackage'
    model = TestConfigPackage
    template_name = 'apps/app_material/test_package/list.html'
    context_object_name = 'packages'
    paginate_by = 20

    def get_queryset(self):
        return super().get_queryset().select_related('creator').annotate(
            item_count=Count('test_configs'),
        ).order_by('name')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '测试组合包'
        return context


class TestConfigPackageCreateView(MaterialAccessMixin, TestConfigPackageFormMixin, CreateView):
    """新增组合包：创建人记当前用户"""
    permission_required = 'app_material.add_testconfigpackage'
    model = TestConfigPackage
    form_class = TestConfigPackageForm
    template_name = 'apps/app_material/test_package/form.html'
    success_url = reverse_lazy('test_config_package_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增测试组合包'
        return context

    def form_valid(self, form):
        valid_ids = self._reject_without_items(form)
        if valid_ids is None:
            return self.form_invalid(form)
        form.instance.creator = self.request.user
        response = super().form_valid(form)
        self.object.test_configs.set(valid_ids)
        messages.success(self.request, '测试组合包已添加')
        return response


class TestConfigPackageUpdateView(MaterialAccessMixin, TestConfigPackageFormMixin, UpdateView):
    """编辑组合包：不改创建人"""
    permission_required = 'app_material.change_testconfigpackage'
    model = TestConfigPackage
    form_class = TestConfigPackageForm
    template_name = 'apps/app_material/test_package/form.html'
    success_url = reverse_lazy('test_config_package_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '编辑测试组合包'
        return context

    def form_valid(self, form):
        valid_ids = self._reject_without_items(form)
        if valid_ids is None:
            return self.form_invalid(form)
        response = super().form_valid(form)
        self.object.test_configs.set(valid_ids)
        messages.success(self.request, '测试组合包已更新')
        return response


class TestConfigPackageDeleteView(MaterialAccessMixin, DeleteView):
    """删除组合包。确认由列表页的浏览器弹窗完成，只接受 POST。"""
    permission_required = 'app_material.delete_testconfigpackage'
    model = TestConfigPackage
    success_url = reverse_lazy('test_config_package_list')
    http_method_names = ['post']

    def form_valid(self, form):
        messages.success(self.request, '测试组合包已删除')
        return super().form_valid(form)
