from django import forms
from django.db.models import Q
from django.forms import BaseInlineFormSet, inlineformset_factory
from common_utils.filters import TablerFormMixin
from .models import MachineModel, ScrewCombination, ProcessProfile, ProcessProfileMachine


# 1. 机台型号表单
class MachineModelForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = MachineModel
        fields = '__all__'
        widgets = {
            'suitable_materials': forms.SelectMultiple(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'rows': 3}),
            'manufacture_date': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        }


# 2. 螺杆组合表单
class ScrewCombinationForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ScrewCombination
        fields = '__all__'
        widgets = {
            'machines': forms.SelectMultiple(attrs={'class': 'form-select'}),
            'suitable_materials': forms.SelectMultiple(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }


# 3. 工艺方案表单。机台与螺杆不在主表上，由 ProcessProfileMachineFormSet 提交。
class ProcessProfileForm(TablerFormMixin, forms.ModelForm):
    class Meta:
        model = ProcessProfile
        exclude = ['creator']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            'qc_check_points': forms.Textarea(attrs={'rows': 3}),
            'material_types': forms.SelectMultiple(attrs={'class': 'form-select tomselect-multi-local'}),
            'cooling_method': forms.Select(attrs={'class': 'form-select'}),
        }


class ProcessProfileMachineForm(TablerFormMixin, forms.ModelForm):
    """一行适用配置。机台远程搜索，螺杆只渲染该机台在螺杆库里已关联的组合。"""

    class Meta:
        model = ProcessProfileMachine
        fields = ['machine', 'screw_combinations']
        widgets = {
            'machine': forms.Select(attrs={
                'class': 'form-select remote-search machine-picker',
                'data-model': 'machinemodel',
                'placeholder': '搜索机台',
            }),
            'screw_combinations': forms.SelectMultiple(attrs={
                'class': 'form-select screw-picker tomselect-multi-local',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['machine'].required = False
        self.fields['screw_combinations'].required = False
        self.fields['machine'].empty_label = '请选择机台'

        if self.data:
            machine_id = self.data.get(self.add_prefix('machine')) or ''
            screw_ids = self.data.getlist(self.add_prefix('screw_combinations'))
            if str(machine_id).isdigit():
                self.fields['machine'].queryset = MachineModel.objects.filter(pk=int(machine_id))
            else:
                self.fields['machine'].queryset = MachineModel.objects.none()
            cond = Q()
            if str(machine_id).isdigit():
                cond |= Q(machines=int(machine_id))
            if screw_ids:
                cond |= Q(pk__in=screw_ids)
            self.fields['screw_combinations'].queryset = (
                ScrewCombination.objects.filter(cond).distinct() if cond else ScrewCombination.objects.none()
            )
            return

        machine_id, selected_ids = self._prefill_ids()
        if machine_id:
            self.fields['machine'].queryset = MachineModel.objects.filter(pk=machine_id)
            self.fields['screw_combinations'].queryset = ScrewCombination.objects.filter(
                Q(machines=machine_id) | Q(pk__in=selected_ids)
            ).distinct()
        else:
            self.fields['machine'].queryset = MachineModel.objects.none()
            self.fields['screw_combinations'].queryset = ScrewCombination.objects.none()

    def _prefill_ids(self):
        """已保存行或导入预填行都要留住已选机台和螺杆，否则下拉是空的。"""
        if self.instance.pk and self.instance.machine_id:
            return self.instance.machine_id, list(
                self.instance.screw_combinations.values_list('pk', flat=True)
            )
        raw_machine = self.initial.get('machine')
        if hasattr(raw_machine, 'pk'):
            raw_machine = raw_machine.pk
        machine_id = int(raw_machine) if str(raw_machine).isdigit() else None
        selected_ids = []
        for screw in self.initial.get('screw_combinations') or []:
            screw_id = screw.pk if hasattr(screw, 'pk') else screw
            if str(screw_id).isdigit():
                selected_ids.append(int(screw_id))
        return machine_id, selected_ids

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        machine = cleaned.get('machine')
        screws = list(cleaned.get('screw_combinations') or [])
        if not machine:
            if screws:
                self.add_error('machine', '请先选择适用机台')
            elif self.instance.pk:
                cleaned['DELETE'] = True
            return cleaned
        if not screws:
            return cleaned
        valid_ids = set(ScrewCombination.objects.filter(
            pk__in=[screw.pk for screw in screws],
            machines=machine,
        ).values_list('pk', flat=True))
        rejected = [screw for screw in screws if screw.pk not in valid_ids]
        if rejected:
            names = '、'.join(str(screw) for screw in rejected)
            self.add_error('screw_combinations', f'以下螺杆组合不适用于该机台：{names}')
        return cleaned

    def has_changed(self):
        # 空白新增行会因为空选项和 initial=None 被当成已修改，保存时就会插入无机台的行。
        if self.data and not self.instance.pk:
            machine = self.data.get(self.add_prefix('machine'))
            screws = self.data.getlist(self.add_prefix('screw_combinations'))
            if not machine and not screws:
                return False
        return super().has_changed()


class BaseProcessProfileMachineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        seen = set()
        for form in self.forms:
            if not hasattr(form, 'cleaned_data'):
                continue
            if self._should_delete_form(form):
                continue
            machine = form.cleaned_data.get('machine')
            if not machine:
                continue
            if machine.pk in seen:
                form.add_error('machine', '同一方案不能重复选择该机台')
            seen.add(machine.pk)


ProcessProfileMachineFormSet = inlineformset_factory(
    ProcessProfile,
    ProcessProfileMachine,
    form=ProcessProfileMachineForm,
    formset=BaseProcessProfileMachineFormSet,
    extra=1,
    can_delete=True,
)
