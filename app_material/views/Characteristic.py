from django.db.models import Count
from django.urls import reverse, reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView

from app_attachment.utils import annotate_has_category
from app_material.forms import MaterialCharacteristicForm
from app_material.models.material import MaterialCharacteristic
from common_utils.filters import TablerFilterMixin
from app_material.mixins import MaterialAccessMixin
import django_filters

# 过滤器
class CharacteristicFilter(TablerFilterMixin, django_filters.FilterSet):
    q = django_filters.CharFilter(lookup_expr='icontains', label='搜索特征')
    class Meta:
        model = MaterialCharacteristic
        fields = ['q']

# 列表视图
class CharacteristicListView(MaterialAccessMixin, ListView):
    """特征列表：全员内部可见"""
    permission_required = 'app_material.view_materialcharacteristic'
    model = MaterialCharacteristic
    template_name = 'apps/app_material/characteristic/list.html'
    context_object_name = 'characteristics'
    paginate_by = 15

    def get_queryset(self):
        qs = annotate_has_category(
            super().get_queryset(), 'BACKGROUND', attr='has_background',
        ).annotate(
            material_count=Count('materials'),
        ).order_by('name')
        self.filterset = CharacteristicFilter(self.request.GET, queryset=qs)
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'filter': self.filterset,
            'page_title': '材料特征属性管理'
        })
        return context

# 创建视图
class CharacteristicCreateView(MaterialAccessMixin, CreateView):
    """新增特征"""
    permission_required = 'app_material.add_materialcharacteristic'
    model = MaterialCharacteristic
    form_class = MaterialCharacteristicForm
    template_name = 'apps/app_material/form_generic.html'

    def get_success_url(self):
        """先落库拿到主键，再去编辑页上传背景图。"""
        return reverse('characteristic_edit', kwargs={'pk': self.object.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = '新增材料特征'
        return context

# 更新视图
class CharacteristicUpdateView(MaterialAccessMixin, UpdateView):
    """编辑特征"""
    permission_required = 'app_material.change_materialcharacteristic'
    model = MaterialCharacteristic
    form_class = MaterialCharacteristicForm
    template_name = 'apps/app_material/form_generic.html'
    success_url = reverse_lazy('characteristic_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = f'编辑特征: {self.object.name}'
        context['show_background_panel'] = True
        return context
