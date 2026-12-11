import re

from django import forms
from django.forms import inlineformset_factory

from app_material.models.material import TestConfig
from app_quality.models import (
    FieldDataType, QualityFieldDefinition, QualityStandard, QualityStandardFieldValue,
    QualityStandardItem, QualityStandardVersion, StandardType,
)
from common_utils.filters import TablerFormMixin

_CODE_RE = re.compile(r'^[a-z][a-z0-9_]{0,39}$')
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
        _limit_choice_queryset(self.fields['material'], data.get('material') or self.initial.get('material'))
        _limit_choice_queryset(self.fields['customer'], data.get('customer') or self.initial.get('customer'))

    def clean(self):
        cleaned = super().clean()
        standard_type = cleaned.get('standard_type')
        customer = cleaned.get('customer')
        material = cleaned.get('material')
        if standard_type == StandardType.INTERNAL:
            cleaned['customer'] = None
        elif standard_type == StandardType.CUSTOMER and not customer:
            self.add_error('customer', '客户标准必须指定客户。')
        if material and standard_type == StandardType.INTERNAL:
            if QualityStandard.objects.filter(material=material, standard_type=StandardType.INTERNAL).exists():
                self.add_error('material', '该成品已有内部标准。')
        if material and customer and standard_type == StandardType.CUSTOMER:
            if QualityStandard.objects.filter(material=material, customer=customer, standard_type=StandardType.CUSTOMER).exists():
                self.add_error('customer', '该成品对这个客户已有标准。')
        return cleaned


