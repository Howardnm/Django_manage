from django import forms
from django.forms import inlineformset_factory

from .models.material import (MaterialLibrary, ApplicationScenario, MaterialDataPoint,
                               TestConfig, TestConfigPackage, MaterialType, MaterialCharacteristic,
                               MaterialProcessingCondition, MetricCategory)
from common_utils.filters import TablerFormMixin
from common_utils.forms import RgbColorWidget


class MaterialForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MaterialLibrary
        fields = '__all__'
        exclude = ['creator']  # 创建人由视图程序化赋值，不渲染到表单
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            # 应用场景多选
            'scenarios': forms.SelectMultiple(attrs={
                'class': 'form-select remote-search tomselect-multi-remote', 
                'data-model': 'scenario'
            }),
            # 特征属性多选
            'characteristics': forms.SelectMultiple(attrs={
                'class': 'form-select remote-search tomselect-multi-remote', 
                'data-model': 'characteristic' 
            }),
            'manufacturer': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：广东基地、武汉基地、昆山基地'}),
            'flammability': forms.Select(attrs={'class': 'form-select'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'sap_material_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'SAP物料编码，如：A01000212345'}),
            # 对外发布开关 (使用 Tabler 的 switch 样式，通过 CSS 控制)
            'is_published': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            # 颜色字段
            'material_color_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：BK001'}),
            'material_color_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：哑光黑、亮白'}),
            'pantone_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：PANTONE 19-4052'}),
            'rgb_value': RgbColorWidget(attrs={'class': 'form-control', 'placeholder': '#FF5733'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['scenarios'].queryset = ApplicationScenario.objects.all()
        self.fields['characteristics'].queryset = MaterialCharacteristic.objects.all()

    def clean(self):
        cleaned = super().clean()
        for name in ('grade_name', 'material_color_code'):
            value = cleaned.get(name)
            if isinstance(value, str):
                cleaned[name] = value.strip()
        return cleaned

    def clean_sap_material_code(self):
        """规范化并预检重复：MySQL 默认排序规则大小写不敏感，Python 侧唯一校验区分大小写。"""
        value = (self.cleaned_data.get('sap_material_code') or '').strip().upper()
        if not value:
            return value
        qs = MaterialLibrary.objects.filter(sap_material_code__iexact=value)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("SAP物料号已存在。")
        return value


def _test_config_pk(value):
    """initial / POST 里的测试项目，统一成主键。模型实例和裸主键都接受。"""
    if not value:
        return None
    if hasattr(value, 'pk'):
        value = value.pk
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class MaterialDataPointForm(TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-select', 'style': 'display:none;'}))
    min_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-min-select no-tomselect', 'style': 'display:none;'}))
    max_value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-max-select no-tomselect', 'style': 'display:none;'}))

    class Meta:
        model = MaterialDataPoint
        fields = ['test_config', 'value', 'value_text', 'min_value', 'max_value', 'min_value_text', 'max_value_text', 'remark']
        widgets = {
            'test_config': forms.Select(attrs={
                'class': 'form-select remote-search', 'data-model': 'test_config',
                'style': 'width: 550px;', 'onchange': 'toggleValueInput(this)',
            }),
            'value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-number'}),
            'value_text': forms.TextInput(attrs={'class': 'form-control value-text', 'style': 'display:none;'}),
            'min_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-min'}),
            'max_value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-max'}),
            'min_value_text': forms.TextInput(attrs={'class': 'form-control value-min-text', 'style': 'display:none;'}),
            'max_value_text': forms.TextInput(attrs={'class': 'form-control value-max-text', 'style': 'display:none;'}),
            'remark': forms.TextInput(attrs={'placeholder': '备注'}),
        }

    def _apply_value_widgets(self, config, value_text, min_value_text, max_value_text):
        """按测试项目的数据类型切换数值 / 文本 / 选项，并回填当前值。

        编辑已有行和新增页导入预填共用。SELECT 不回填的话，clean() 会用空的
        value_select 覆盖 value_text，选项值在保存时被清掉。
        """
        dtype = config.data_type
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
            options = [(opt, opt) for opt in config.get_options_list()]
            for name, current in (
                ('value_select', value_text),
                ('min_value_select', min_value_text),
                ('max_value_select', max_value_text),
            ):
                self.fields[name].choices = options
                self.fields[name].initial = current or ''
                self.fields[name].widget.attrs['data-current-value'] = current or ''
        else:
            # NUMBER: NumberInput 默认可见，隐藏 text/select
            self.fields['value_text'].widget.attrs['style'] = 'display:none;'
            self.fields['min_value_text'].widget.attrs['style'] = 'display:none;'
            self.fields['max_value_text'].widget.attrs['style'] = 'display:none;'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        config_ids = set()
        if self.data:
            config_ids.add(_test_config_pk(self.data.get(self.add_prefix('test_config'))))
        if self.instance and self.instance.pk and self.instance.test_config_id:
            config_ids.add(self.instance.test_config_id)
        # 新增页导入走未保存的 initial，没有 instance.pk。不收进 queryset 的话下拉没有选项。
        initial_config_id = None if self.data else _test_config_pk(
            (self.initial or {}).get('test_config'))
        if initial_config_id:
            config_ids.add(initial_config_id)
        config_ids.discard(None)
        self.fields['test_config'].queryset = (
            TestConfig.objects.filter(pk__in=config_ids).select_related('category')
            if config_ids else TestConfig.objects.none()
        )

        # 所有 select 变体无条件隐藏，仅 SELECT 类型时打开
        self.fields['value_select'].widget.attrs['style'] = 'display:none;'
        self.fields['min_value_select'].widget.attrs['style'] = 'display:none;'
        self.fields['max_value_select'].widget.attrs['style'] = 'display:none;'

        if self.instance and self.instance.pk:
            self._apply_value_widgets(
                self.instance.test_config,
                self.instance.value_text,
                self.instance.min_value_text,
                self.instance.max_value_text,
            )
        elif initial_config_id:
            config = next(
                (item for item in self.fields['test_config'].queryset
                 if item.pk == initial_config_id),
                None,
            )
            if config:
                self._apply_value_widgets(
                    config,
                    self.initial.get('value_text'),
                    self.initial.get('min_value_text'),
                    self.initial.get('max_value_text'),
                )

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


