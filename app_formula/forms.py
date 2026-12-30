from types import SimpleNamespace

from django import forms
from django.forms import inlineformset_factory, BaseInlineFormSet
from app_formula.services.alt_groups import (
    MAX_ALT_MEMBERS, AltGroupError, bom_line_sort_key, cluster_alt_groups,
    order_alt_members, validate_alt_rows,
)
from common_utils.filters import TablerFormMixin
from common_utils.forms import RgbColorWidget
from .models import LabFormula, FormulaBOM, FormulaTestResult
from app_process.models import ProcessProfile
from app_material.models import TestConfig
from app_raw_material.models import RawMaterial
from app_basic_research.models import ResearchProject, ResearchProjectNode
from app_project.models import Project, ProjectNode


def _form_sort_key(form, materials):
    raw = materials.get(_coerce_pk(form['raw_material'].value()))
    if raw is None:
        return None
    return bom_line_sort_key(SimpleNamespace(
        raw_material=raw,
        feeding_port=form['feeding_port'].value(),
        weighing_scale=form['weighing_scale'].value(),
    ))


def _coerce_pk(value):
    if value in (None, ''):
        return None
    if hasattr(value, 'pk'):
        value = value.pk
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class _IsInvalidMixin:
    """在 _post_clean 中给有错误的字段添加 is-invalid CSS 类"""
    def _post_clean(self):
        super()._post_clean()
        for field_name in self.errors:
            if field_name in self.fields:
                field = self.fields[field_name]
                cls = field.widget.attrs.get('class', '')
                if 'is-invalid' not in cls:
                    field.widget.attrs['class'] = f'{cls} is-invalid'.strip()


