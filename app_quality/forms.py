from django import forms
from django.forms import inlineformset_factory

from app_material.models.material import TestConfig
from app_quality.models import (
    QualityStandard, QualityStandardItem, QualityStandardVersion, StandardType,
)
from common_utils.filters import TablerFormMixin

_REMOTE = {'class': 'form-select remote-search', 'data-api-url': '/common/api/search/'}


def _limit_choice_queryset(field, selected_id):
    if selected_id and str(selected_id).isdigit():
        field.queryset = field.queryset.filter(pk=int(selected_id))
    else:
        field.queryset = field.queryset.none()


class QualityStandardCreateForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = QualityStandard
        fields = ['material', 'standard_type', 'customer']
        widgets = {
            'material': forms.Select(attrs={**_REMOTE, 'data-model': 'quality_material'}),
            'customer': forms.Select(attrs={**_REMOTE, 'data-model': 'quality_customer'}),
            'standard_type': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data or {}
        self.fields['customer'].required = False
        self.fields['customer'].label_from_instance = lambda customer: customer.company_name
        _limit_choice_queryset(self.fields['material'], data.get('material') or self.initial.get('material'))
        _limit_choice_queryset(self.fields['customer'], data.get('customer') or self.initial.get('customer'))

    def clean(self):
        cleaned = super().clean()
        standard_type = cleaned.get('standard_type')
        customer = cleaned.get('customer')
        material = cleaned.get('material')
        if standard_type == StandardType.CUSTOMER and not customer:
            self.add_error('customer', '客户标准必须指定客户。')
        if material and standard_type == StandardType.INTERNAL:
            existing = QualityStandard.objects.filter(material=material, standard_type=StandardType.INTERNAL)
            if customer:
                if existing.filter(customer=customer).exists():
                    self.add_error('customer', '该成品对这个客户已有内部标准。')
            elif existing.filter(customer__isnull=True).exists():
                self.add_error('material', '该成品已有内部标准。')
        if material and customer and standard_type == StandardType.CUSTOMER:
            if QualityStandard.objects.filter(material=material, customer=customer, standard_type=StandardType.CUSTOMER).exists():
                self.add_error('customer', '该成品对这个客户已有标准。')
        return cleaned


class QualityStandardVersionForm(TablerFormMixin, forms.ModelForm):
    """产品标准各分区的标量字段。字段随版本保存，进入版本历史。"""

    # 工艺标准、其他标准、包装标识里的填写框。开关不在此列。
    REQUIRED_TEXT_FIELDS = (
        'drying_condition', 'injection_requirement', 'other_process_requirement',
        'appearance_requirement', 'black_spot_grade', 'color_plate_requirement',
        'rohs_standard', 'reach_standard',
        'package_bag', 'package_product_name', 'package_customer_name',
        'package_color', 'package_customer_code',
    )

    class Meta:
        model = QualityStandardVersion
        fields = [
            'product_category', 'technical_code', 'k3_code', 'release_type',
            'drying_condition', 'injection_requirement', 'other_process_requirement',
            'appearance_requirement', 'black_spot_grade', 'color_plate_requirement',
            'deodorization_required',
            'color_visual_check', 'color_instrument_check', 'color_compare_previous_batch',
            'rohs_required', 'rohs_standard', 'reach_required', 'reach_standard',
            'package_bag', 'inner_bag_used', 'package_product_name', 'package_customer_name',
            'package_color', 'package_customer_code',
        ]
        widgets = {
            'product_category': forms.TextInput(attrs={'placeholder': '产品类别'}),
            'technical_code': forms.TextInput(attrs={'placeholder': '技术编号'}),
            'k3_code': forms.TextInput(attrs={'placeholder': 'K3 编码'}),
            'drying_condition': forms.Textarea(attrs={'rows': 2, 'placeholder': '烘料温度、时间'}),
            'injection_requirement': forms.Textarea(attrs={'rows': 2, 'placeholder': '注塑温度、速度等要求'}),
            'other_process_requirement': forms.Textarea(attrs={'rows': 2, 'placeholder': '其它工艺要求'}),
            'appearance_requirement': forms.Textarea(attrs={'rows': 2, 'placeholder': '粒径、外观等要求'}),
            'black_spot_grade': forms.TextInput(attrs={'placeholder': '黑点等级'}),
            'color_plate_requirement': forms.TextInput(attrs={'placeholder': '色板要求'}),
            'rohs_standard': forms.TextInput(attrs={'placeholder': 'RoHS 引用标准'}),
            'reach_standard': forms.TextInput(attrs={'placeholder': 'REACH 引用标准'}),
            'package_bag': forms.TextInput(attrs={'placeholder': '如：参考包装确认书；赛特 PP 蓝字包装袋'}),
            'package_product_name': forms.TextInput(attrs={'placeholder': '包装上的产品名称'}),
            'package_customer_name': forms.TextInput(attrs={'placeholder': '包装上的客户名称'}),
            'package_color': forms.TextInput(attrs={'placeholder': '包装颜色'}),
            'package_customer_code': forms.TextInput(attrs={'placeholder': '客户编码'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.REQUIRED_TEXT_FIELDS:
            field = self.fields[name]
            field.required = True
            field.error_messages['required'] = f'请填写{field.label}。'
            field.widget.attrs['data-required-label'] = field.label
        # 已建草稿若还是空的，编辑页也带出默认引用标准。用户改过的值不动。
        if self.is_bound:
            return
        presets = {
            'rohs_standard': QualityStandardVersion.ROHS_STANDARD_DEFAULT,
            'reach_standard': QualityStandardVersion.REACH_STANDARD_DEFAULT,
            'appearance_requirement': QualityStandardVersion.APPEARANCE_REQUIREMENT_DEFAULT,
        }
        for name, preset in presets.items():
            if not (self.initial.get(name) or '').strip():
                self.initial[name] = preset


class QualityStandardItemForm(TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-select no-tomselect', 'style': 'display:none;'}))
    min_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-min-select no-tomselect', 'style': 'display:none;'}))
    max_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-max-select no-tomselect', 'style': 'display:none;'}))

    class Meta:
        model = QualityStandardItem
        fields = ['test_config', 'value', 'value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text', 'condition', 'remark']
        widgets = {
            'test_config': forms.Select(attrs={
                'class': 'form-select remote-search',
                'data-model': 'quality_test_config',
                'data-api-url': '/common/api/search/',
            }),
            'value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-number'}),
            'value_text': forms.TextInput(attrs={'class': 'form-control value-text', 'style': 'display:none;'}),
            'min_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-min'}),
            'max_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-max'}),
            'min_value_text': forms.TextInput(attrs={'class': 'form-control value-min-text', 'style': 'display:none;'}),
            'max_value_text': forms.TextInput(attrs={'class': 'form-control value-max-text', 'style': 'display:none;'}),
            'condition': forms.TextInput(attrs={'placeholder': '测试条件/要求'}),
            'remark': forms.TextInput(attrs={'placeholder': '备注'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and not self.instance.pk:
            config_id = self._initial_config_id()
            if config_id and not self.instance.test_config_id:
                self.instance.test_config_id = config_id
        config_ids = set()
        posted = self.data.get(self.add_prefix('test_config')) if self.data else None
        if posted:
            try:
                config_ids.add(int(posted))
            except (TypeError, ValueError):
                pass
        if self.instance and self.instance.test_config_id:
            config_ids.add(self.instance.test_config_id)
        self.fields['test_config'].queryset = TestConfig.objects.filter(pk__in=config_ids) if config_ids else TestConfig.objects.none()
        self.fields['test_config'].required = False

        for name in ('value_select', 'min_value_select', 'max_value_select'):
            self.fields[name].widget.attrs['style'] = 'display:none;'

        config = None
        if self.instance and self.instance.test_config_id:
            config = self.instance.test_config
        elif posted:
            config = TestConfig.objects.filter(pk=posted).first()
        if config is not None:
            self._apply_data_type(config)

    def _initial_config_id(self):
        raw = self.initial.get('test_config') if self.initial else None
        if raw is None or raw == '':
            return None
        if hasattr(raw, 'pk'):
            return raw.pk
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    def _apply_data_type(self, config):
        dtype = config.data_type
        if dtype == 'TEXT':
            self._hide('value', 'min_value', 'max_value')
            self._show('value_text', 'min_value_text', 'max_value_text')
        elif dtype == 'SELECT':
            self._hide('value', 'value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text')
            options = [(opt, opt) for opt in config.get_options_list()]
            for select_name, text_name in (
                ('value_select', 'value_text'),
                ('min_value_select', 'min_value_text'),
                ('max_value_select', 'max_value_text'),
            ):
                self.fields[select_name].widget.attrs['style'] = 'display:block;'
                self.fields[select_name].choices = [('', '---------')] + options
                if self.instance and self.instance.pk:
                    current = getattr(self.instance, text_name, '') or ''
                else:
                    current = (self.initial.get(text_name) if self.initial else '') or ''
                if current:
                    self.fields[select_name].initial = current
                    self.fields[select_name].widget.attrs['data-current-value'] = current
        else:
            self._hide('value_text', 'min_value_text', 'max_value_text')

    def _hide(self, *names):
        for name in names:
            self.fields[name].widget.attrs['style'] = 'display:none;'

    def _show(self, *names):
        for name in names:
            self.fields[name].widget.attrs['style'] = 'display:block;'

    def clean(self):
        cleaned = super().clean()
        config = cleaned.get('test_config')
        if not config:
            return cleaned
        if config.data_type == 'SELECT':
            cleaned['value_text'] = cleaned.get('value_select') or ''
            cleaned['min_value_text'] = cleaned.get('min_value_select') or ''
            cleaned['max_value_text'] = cleaned.get('max_value_select') or ''
            cleaned['value'] = None
            cleaned['min_value'] = None
            cleaned['max_value'] = None
        elif config.data_type == 'TEXT':
            cleaned['value'] = None
            cleaned['min_value'] = None
            cleaned['max_value'] = None
        else:
            cleaned['value_text'] = ''
            cleaned['min_value_text'] = ''
            cleaned['max_value_text'] = ''
            min_val = cleaned.get('min_value')
            max_val = cleaned.get('max_value')
            if min_val is not None and max_val is not None and min_val > max_val:
                raise forms.ValidationError('下限不能大于上限。')
        return cleaned


ItemFormSet = inlineformset_factory(
    QualityStandardVersion, QualityStandardItem,
    form=QualityStandardItemForm, extra=7, can_delete=True,
)

_ITEM_INITIAL_FIELDS = (
    'value', 'value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text',
    'condition', 'remark',
)


def change_item_formset(version, source_items):
    """发起变更的性能行：无主键，避免保存时改到现行版。"""
    extra = len(source_items) + 7
    formset_class = inlineformset_factory(
        QualityStandardVersion, QualityStandardItem,
        form=QualityStandardItemForm, extra=extra, can_delete=True,
    )
    initial = []
    for item in source_items:
        row = {'test_config': item.test_config_id}
        for name in _ITEM_INITIAL_FIELDS:
            row[name] = getattr(item, name)
        initial.append(row)
    return formset_class(
        instance=version, queryset=QualityStandardItem.objects.none(),
        initial=initial, prefix='items',
    )


def posted_change_formset(data, version):
    """提交时按 POST 建行。不带 initial，否则未改动的预填行会被当成没变而丢掉。"""
    return ItemFormSet(
        data, instance=version, queryset=QualityStandardItem.objects.none(), prefix='items',
    )
