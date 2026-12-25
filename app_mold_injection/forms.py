from django import forms
from django.forms import formset_factory
from common_utils.filters import TablerFormMixin
from app_mold_injection.models import InjectionTask, MoldRequirementPackage, MoldType


class InjectionCompleteForm(TablerFormMixin, forms.ModelForm):
    """注塑完成表单"""
    class Meta:
        model = InjectionTask
        fields = ['remark']
        widgets = {
            'remark': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


# ---- 模具 ----

class MoldTypeForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MoldType
        fields = ['name', 'mold_code', 'mold_type', 'standard',
                  'specimen_description', 'cavity_count', 'status', 'description']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'mold_code': forms.TextInput(attrs={'class': 'form-control'}),
            'mold_type': forms.Select(attrs={'class': 'form-select'}),
            'standard': forms.Select(attrs={'class': 'form-select'}),
            'specimen_description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'cavity_count': forms.NumberInput(attrs={'class': 'form-control'}),
            'status': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


class MoldPackageForm(TablerFormMixin, forms.ModelForm):
    """组合包只编辑名称。模具和数量由下面的表单集提交。"""
    class Meta:
        model = MoldRequirementPackage
        fields = ['name']


class MoldWithCavitySelect(forms.Select):
    """模具下拉：每个 option 带 data-cavity，供前端显示穴数。"""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value:
            cavity_map = getattr(self, 'cavity_map', {})
            option['attrs']['data-cavity'] = str(cavity_map.get(str(value), '1'))
        return option


class MoldPackageItemForm(forms.Form):
    """组合包编辑表的一行：一个模具和一个数量。数量 0 的行保存时丢掉。"""
    mold = forms.ModelChoiceField(
        queryset=MoldType.objects.none(), required=False, label="模具",
        widget=MoldWithCavitySelect(attrs={'class': 'form-select mold-select'}),
    )
    quantity = forms.IntegerField(
        min_value=0, required=False, initial=0, label="注塑数量",
        widget=forms.NumberInput(attrs={'class': 'form-control form-control-sm qty-input text-center', 'min': '0'}),
    )

    def __init__(self, *args, mold_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = mold_queryset if mold_queryset is not None else MoldType.objects.none()
        self.fields['mold'].queryset = queryset
        self.fields['mold'].widget.cavity_map = {str(mold.pk): mold.cavity_count for mold in queryset}


class BaseMoldPackageItemFormSet(forms.BaseFormSet):
    def __init__(self, *args, mold_queryset=None, **kwargs):
        self.mold_queryset = mold_queryset if mold_queryset is not None else MoldType.objects.none()
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['mold_queryset'] = self.mold_queryset
        return kwargs

    def clean(self):
        if any(self.errors):
            return
        seen = set()
        kept = 0
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get('DELETE'):
                continue
            mold = form.cleaned_data.get('mold')
            quantity = form.cleaned_data.get('quantity') or 0
            if not mold or quantity <= 0:
                continue
            if mold.pk in seen:
                raise forms.ValidationError(f'模具「{mold.name}」重复选择，请检查')
            seen.add(mold.pk)
            kept += 1
        if kept == 0:
            raise forms.ValidationError('请至少填写一个模具的注塑数量')

    def kept_items(self):
        """通过校验后，留下数量大于 0 的 (模具, 数量)。"""
        items = []
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get('DELETE'):
                continue
            mold = form.cleaned_data.get('mold')
            quantity = form.cleaned_data.get('quantity') or 0
            if mold and quantity > 0:
                items.append((mold, quantity))
        return items


MoldPackageItemFormSet = formset_factory(
    MoldPackageItemForm, formset=BaseMoldPackageItemFormSet, extra=0, can_delete=True,
)
