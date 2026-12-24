import django_filters
from django import forms
from django.db.models import F, OuterRef, Q, Subquery
from django.db.models.functions import Trim

from app_quality.models import QualityStandard, QualityStandardVersion, StandardType
from app_repository.models import Customer
from common_utils.filters import TablerFilterMixin


def representative_versions(standards=None):
    """每份标准的代表版本。有现行版用现行版，否则用版本号最大的一版。"""
    latest_no = (
        QualityStandardVersion.objects.filter(standard_id=OuterRef('standard_id'))
        .order_by('-version_no')
        .values('version_no')[:1]
    )
    versions = QualityStandardVersion.objects.annotate(_latest_no=Subquery(latest_no)).filter(
        Q(pk=F('standard__current_version_id'))
        | Q(standard__current_version__isnull=True, version_no=F('_latest_no'))
    )
    if standards is not None:
        versions = versions.filter(standard__in=standards.order_by().values('pk'))
    return versions


def _matching_ids(queryset, value, id_field, *fields):
    from common_utils.text_search import text_q
    return text_q(queryset, value, *fields).order_by().values_list(id_field, flat=True)


class QualityMaterialFilter(TablerFilterMixin, django_filters.FilterSet):
    """成品列表。牌号和 SAP 走搜索框；K3、产品类别、客户各有一个文本框，条件彼此并且。"""

    q = django_filters.CharFilter(method='filter_search', label='搜索', widget=forms.TextInput(attrs={'placeholder': '牌号 / SAP'}))
    k3 = django_filters.CharFilter(method='filter_k3', label='K3', widget=forms.TextInput(attrs={'placeholder': 'K3 编码'}))
    product_category = django_filters.CharFilter(method='filter_product_category', label='产品类别', widget=forms.TextInput(attrs={'placeholder': '产品类别'}))
    customer = django_filters.CharFilter(method='filter_customer', label='客户', widget=forms.TextInput(attrs={'placeholder': '客户名称 / 编码'}))

    class Meta:
        model = QualityStandard
        fields = ['q', 'k3', 'product_category', 'customer']

    def filter_search(self, queryset, name, value):
        from common_utils.text_search import text_q
        return text_q(queryset, value, 'material__grade_name', 'material__sap_material_code')

    def filter_k3(self, queryset, name, value):
        # 命中任一标准后保留该成品的全部标准，计数才不会被版本表 join 放大，也不会只剩命中的那一份。
        matched = _matching_ids(representative_versions(queryset), value, 'standard__material_id', 'k3_code')
        return queryset.filter(material_id__in=matched)

    def filter_product_category(self, queryset, name, value):
        by_version = _matching_ids(
            representative_versions(queryset), value, 'standard__material_id', 'product_category')
        by_type = _matching_ids(queryset, value, 'material_id', 'material__category__name')
        return queryset.filter(Q(material_id__in=by_version) | Q(material_id__in=by_type))

    def filter_customer(self, queryset, name, value):
        matched = _matching_ids(
            queryset, value, 'material_id',
            'customer__company_name', 'customer__short_name', 'customer__customer_code',
        )
        return queryset.filter(material_id__in=matched)


class QualityStandardFilter(TablerFilterMixin, django_filters.FilterSet):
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
    k3 = django_filters.CharFilter(method='filter_k3', label='K3', widget=forms.TextInput(attrs={'placeholder': 'K3 编码'}))
    product_category = django_filters.CharFilter(method='filter_product_category', label='产品类别', widget=forms.TextInput(attrs={'placeholder': '产品类别'}))
    status = django_filters.ChoiceFilter(
        choices=(('pending', '审批中'), ('current', '现行'), ('inactive', '未生效')),
        method='filter_status',
        label='状态',
        empty_label='全部状态',
        widget=forms.Select(attrs={'class': 'form-select no-tomselect'}),
    )

    class Meta:
        model = QualityStandard
        fields = ['standard_type', 'customer', 'k3', 'product_category', 'status']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        selected = self.data.get('customer') if self.data else None
        if selected and str(selected).isdigit():
            self.form.fields['customer'].queryset = Customer.objects.filter(pk=int(selected))

    def filter_k3(self, queryset, name, value):
        matched = _matching_ids(representative_versions(queryset), value, 'standard_id', 'k3_code')
        return queryset.filter(pk__in=matched)

    def filter_product_category(self, queryset, name, value):
        versions = representative_versions(queryset)
        by_version = _matching_ids(versions, value, 'standard_id', 'product_category')
        # 没有代表版本，或代表版本没填类别时，列表回退材料类型名。只在这些行上匹配类型名。
        blank_ids = versions.annotate(_category=Trim('product_category')).filter(_category='').values('standard_id')
        represented = versions.values('standard_id')
        fallback_rows = queryset.filter(Q(pk__in=blank_ids) | ~Q(pk__in=represented))
        by_type = _matching_ids(fallback_rows, value, 'pk', 'material__category__name')
        return queryset.filter(Q(pk__in=by_version) | Q(pk__in=by_type))

    def filter_status(self, queryset, name, value):
        if value == 'pending':
            return queryset.filter(workflow_instance__isnull=False)
        if value == 'current':
            return queryset.filter(workflow_instance__isnull=True, current_version__isnull=False)
        if value == 'inactive':
            return queryset.filter(workflow_instance__isnull=True, current_version__isnull=True)
        return queryset