# 1. 配方主表单
class LabFormulaForm(_IsInvalidMixin, TablerFormMixin, forms.ModelForm):
    class Meta:
        model = LabFormula
        fields = ['code', 'name', 'material_type', 'process', 'project', 'project_node', 'research_project', 'research_node', 'is_mature', 'description', 'material_color_name', 'pantone_code', 'rgb_value']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            'material_type': forms.Select(attrs={'class': 'form-select'}),
            'process': forms.HiddenInput(attrs={'class': 'search-picker-value'}),
            'project': forms.Select(attrs={'class': 'form-select'}),
            'project_node': forms.Select(attrs={'class': 'form-select'}),
            'research_project': forms.Select(attrs={'class': 'form-select'}),
            'research_node': forms.Select(attrs={'class': 'form-select'}),
            'is_mature': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'material_color_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：哑光黑、亮白'}),
            'pantone_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '例如：PANTONE 19-4052'}),
            'rgb_value': RgbColorWidget(attrs={'class': 'form-control', 'placeholder': '#FF5733'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # code 字段设为非必填(自动生成)
        self.fields['code'].required = False
        # code 由系统生成，模板只把它渲染成只读文本、从不提交（form.html）。
        # 若不禁用，绑定表单会用空串覆盖实例字段（construct_instance），
        # 进而触发 LabFormula.save() 的单号重生成 —— 配方会脱离原实验单的版本分组。
        self.fields['code'].disabled = True

        # 关联商业项目 & 阶段节点：锁定不可编辑，由项目进度流程控制
        self.fields['project'].disabled = True
        self.fields['project'].required = False
        self.fields['project_node'].disabled = True
        self.fields['project_node'].required = False
        # 基础研究项目和节点同样由流程写入，页面上不改
        self.fields['research_project'].disabled = True
        self.fields['research_project'].required = False
        self.fields['research_node'].disabled = True
        self.fields['research_node'].required = False

        if not self.data:
            instance = kwargs.get('instance')
            initial = kwargs.get('initial', {})

            # 1. 工艺方案：弹窗写入隐藏域。GET 只留当前项，避免把整库拉进校验。
            selected_id = None
            if instance and instance.process_id:
                selected_id = instance.process_id
            elif initial.get('process'):
                selected_id = initial.get('process')
            if selected_id:
                self.fields['process'].queryset = ProcessProfile.objects.filter(pk=selected_id)
            else:
                self.fields['process'].queryset = ProcessProfile.objects.none()

            # 2. 关联商业项目
            if instance and instance.project_id:
                self.fields['project'].queryset = Project.objects.filter(pk=instance.project_id)
            elif 'project' in initial and initial['project']:
                self.fields['project'].queryset = Project.objects.filter(pk=initial['project'])
            else:
                self.fields['project'].queryset = Project.objects.none()

            # 3. 关联项目节点 (按 project 过滤)
            project_id = None
            if instance and instance.project_id:
                project_id = instance.project_id
            elif 'project' in initial and initial['project']:
                project_id = initial['project']

            if instance and instance.project_node_id:
                self.fields['project_node'].queryset = ProjectNode.objects.filter(pk=instance.project_node_id).select_related('project')
            elif project_id:
                self.fields['project_node'].queryset = ProjectNode.objects.filter(
                    project_id=project_id,
                    stage__in=ProjectNode.FORMULA_STAGES
                ).select_related('project')
            else:
                self.fields['project_node'].queryset = ProjectNode.objects.none()

            # 4. 关联基础研究项目
            if instance and instance.research_project_id:
                self.fields['research_project'].queryset = ResearchProject.objects.filter(
                    pk=instance.research_project_id,
                )
            elif initial.get('research_project'):
                self.fields['research_project'].queryset = ResearchProject.objects.filter(
                    pk=initial['research_project'],
                )
            else:
                self.fields['research_project'].queryset = ResearchProject.objects.none()

            if instance and instance.research_node_id:
                self.fields['research_node'].queryset = ResearchProjectNode.objects.filter(
                    pk=instance.research_node_id,
                )
            elif initial.get('research_node'):
                self.fields['research_node'].queryset = ResearchProjectNode.objects.filter(
                    pk=initial['research_node'],
                )
            else:
                self.fields['research_node'].queryset = ResearchProjectNode.objects.none()

            # 6. 客户小试之后的阶段可标记为成熟配方
            node = None
            if instance and instance.pk and instance.project_node_id:
                node = instance.project_node
            elif 'project_node' in initial:
                node_id = initial['project_node']
                if node_id:
                    try:
                        node = ProjectNode.objects.only('stage').get(pk=node_id)
                    except ProjectNode.DoesNotExist:
                        pass

            if node and not node.can_be_mature:
                self.fields['is_mature'].disabled = True
                self.fields['is_mature'].help_text = '仅客户小试之后的阶段可标记为成熟配方'

        self.selected_process = self._lookup_selected_process()

    def _lookup_selected_process(self):
        """只读框要显示方案名称。POST 失败重绘时以提交值为准，不能只用实例上的旧值。"""
        if self.data:
            selected_id = self.data.get(self.add_prefix('process'))
        else:
            selected_id = getattr(self.instance, 'process_id', None)
            if not selected_id and self.initial:
                selected_id = self.initial.get('process')
        pk = _coerce_pk(selected_id)
        if not pk:
            return None
        return ProcessProfile.objects.filter(pk=pk).only('name').first()

    def clean(self):
        cleaned = super().clean()
        project = cleaned.get('project')
        research = cleaned.get('research_project')
        node = cleaned.get('research_node')
        if project and research:
            raise forms.ValidationError('不能同时关联商业项目和基础研究项目')
        if node and research and node.project_id != research.pk:
            raise forms.ValidationError('所选节点不属于该基础研究项目')
        if node and not research:
            raise forms.ValidationError('选择了节点就必须选择基础研究项目')
        return cleaned

    def clean_is_mature(self):
        is_mature = self.cleaned_data.get('is_mature')
        project_node = self.cleaned_data.get('project_node')
        if is_mature and project_node and not project_node.can_be_mature:
            raise forms.ValidationError('仅客户小试之后的阶段可标记为成熟配方，请修改项目阶段节点后再勾选。')
        return is_mature


# 2. BOM 明细表单
class FormulaBOMForm(_IsInvalidMixin, TablerFormMixin, forms.ModelForm):
    class Meta:
        model = FormulaBOM
        fields = [
            'feeding_port', 'weighing_scale', 'raw_material', 'percentage',
            'alt_group', 'alt_strategy', 'alt_priority', 'usage_percent',
            'is_tail', 'is_pre_mix', 'pre_mix_order', 'pre_mix_time',
        ]
        widgets = {
            'feeding_port': forms.Select(attrs={'class': 'form-select'}),
            'weighing_scale': forms.Select(attrs={'class': 'form-select'}),
            'raw_material': forms.Select(attrs={
                'class': 'form-select remote-search',
                'data-model': 'raw_material',
                'data-plant-scope': 'subsidiary',
            }),
            'percentage': forms.NumberInput(attrs={'step': '0.01'}),
            'alt_group': forms.TextInput(attrs={'maxlength': '2', 'class': 'form-control', 'placeholder': 'A'}),
            'alt_strategy': forms.Select(attrs={'class': 'form-select'}),
            'alt_priority': forms.NumberInput(attrs={'min': '1', 'max': str(MAX_ALT_MEMBERS), 'step': '1'}),
            'usage_percent': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'max': '100'}),
        }

    def clean(self):
        cleaned = super().clean()
        cleaned['alt_group'] = (cleaned.get('alt_group') or '').strip().upper()
        return cleaned

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        rm_ids = set()

        # 1. 如果表单已绑定数据 (POST 请求)，从 POST 数据中获取 raw_material 的 ID
        if self.data:
            field_key = self.add_prefix('raw_material')
            val = self.data.get(field_key)
            if val:
                try: rm_ids.add(int(val))
                except ValueError: pass
        
        # 2. 如果表单有实例 (编辑现有 BOM 行)，从实例中获取 raw_material 的 ID
        # self.instance 是当前 BOMForm 对应的 FormulaBOM 对象
        if self.instance and self.instance.pk and self.instance.raw_material_id:
            rm_ids.add(self.instance.raw_material_id)
        
        # 3. 如果表单有初始数据 (例如新增页从实验单导入时传入的 initial)，从 initial 中获取 raw_material 的 ID
        # kwargs['initial'] 包含了当前 FormSet 中单个 Form 的初始数据
        if 'initial' in kwargs and kwargs['initial'] and 'raw_material' in kwargs['initial']:
            raw_material_val = kwargs['initial']['raw_material']
            if raw_material_val:
                # raw_material_val 可能是 RawMaterial 对象，也可能是其 PK
                rm_ids.add(raw_material_val.pk if hasattr(raw_material_val, 'pk') else raw_material_val)

        # 设置 raw_material 字段的 queryset，确保包含所有需要的 RawMaterial 对象
        if rm_ids:
            self.fields['raw_material'].queryset = RawMaterial.objects.filter(pk__in=rm_ids)
        else:
            # 如果没有 raw_material 被选中或初始化，则 queryset 为空
            self.fields['raw_material'].queryset = RawMaterial.objects.none()


