from django import forms
from django.forms import inlineformset_factory

from .models import ResearchProject, ResearchProjectNode, ResearchCategory, ResearchStage
from common_utils.filters import TablerFormMixin


class ResearchProjectForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchProject
        fields = ['name', 'description', 'category']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': '请输入基础研究项目名称'}),
            'description': forms.Textarea(attrs={'rows': 5, 'placeholder': '请输入项目背景、目标等详细描述...'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 只显示启用的分类
        self.fields['category'].queryset = ResearchCategory.objects.filter(is_active=True)


# 确保 ResearchProjectNodeUpdateForm 也继承 TablerFormMixin
class ResearchProjectNodeUpdateForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchProjectNode
        fields = ['status', 'remark']
        widgets = {
            'status': forms.Select(attrs={'class': 'form-select'}),
            'remark': forms.Textarea(attrs={'class': 'form-control', 'rows': 12, 'placeholder': '填写备注信息...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 【修复】如果节点状态是 FAILED，则禁止修改状态，只允许修改备注
        if self.instance and self.instance.status == 'FAILED':
            self.fields['status'].disabled = True


class ResearchCategoryForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchCategory
        fields = ['name', 'code', 'order', 'is_active', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': '例如：新材料探索'}),
            'code': forms.TextInput(attrs={'placeholder': '例如：NEW_MATERIAL'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }


class ResearchStageForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchStage
        fields = [
            'name', 'code', 'order', 'is_active',
            'allows_iteration', 'counts_progress', 'allows_formula', 'description',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': '阶段名称'}),
            'code': forms.TextInput(attrs={'placeholder': '阶段编码'}),
            'description': forms.Textarea(attrs={'rows': 2}),
        }


ResearchStageFormSet = inlineformset_factory(
    ResearchCategory,
    ResearchStage,
    form=ResearchStageForm,
    extra=1,
    can_delete=True,
)
