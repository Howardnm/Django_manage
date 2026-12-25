from django.contrib import admin
from app_mold_injection.models import (
    InjectionTask, MoldRequirement, MoldRequirementFormulaDetail, MoldType,
    MoldRequirementPackage, MoldRequirementPackageItem,
)


class MoldRequirementFormulaDetailInline(admin.TabularInline):
    model = MoldRequirementFormulaDetail
    extra = 0
    fields = ['formula', 'specimen_quantity']


@admin.register(InjectionTask)
class InjectionTaskAdmin(admin.ModelAdmin):
    list_display = ['id', 'production_order', 'status', 'operator', 'created_at']
    list_filter = ['status']
    search_fields = ['production_order__code']


@admin.register(MoldRequirement)
class MoldRequirementAdmin(admin.ModelAdmin):
    list_display = ['id', 'mold', 'production_order', 'injection_task', 'order']
    list_filter = ['mold']
    search_fields = ['mold__name', 'mold__mold_code']
    inlines = [MoldRequirementFormulaDetailInline]


@admin.register(MoldType)
class MoldTypeAdmin(admin.ModelAdmin):
    list_display = ['mold_code', 'name', 'standard', 'cavity_count', 'status']
    list_filter = ['standard', 'mold_type', 'status']
    search_fields = ['mold_code', 'name']


class MoldRequirementPackageItemInline(admin.TabularInline):
    model = MoldRequirementPackageItem
    extra = 0
    fields = ['mold', 'quantity']
    autocomplete_fields = ['mold']


@admin.register(MoldRequirementPackage)
class MoldRequirementPackageAdmin(admin.ModelAdmin):
    list_display = ['name', 'creator', 'updated_at']
    search_fields = ['name', 'creator__username']
    inlines = [MoldRequirementPackageItemInline]
