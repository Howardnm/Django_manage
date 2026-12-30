from django import forms
from django.forms import inlineformset_factory
from .models import Supplier, RawMaterialType, RawMaterial, RawMaterialProperty
from app_material.models import TestConfig
from django.utils.text import Truncator
from common_utils.filters import TablerFormMixin # 从 common_utils 导入通用的 TablerFormMixin

# 1. 供应商表单
class SupplierForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = Supplier
        fields = '__all__'
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            'product_categories': forms.SelectMultiple(attrs={'class': 'form-select'}),
        }

# 2. 原材料类型表单
class RawMaterialTypeForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = RawMaterialType
        fields = '__all__'
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
        }

# 3. 原材料表单
class RawMaterialForm(TablerFormMixin, forms.ModelForm):
    # 价格不在本表单维护：成交价走 RawMaterialPriceRecord（Admin 内联 / SAP 同步），
    # 最新单价与均价都是由价格记录实时算出来的。
    # （原先这里有个 `latest_price` 声明字段，但它不是模型字段，
    #   form.save() 走 construct_instance 只写模型字段 → 用户填的值一直被静默丢弃。）

    class Meta:
        model = RawMaterial
        # plants 只由 SAP 同步写入。放进表单的话，文员保存时没勾选会把已同步的工厂清掉。
        # created_by 由视图在新建时写入。放进表单且页面不渲染时，每次编辑都会被存成空。
        exclude = ['updated_at', 'plants', 'created_by']
        widgets = {
            'usage_method': forms.Textarea(attrs={'rows': 3}),
            'purchase_date': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'suitable_materials': forms.SelectMultiple(attrs={'class': 'form-select'}),
            # 为供应商字段添加懒加载属性
            'supplier': forms.Select(attrs={'class': 'form-select remote-search', 'data-model': 'supplier'}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].label_from_instance = lambda obj: f"{obj.name} ({Truncator(obj.description).chars(22)})" if obj.description else obj.name

        # 【性能核心优化】
        # 如果没有 data (说明是 GET 请求渲染页面)，则清空 QuerySet，避免渲染成千上万个 option
        # 但是，必须保留 "当前已选" 的那个值，否则页面上显示为空
        if not self.data:
            instance = kwargs.get('instance')

            # 优化供应商字段
            if instance and instance.supplier_id:
                self.fields['supplier'].queryset = Supplier.objects.filter(pk=instance.supplier_id)
            else:
                self.fields['supplier'].queryset = Supplier.objects.none()


# 4. 原材料性能指标行表单
class RawMaterialPropertyForm(TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-select', 'style': 'display:none;'}))
    # no-tomselect 不可省略：TablerFormMixin 用精确类名排除，
    # value-min-select / value-max-select 不在排除名单里，会被追加 form-select-search
    # 并被 TomSelect 接管，导致数据类型切换时的显隐失效
    min_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-min-select no-tomselect', 'style': 'display:none;'}))
    max_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-max-select no-tomselect', 'style': 'display:none;'}))

    class Meta:
        model = RawMaterialProperty
        fields = ['test_config', 'value', 'value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text', 'test_date', 'remark']
        widgets = {
            'test_config': forms.Select(attrs={
                'class': 'form-select remote-search', 'data-model': 'test_config',
                'onchange': 'toggleValueInput(this)',
            }),
            'value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-number'}),
            'value_text': forms.TextInput(attrs={'class': 'form-control value-text', 'style': 'display:none;'}),
            'min_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-min'}),
            'max_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-max'}),
            'min_value_text': forms.TextInput(attrs={'class': 'form-control value-min-text', 'style': 'display:none;'}),
            'max_value_text': forms.TextInput(attrs={'class': 'form-control value-max-text', 'style': 'display:none;'}),
            'test_date': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'remark': forms.TextInput(attrs={'placeholder': '备注'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        config_ids = set()
        if self.data:
            posted = self.data.get(self.add_prefix('test_config'))
            if posted:
                try:
                    config_ids.add(int(posted))
                except (TypeError, ValueError):
                    pass
        if self.instance and self.instance.pk and self.instance.test_config_id:
            config_ids.add(self.instance.test_config_id)
        self.fields['test_config'].queryset = (
            TestConfig.objects.filter(pk__in=config_ids) if config_ids
            else TestConfig.objects.none()
        )

        # 所有 select 变体无条件隐藏，仅 SELECT 类型时打开
        self.fields['value_select'].widget.attrs['style'] = 'display:none;'
        self.fields['min_value_select'].widget.attrs['style'] = 'display:none;'
        self.fields['max_value_select'].widget.attrs['style'] = 'display:none;'

        if self.instance and self.instance.pk:
            dtype = self.instance.test_config.data_type
            if dtype == 'TEXT':
                self.fields['value'].widget.attrs['style'] = 'display:none;'
                self.fields['value_text'].widget.attrs['style'] = 'display:block;'
                self.fields['min_value'].widget.attrs['style'] = 'display:none;'
                self.fields['max_value'].widget.attrs['style'] = 'display:none;'
                self.fields['min_value_text'].widget.attrs['style'] = 'display:block;'
                self.fields['max_value_text'].widget.attrs['style'] = 'display:block;'
            elif dtype == 'SELECT':
                self.fields['value'].widget.attrs['style'] = 'display:none;'
                self.fields['value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['value_select'].widget.attrs['style'] = 'display:block;'
                self.fields['min_value'].widget.attrs['style'] = 'display:none;'
                self.fields['max_value'].widget.attrs['style'] = 'display:none;'
                self.fields['min_value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['max_value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['min_value_select'].widget.attrs['style'] = 'display:block;'
                self.fields['max_value_select'].widget.attrs['style'] = 'display:block;'

                options = self.instance.test_config.get_options_list()
                self.fields['value_select'].choices = [(opt, opt) for opt in options]
                self.fields['value_select'].initial = self.instance.value_text
                self.fields['value_select'].widget.attrs['data-current-value'] = self.instance.value_text
                self.fields['min_value_select'].choices = [(opt, opt) for opt in options]
                self.fields['max_value_select'].choices = [(opt, opt) for opt in options]
                self.fields['min_value_select'].initial = self.instance.min_value_text
                self.fields['max_value_select'].initial = self.instance.max_value_text
            else:
                # NUMBER: NumberInput 默认可见，隐藏 text/select
                self.fields['value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['min_value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['max_value_text'].widget.attrs['style'] = 'display:none;'

        if self.data:
            prefix = self.prefix or ''
            test_config_key = f"{prefix}-test_config" if prefix else "test_config"
            test_config_id = self.data.get(test_config_key)

            if test_config_id:
                try:
                    config = TestConfig.objects.get(pk=test_config_id)
                    if config.data_type == 'SELECT':
                        options = config.get_options_list()
                        self.fields['value_select'].choices = [(opt, opt) for opt in options]
                        self.fields['min_value_select'].choices = [(opt, opt) for opt in options]
                        self.fields['max_value_select'].choices = [(opt, opt) for opt in options]
                except (TestConfig.DoesNotExist, ValueError):
                    pass

    def clean(self):
        cleaned_data = super().clean()
        test_config = cleaned_data.get('test_config')

        if test_config:
            if test_config.data_type == 'SELECT':
                cleaned_data['value_text'] = cleaned_data.get('value_select')
                cleaned_data['min_value_text'] = cleaned_data.get('min_value_select')
                cleaned_data['max_value_text'] = cleaned_data.get('max_value_select')
            # min > max 校验仅对 NUMBER 类型
            if test_config.data_type == 'NUMBER':
                min_val = cleaned_data.get('min_value')
                max_val = cleaned_data.get('max_value')
                if min_val is not None and max_val is not None and min_val > max_val:
                    raise forms.ValidationError("最小值不能大于最大值")

        return cleaned_data

# 定义 FormSet
RawMaterialPropertyFormSet = inlineformset_factory(
    RawMaterial,
    RawMaterialProperty,
    form=RawMaterialPropertyForm,
    extra=0,
    can_delete=True
)