MaterialDataFormSet = inlineformset_factory(MaterialLibrary, MaterialDataPoint, form=MaterialDataPointForm, extra=0, can_delete=True)


# 典型加工条件表单（与材料一对一，编辑时随材料一并保存）


class MaterialProcessingConditionForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MaterialProcessingCondition
        fields = ['melt_temp_value', 'melt_temp_range',
                  'barrel_rear_value', 'barrel_rear_range',
                  'barrel_center_value', 'barrel_center_range',
                  'barrel_front_value', 'barrel_front_range',
                  'mold_temp_value', 'mold_temp_range',
                  'temp_limit_value', 'temp_limit_range',
                  'injection_speed_value', 'injection_speed_range',
                  'pre_dry_value', 'pre_dry_range']
        widgets = {
            # 温度类：典型值/范围分开提示
            'melt_temp_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：220℃'}),
            'melt_temp_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：210℃ - 230℃'}),
            'barrel_rear_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：190℃'}),
            'barrel_rear_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：180℃ - 200℃'}),
            'barrel_center_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：200℃'}),
            'barrel_center_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：190℃ - 210℃'}),
            'barrel_front_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：210℃'}),
            'barrel_front_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：200℃ - 220℃'}),
            'mold_temp_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：60℃'}),
            'mold_temp_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：40℃ - 70℃'}),
            'temp_limit_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：240℃'}),
            'temp_limit_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': ''}),
            # 文本类：提示填写内容而非示例值
            'injection_speed_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：低速到中速'}),
            'injection_speed_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': ''}),
            'pre_dry_value': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '如：80~90℃, 3h'}),
            'pre_dry_range': forms.TextInput(attrs={'class': 'form-control', 'placeholder': ''}),
        }


class MaterialTypeForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MaterialType
        fields = ['name', 'classification', 'description']
        widgets = {
            'classification': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }


class MetricCategoryForm(TablerFormMixin, forms.ModelForm):
    """测试分类管理表单"""
    class Meta:
        model = MetricCategory
        fields = ['name', 'order']


class ApplicationScenarioForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ApplicationScenario
        fields = ['name', 'requirements']
        widgets = {
            'requirements': forms.Textarea(attrs={'rows': 3, 'placeholder': '例如：耐高温、抗冲击...'}),
        }

# 特征属性表单
class MaterialCharacteristicForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MaterialCharacteristic
        fields = ['name', 'description']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3, 'placeholder': '填写该特征的详细描述...'}),
        }


class TestConfigPackageForm(TablerFormMixin, forms.ModelForm):
    """组合包只编辑名称。测试项目由页面上的勾选提交，视图里写入 M2M。"""
    class Meta:
        model = TestConfigPackage
        fields = ['name']


class TestConfigForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = TestConfig
        fields = ['category', 'name', 'name_en', 'standard', 'condition', 'unit', 'order', 'data_type', 'options_config']
        widgets = {
            'category': forms.Select(attrs={'class': 'form-select'}),
            'name_en': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如: Tensile Strength'}),
            'order': forms.NumberInput(attrs={'placeholder': '排序权重，越小越靠前'}),
            'data_type': forms.Select(attrs={'class': 'form-select'}),
            'options_config': forms.Textarea(attrs={'rows': 2, 'placeholder': '仅当类型为选择时有效，用逗号分隔，如: V-0,V-1,HB'}),
        }
