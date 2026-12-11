import django_filters
from django import forms

from app_quality.models import QualityFieldDefinition, QualityStandard, StandardType
from app_repository.models import Customer
from common_utils.filters import TablerFilterMixin


class QualityStandardFilter(TablerFilterMixin, django_filters.FilterSet):
    q = django_filters.CharFilter(method='filter_search', label='搜索', widget=forms.TextInput(attrs={'placeholder': '牌号 / SAP'}))
    standard_type = django_filters.ChoiceFilter(choices=StandardType.choices, label='标准类型', empty_label='全部类型', widget=forms.Select(attrs={'class': 'form-select no-tomselect'}))
    customer = django_filters.ModelChoiceFilter(
        queryset=Customer.objects.none(),
        label='客户',
        widget=forms.Select(attrs={
            'class': 'form-select remote-search',
            'data-model': 'quality_customer',
            'data-api-url': '/common/api/search/',
        }),
    )
    in_approval = django_filters.ChoiceFilter(
        choices=(('yes', '审批中'), ('no', '未在审批')),
        method='filter_in_approval',
        label='审批状态',
        empty_label='全部状态',
        widget=forms.Select(attrs={'class': 'form-select no-tomselect'}),
    )

    class Meta:
        model = QualityStandard
        fields = ['q', 'standard_type', 'customer', 'in_approval']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        selected = self.data.get('customer') if self.data else None
        if selected and str(selected).isdigit():
            self.form.fields['customer'].queryset = Customer.objects.filter(pk=int(selected))

    def filter_search(self, queryset, name, value):
        from common_utils.text_search import text_q
        return text_q(queryset, value, 'material__grade_name', 'material__sap_material_code')

    def filter_in_approval(self, queryset, name, value):
        if value == 'yes':
            return queryset.filter(workflow_instance__isnull=False)
        if value == 'no':
            return queryset.filter(workflow_instance__isnull=True)
        return queryset


class QualityFieldFilter(TablerFilterMixin, django_filters.FilterSet):
    q = django_filters.CharFilter(method='filter_search', label='搜索', widget=forms.TextInput(attrs={'placeholder': '名称 / 编码'}))

    class Meta:
        model = QualityFieldDefinition
        fields = ['q']

    def filter_search(self, queryset, name, value):
        from common_utils.text_search import text_q
        return text_q(queryset, value, 'name', 'code')
