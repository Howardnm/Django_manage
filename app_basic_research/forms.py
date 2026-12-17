from django import forms

from .models import ResearchProject, ResearchProjectNode, ResearchCategory, ResearchGrade
from common_utils.filters import TablerFormMixin


class ResearchProjectForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchProject
        fields = ['name', 'description', 'category', 'grade']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': '请输入基础研究项目名称'}),
            'description': forms.Textarea(attrs={'rows': 5, 'placeholder': '请输入项目背景、目标等详细描述...'}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'grade': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields['category']
        field.queryset = ResearchCategory.objects.filter(is_active=True)
        field.empty_label = '请选择分类'
        if self.instance and self.instance.pk:
            field.disabled = True
            field.queryset = ResearchCategory.objects.filter(pk=self.instance.category_id)

        grade = self.fields['grade']
        active_grades = ResearchGrade.objects.filter(is_active=True)
        if self.instance and self.instance.pk and self.instance.grade_id:
            grade.queryset = active_grades | ResearchGrade.objects.filter(pk=self.instance.grade_id)
        else:
            grade.queryset = active_grades
        grade.empty_label = '未选择'
        grade.required = False


# 确保 ResearchProjectNodeUpdateForm 也继承 TablerFormMixin
class ResearchProjectNodeUpdateForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ResearchProjectNode
        fields = ['status', 'remark']
        widgets = {
            'status': forms.Select(attrs={'class': 'form-select'}),
            'remark': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': '状态为已完成时必填。'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hidden = {'FAILED', 'TERMINATED'}
        current = self.instance.status if self.instance and self.instance.pk else None
        if current in hidden:
            self.fields['status'].choices = [
                (value, label) for value, label in ResearchProjectNode.STATUS_CHOICES if value == current
            ]
            self.fields['status'].disabled = True
        else:
            self.fields['status'].choices = [
                (value, label) for value, label in ResearchProjectNode.STATUS_CHOICES if value not in hidden
            ]

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get('status')
        remark = (cleaned.get('remark') or '').strip()
        if status == 'DONE' and not remark:
            self.add_error('remark', '状态为已完成时必须填写备注')
        elif 'remark' in cleaned:
            cleaned['remark'] = remark
        return cleaned
