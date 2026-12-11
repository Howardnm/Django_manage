from django.contrib import admin

from app_quality.models import (
    QualityConfig, QualityFieldDefinition, QualityStandard, QualityStandardFieldValue,
    QualityStandardItem, QualityStandardVersion,
)


@admin.register(QualityConfig)
class QualityConfigAdmin(admin.ModelAdmin):
    list_display = ('approval_workflow',)

    def has_add_permission(self, request):
        return not QualityConfig.objects.exists()


@admin.register(QualityStandard)
class QualityStandardAdmin(admin.ModelAdmin):
    list_display = ('material', 'standard_type', 'customer', 'created_by', 'updated_at')
    list_filter = ('standard_type',)
    raw_id_fields = ('material', 'customer', 'current_version', 'workflow_instance', 'created_by')


@admin.register(QualityStandardVersion)
class QualityStandardVersionAdmin(admin.ModelAdmin):
    list_display = ('standard', 'version_no', 'status', 'created_by', 'created_at')
    list_filter = ('status',)
    raw_id_fields = ('standard', 'created_by', 'workflow_instance')


@admin.register(QualityStandardItem)
class QualityStandardItemAdmin(admin.ModelAdmin):
    list_display = ('version', 'test_config', 'target_value', 'min_value', 'max_value')
    raw_id_fields = ('version', 'test_config')


@admin.register(QualityFieldDefinition)
class QualityFieldDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'data_type', 'applies_to', 'is_required', 'is_active', 'order')
    list_filter = ('data_type', 'applies_to', 'is_active')


@admin.register(QualityStandardFieldValue)
class QualityStandardFieldValueAdmin(admin.ModelAdmin):
    list_display = ('version', 'field', 'value_number', 'value_text')
    raw_id_fields = ('version', 'field')
