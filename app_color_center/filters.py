import django_filters
from django import forms
from django.db.models import Q

from common_utils.filters import TablerFilterMixin, DateRangeFilterMixin
from app_trial_production.models import ProductionOrder
from app_project.models import Project
from app_basic_research.models import ResearchProject, ResearchCategory
from app_user.models import Subsidiary


class ColorTaskFilter(TablerFilterMixin, DateRangeFilterMixin, django_filters.FilterSet):
    """配色任务列表筛选器 — 按工单维度"""

    q = django_filters.CharFilter(method='filter_search', label='搜索')

    production_base = django_filters.ModelChoiceFilter(
        queryset=Subsidiary.objects.order_by('name'),
        label='生产基地',
        empty_label='生产基地',
        widget=forms.Select(attrs={
            'class': 'form-select form-select-search',
            'placeholder': '生产基地',
        }),
    )

    sort = django_filters.OrderingFilter(
        fields=(('created_at', 'created_at'), ('code', 'code')),
        widget=forms.HiddenInput,
    )

    class Meta:
        model = ProductionOrder
        fields = ['q', 'production_base', 'start_date', 'end_date']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'q' in self.filters:
            self.filters['q'].field.widget.attrs['placeholder'] = '检索工单号 / 实验单号 / 项目名称'

    def filter_search(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.filter(
            Q(code__icontains=value) |
            Q(trial_code__icontains=value) |
            Q(project__name__icontains=value) |
            Q(research_project__name__icontains=value)
        )


class ColorProjectFilter(TablerFilterMixin, DateRangeFilterMixin, django_filters.FilterSet):
    """配色项目列表筛选器"""

    name = django_filters.CharFilter(
        field_name='name',
        lookup_expr='icontains',
        label='项目名称',
        widget=forms.TextInput(attrs={
            'placeholder': '项目名称',
            'class': 'form-control js-filter-keyword',
        }),
    )
    product = django_filters.CharFilter(
        method='filter_product',
        label='成品编号/成品牌号',
        widget=forms.TextInput(attrs={
            'placeholder': '成品编号/成品牌号',
            'class': 'form-control js-filter-keyword',
        }),
    )

    class Meta:
        model = Project
        fields = ['name', 'product', 'start_date', 'end_date']

    def filter_product(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.filter(
            Q(material__grade_name__icontains=value) |
            Q(material__sap_material_code__icontains=value)
        )


class ColorResearchProjectFilter(TablerFilterMixin, DateRangeFilterMixin, django_filters.FilterSet):
    """基础研究配色项目列表筛选器。研究项目没有成品材料。"""

    name = django_filters.CharFilter(
        field_name='name',
        lookup_expr='icontains',
        label='项目名称',
        widget=forms.TextInput(attrs={
            'placeholder': '项目名称',
            'class': 'form-control js-filter-keyword',
        }),
    )
    category = django_filters.ModelChoiceFilter(
        queryset=ResearchCategory.objects.filter(is_active=True).order_by('order', 'name'),
        label='分类',
        empty_label='全部分类',
        widget=forms.Select(attrs={
            'class': 'form-select form-select-search',
            'placeholder': '分类',
        }),
    )

    class Meta:
        model = ResearchProject
        fields = ['name', 'category', 'start_date', 'end_date']
