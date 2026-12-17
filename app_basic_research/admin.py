from django.contrib import admin

from .models import ResearchCategory, ResearchGrade, ResearchProject, ResearchProjectNode, ResearchStage


class ResearchStageInline(admin.TabularInline):
    model = ResearchStage
    extra = 0
    fields = (
        'name', 'order', 'is_active',
        'allows_iteration', 'counts_progress', 'allows_formula',
    )
    ordering = ('order',)


@admin.register(ResearchCategory)
class ResearchCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'order', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name',)
    inlines = [ResearchStageInline]


class ResearchProjectNodeInline(admin.TabularInline):
    model = ResearchProjectNode
    extra = 0
    fields = ('stage', 'round', 'order', 'status', 'remark', 'updated_at')
    readonly_fields = ('updated_at',)
    ordering = ('order',)


@admin.register(ResearchGrade)
class ResearchGradeAdmin(admin.ModelAdmin):
    list_display = ('name', 'factor', 'order', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name',)
    list_editable = ('factor', 'order', 'is_active')


@admin.register(ResearchProject)
class ResearchProjectAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'name', 'category', 'grade', 'manager', 'current_stage',
        'progress_percent', 'is_terminated', 'created_at',
    )
    list_filter = ('category', 'grade', 'is_terminated', 'created_at', 'manager')
    search_fields = ('name', 'code', 'manager__username', 'description')
    readonly_fields = (
        'code', 'created_at', 'current_stage', 'progress_percent',
        'is_terminated', 'latest_remark',
    )
    inlines = [ResearchProjectNodeInline]

    fieldsets = (
        ('基本信息', {'fields': ('name', 'code', 'category', 'grade', 'manager', 'description')}),
        ('进度概览 (自动更新)', {
            'fields': (
                'current_stage', 'progress_percent', 'is_terminated',
                'latest_remark', 'created_at',
            ),
        }),
    )


@admin.register(ResearchProjectNode)
class ResearchProjectNodeAdmin(admin.ModelAdmin):
    list_display = ('project', 'stage', 'round', 'order', 'status', 'updated_at')
    list_filter = ('stage', 'status', 'updated_at')
    search_fields = ('project__name', 'remark')
    ordering = ('project', 'order')