class QualityStandardItemForm(TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-select no-tomselect', 'style': 'display:none;'}))
    min_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-min-select no-tomselect', 'style': 'display:none;'}))
    max_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-max-select no-tomselect', 'style': 'display:none;'}))

    class Meta:
        model = QualityStandardItem
        fields = ['test_config', 'target_value', 'target_value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text', 'remark']
        widgets = {
            'test_config': forms.Select(attrs={
                'class': 'form-select remote-search', 'data-model': 'test_config',
                'data-api-url': '/common/api/search/', 'onchange': 'toggleValueInput(this)',
            }),
            'target_value': forms.NumberInput(attrs={'step': '0.001', 'class': 'form-control value-number'}),
            'target_value_text': forms.TextInput(attrs={'class': 'form-control value-text', 'style': 'display:none;'}),
            'min_value': forms.NumberInput(attrs={'step': '0.001', 'class': 'form-control value-min'}),
            'max_value': forms.NumberInput(attrs={'step': '0.001', 'class': 'form-control value-max'}),
            'min_value_text': forms.TextInput(attrs={'class': 'form-control value-min-text', 'style': 'display:none;'}),
            'max_value_text': forms.TextInput(attrs={'class': 'form-control value-max-text', 'style': 'display:none;'}),
            'remark': forms.TextInput(attrs={'placeholder': '备注'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        config_ids = set()
        posted = self.data.get(self.add_prefix('test_config')) if self.data else None
        if posted:
            try:
                config_ids.add(int(posted))
            except (TypeError, ValueError):
                pass
        if self.instance and self.instance.pk and self.instance.test_config_id:
            config_ids.add(self.instance.test_config_id)
        self.fields['test_config'].queryset = TestConfig.objects.filter(pk__in=config_ids) if config_ids else TestConfig.objects.none()

        for name in ('value_select', 'min_value_select', 'max_value_select'):
            self.fields[name].widget.attrs['style'] = 'display:none;'

        config = None
        if self.instance and self.instance.pk and self.instance.test_config_id:
            config = self.instance.test_config
        elif posted:
            config = TestConfig.objects.filter(pk=posted).first()
        if config is not None:
            self._apply_data_type(config)

    def _apply_data_type(self, config):
        dtype = config.data_type
        if dtype == 'TEXT':
            self._hide('target_value', 'min_value', 'max_value')
            self._show('target_value_text', 'min_value_text', 'max_value_text')
        elif dtype == 'SELECT':
            self._hide('target_value', 'target_value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text')
            options = [(opt, opt) for opt in config.get_options_list()]
            for select_name, text_name in (
                ('value_select', 'target_value_text'),
                ('min_value_select', 'min_value_text'),
                ('max_value_select', 'max_value_text'),
            ):
                self.fields[select_name].widget.attrs['style'] = 'display:block;'
                self.fields[select_name].choices = [('', '---------')] + options
                current = getattr(self.instance, text_name, '') if self.instance and self.instance.pk else ''
                if current:
                    self.fields[select_name].initial = current
                    self.fields[select_name].widget.attrs['data-current-value'] = current
        else:
            self._hide('target_value_text', 'min_value_text', 'max_value_text')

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
            cleaned['target_value_text'] = cleaned.get('value_select') or ''
            cleaned['min_value_text'] = cleaned.get('min_value_select') or ''
            cleaned['max_value_text'] = cleaned.get('max_value_select') or ''
            cleaned['target_value'] = None
            cleaned['min_value'] = None
            cleaned['max_value'] = None
        elif config.data_type == 'TEXT':
            cleaned['target_value'] = None
            cleaned['min_value'] = None
            cleaned['max_value'] = None
        else:
            cleaned['target_value_text'] = ''
            cleaned['min_value_text'] = ''
            cleaned['max_value_text'] = ''
            min_val = cleaned.get('min_value')
            max_val = cleaned.get('max_value')
            if min_val is not None and max_val is not None and min_val > max_val:
                raise forms.ValidationError('下限不能大于上限。')
        return cleaned


class QualityFieldValueForm(TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select no-tomselect', 'style': 'display:none;'}))

    class Meta:
        model = QualityStandardFieldValue
        fields = ['value_number', 'value_text']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.instance.field if self.instance and self.instance.field_id else None
        self.fields['value_number'].required = False
        self.fields['value_text'].required = False
        if field is None:
            return
        if field.data_type == FieldDataType.NUMBER:
            self.fields['value_text'].widget.attrs['style'] = 'display:none;'
        elif field.data_type == FieldDataType.SELECT:
            self.fields['value_number'].widget.attrs['style'] = 'display:none;'
            self.fields['value_text'].widget.attrs['style'] = 'display:none;'
            self.fields['value_select'].widget.attrs['style'] = 'display:block;'
            self.fields['value_select'].choices = [('', '---------')] + [(opt, opt) for opt in field.get_options_list()]
            if self.instance.value_text:
                self.fields['value_select'].initial = self.instance.value_text
        else:
            self.fields['value_number'].widget.attrs['style'] = 'display:none;'

    def clean(self):
        cleaned = super().clean()
        field = self.instance.field if self.instance and self.instance.field_id else None
        if field is None:
            return cleaned
        if field.data_type == FieldDataType.SELECT:
            cleaned['value_text'] = cleaned.get('value_select') or ''
            cleaned['value_number'] = None
        elif field.data_type == FieldDataType.TEXT:
            cleaned['value_number'] = None
        else:
            cleaned['value_text'] = ''
        return cleaned


ItemFormSet = inlineformset_factory(
    QualityStandardVersion, QualityStandardItem,
    form=QualityStandardItemForm, extra=0, can_delete=True,
)
FieldValueFormSet = inlineformset_factory(
    QualityStandardVersion, QualityStandardFieldValue,
    form=QualityFieldValueForm, extra=0, can_delete=False,
)


class QualityFieldDefinitionForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = QualityFieldDefinition
        fields = ['name', 'code', 'data_type', 'applies_to', 'options', 'unit', 'order', 'is_required', 'is_active']
        widgets = {
            'options': forms.Textarea(attrs={'rows': 2}),
        }

    def clean_code(self):
        code = (self.cleaned_data.get('code') or '').strip()
        if not _CODE_RE.match(code):
            raise forms.ValidationError('编码须以小写字母开头，只含小写字母、数字和下划线。')
        return code

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('data_type') == FieldDataType.SELECT and not (cleaned.get('options') or '').strip():
            self.add_error('options', '选择类型必须填写选项。')
        instance = self.instance
        if not instance.pk or not instance.is_referenced:
            return cleaned
        if 'code' in cleaned and cleaned['code'] != instance.code:
            self.add_error('code', '已被版本引用，不能修改编码。')
        if 'data_type' in cleaned and cleaned['data_type'] != instance.data_type:
            self.add_error('data_type', '已被版本引用，不能修改数据类型。')
        return cleaned