# 3. 测试结果表单
class FormulaTestResultForm(_IsInvalidMixin, TablerFormMixin, forms.ModelForm):
    value_select = forms.ChoiceField(choices=[], required=False, widget=forms.Select(attrs={'class': 'form-select value-select', 'style': 'display:none;'}))

    class Meta:
        model = FormulaTestResult
        fields = ['test_config', 'value', 'value_text', 'test_date', 'remark']
        widgets = {
            'test_config': forms.Select(attrs={
                'class': 'form-select remote-search', 'data-model': 'test_config',
                'onchange': 'toggleValueInput(this)',
            }),
            'value': forms.NumberInput(attrs={'step': '0.0001', 'class': 'form-control value-number'}),
            'value_text': forms.TextInput(attrs={'class': 'form-control value-text', 'style': 'display:none;'}),
            'test_date': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
            'remark': forms.TextInput(attrs={'placeholder': '备注'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # 远程搜索只渲染当前选中项。整表 TestConfig 写进页面会随配置变多拖慢打开。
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
        initial_config = (kwargs.get('initial') or {}).get('test_config')
        if initial_config:
            config_ids.add(initial_config.pk if hasattr(initial_config, 'pk') else int(initial_config))
        self.fields['test_config'].queryset = (
            TestConfig.objects.filter(pk__in=config_ids) if config_ids
            else TestConfig.objects.none()
        )
        
        # 如果是编辑状态，且当前数据是文本类型，则显示文本框，隐藏数字框
        if self.instance and self.instance.pk:
            dtype = self.instance.test_config.data_type
            if dtype == 'TEXT':
                self.fields['value'].widget.attrs['style'] = 'display:none;'
                self.fields['value_text'].widget.attrs['style'] = 'display:block;'
            elif dtype == 'SELECT':
                self.fields['value'].widget.attrs['style'] = 'display:none;'
                self.fields['value_text'].widget.attrs['style'] = 'display:none;'
                self.fields['value_select'].widget.attrs['style'] = 'display:block;'
                
                # 动态填充选项
                options = self.instance.test_config.get_options_list()
                self.fields['value_select'].choices = [(opt, opt) for opt in options]
                # 设置初始值
                self.fields['value_select'].initial = self.instance.value_text
                # 将当前值存入 data-current-value 属性，方便前端 JS 读取
                self.fields['value_select'].widget.attrs['data-current-value'] = self.instance.value_text
        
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
                except (TestConfig.DoesNotExist, ValueError):
                    pass

    def clean(self):
        cleaned_data = super().clean()
        test_config = cleaned_data.get('test_config')
        value_select = cleaned_data.get('value_select')
        
        # 如果是选择类型，将选择的值赋给 value_text
        if test_config and test_config.data_type == 'SELECT':
            cleaned_data['value_text'] = value_select
            
        return cleaned_data

class BaseFormulaTestResultFormSet(BaseInlineFormSet):
    def get_queryset(self):
        if not hasattr(self, '_queryset'):
            qs = super().get_queryset()
            if qs.model == FormulaTestResult:
                qs = qs.filter(production_order__isnull=True)
                self._queryset = qs.select_related('test_config', 'test_config__category').order_by(
                    'test_config__category__order',
                    'test_config__order'
                )
            else:
                self._queryset = qs
        return self._queryset

    def _is_form_deleted(self, form):
        """判断 form 是否被标记为删除"""
        # 优先从 cleaned_data 读取
        try:
            return bool(form.cleaned_data.get('DELETE'))
        except AttributeError:
            pass
        # 兜底：直接从原始 POST 数据检查
        try:
            return bool(form.data.get(form.add_prefix('DELETE')))
        except Exception:
            return False

    def clean(self):
        super().clean()
        if any(self.errors):
            return

        # 检查 formset 内部是否有重复的 test_config
        seen_tc_ids = set()
        for form in self.forms:
            if self._is_form_deleted(form):
                continue
            tc = form.cleaned_data.get('test_config')
            if tc:
                if tc.pk in seen_tc_ids:
                    raise forms.ValidationError(
                        '测试项目"%s"在本次提交中重复出现，请删除重复行。' % tc.name
                    )
                seen_tc_ids.add(tc.pk)

        # 补充检查：新增行是否与数据库中已有记录重复
        # Django 的 validate_unique 只检查 formset 内部，不检查与 DB 的冲突
        if self.instance and self.instance.pk:
            deleting_ids = {
                form.instance.pk
                for form in self.forms
                if self.can_delete and self._is_form_deleted(form)
                if form.instance and form.instance.pk
            }
            existing_tc_ids = set(
                FormulaTestResult.objects
                .filter(formula=self.instance, production_order__isnull=True)
                .exclude(pk__in=deleting_ids)
                .values_list('test_config_id', flat=True)
            )
            if existing_tc_ids:
                for form in self.forms:
                    if self._is_form_deleted(form):
                        continue
                    if form.instance and form.instance.pk:
                        continue
                    tc = form.cleaned_data.get('test_config')
                    if tc and tc.pk in existing_tc_ids:
                        raise forms.ValidationError(
                            '测试项目"%s"已存在于此配方中，请勿重复添加。' % tc.name
                        )

class BaseFormulaBOMFormSet(BaseInlineFormSet):
    group_mode = False

    def display_forms(self):
        """模板展示用。保存仍用原来的下标。

        组合料把同一替代组收成一块，块跟代表行走。普通配方只在组内换位。
        """
        group_of = lambda form: form['alt_group'].value()
        priority_of = lambda form: form['alt_priority'].value()
        if not self._display_group_mode():
            return order_alt_members(self.forms, group_of=group_of, priority_of=priority_of)
        materials = self._display_materials()
        return cluster_alt_groups(
            self.forms,
            group_of=group_of,
            priority_of=priority_of,
            sort_key_of=lambda form: _form_sort_key(form, materials),
        )

    def _display_group_mode(self):
        instance = getattr(self, 'instance', None)
        if getattr(instance, 'pk', None) and getattr(instance, 'is_group_mode', False):
            return True
        return bool(self.group_mode)

    def _display_materials(self):
        ids = []
        for form in self.forms:
            raw = _coerce_pk(form['raw_material'].value())
            if raw is not None:
                ids.append(raw)
        if not ids:
            return {}
        return {
            material.pk: material
            for material in RawMaterial.objects.filter(pk__in=ids).select_related('category')
        }

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = []
        for form in self.forms:
            if not getattr(form, 'cleaned_data', None) or form.cleaned_data.get('DELETE'):
                continue
            if not form.cleaned_data.get('raw_material'):
                continue
            rows.append(form.cleaned_data)
        try:
            validate_alt_rows(rows)
        except AltGroupError as exc:
            raise forms.ValidationError(str(exc)) from exc


# 定义 FormSet
FormulaBOMFormSet = inlineformset_factory(
    LabFormula,
    FormulaBOM,
    form=FormulaBOMForm,
    formset=BaseFormulaBOMFormSet,
    extra=0,
    can_delete=True
)

FormulaTestResultFormSet = inlineformset_factory(
    LabFormula,
    FormulaTestResult,
    form=FormulaTestResultForm,
    formset=BaseFormulaTestResultFormSet,
    extra=0,
    can_delete=True
)
