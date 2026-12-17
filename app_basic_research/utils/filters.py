from datetime import timedelta

import django_filters
from django.db.models import OuterRef, Q, Subquery
from django import forms
from django.utils import timezone
from app_user.models import WorkGroup
from app_basic_research.models import (
    ResearchProject, ResearchProjectNode, ResearchStage, ResearchCategory, ResearchGrade,
)
from common_utils.filters import TablerFilterMixin, DateRangeFilterMixin
from common_utils.forms import UserPickerWidget

_ACTIVE_NODE_STATUSES = ('PENDING', 'DOING', 'PAUSED')


def filter_research_run_status(queryset, name, value):
    """正常项目 / 已暂停 / 已终止。活跃节点是顺序上第一个未结束节点。"""
    if value == 'terminated':
        return queryset.filter(is_terminated=True)
    active_status = ResearchProjectNode.objects.filter(
        project=OuterRef('pk'),
        status__in=_ACTIVE_NODE_STATUSES,
    ).order_by('order').values('status')[:1]
    queryset = queryset.filter(is_terminated=False).annotate(
        _active_status=Subquery(active_status),
    )
    if value == 'paused':
        return queryset.filter(_active_status='PAUSED')
    if value == 'doing':
        return queryset.exclude(_active_status='PAUSED')
    return queryset


def filter_research_stale_days(queryset, name, value):
    """未终止且未完成，当前未结束节点的更新时间早于 N 天。"""
    if value is None or value < 1:
        return queryset
    cutoff = timezone.now() - timedelta(days=int(value))
    current_updated = Subquery(
        ResearchProjectNode.objects.filter(project=OuterRef('pk'))
        .exclude(status__in=('DONE', 'FAILED', 'TERMINATED'))
        .order_by('order')
        .values('updated_at')[:1]
    )
    return (
        queryset.filter(is_terminated=False, progress_percent__lt=100)
        .annotate(_current_node_updated_at=current_updated)
        .filter(_current_node_updated_at__lt=cutoff)
    )


class ResearchProjectFilter(TablerFilterMixin, DateRangeFilterMixin, django_filters.FilterSet):
    q = django_filters.CharFilter(
        method='filter_search',
        label='搜索',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '搜名称/编号',
        })
    )

    sort = django_filters.OrderingFilter(
        fields=(
            ('created_at', 'created_at'),
            ('name', 'name'),
            ('manager__username', 'manager'),
            ('current_stage', 'stage'),
        ),
        field_labels={
            'created_at': '创建时间',
            'name': '项目名称',
            'current_stage': '当前阶段',
        },
        widget=forms.HiddenInput
    )

    manager = django_filters.CharFilter(
        method='filter_manager',
        label='负责人',
        widget=UserPickerWidget(
            attrs={'placeholder': '点击选择负责人'},
            title='选择负责人',
            multi=False,
        )
    )

    group = django_filters.ModelChoiceFilter(
        queryset=WorkGroup.objects.all(),
        field_name='manager__work_groups',
        label='工作组',
        empty_label='所有组',
        widget=forms.Select(attrs={'class': 'form-select', 'placeholder': '工作组'})
    )

    category = django_filters.ModelChoiceFilter(
        queryset=ResearchCategory.objects.filter(is_active=True),
        label='分类',
        widget=forms.HiddenInput(),
    )

    grade = django_filters.ModelChoiceFilter(
        queryset=ResearchGrade.objects.filter(is_active=True),
        label='项目等级',
        empty_label='所有等级',
        widget=forms.Select(attrs={'class': 'form-select', 'placeholder': '项目等级'}),
    )

    stage = django_filters.ModelChoiceFilter(
        queryset=ResearchStage.objects.filter(is_active=True).select_related('category'),
        field_name='current_stage',
        label='当前阶段',
        empty_label='所有阶段',
        widget=forms.Select(attrs={'class': 'form-select', 'placeholder': '当前阶段'})
    )

    run_status = django_filters.ChoiceFilter(
        method=filter_research_run_status,
        choices=(
            ('doing', '正常项目'),
            ('paused', '已暂停'),
            ('terminated', '已终止'),
        ),
        label='项目状态',
        empty_label='项目状态',
        widget=forms.Select(attrs={'class': 'form-select', 'placeholder': '项目状态'}),
    )

    stale_days = django_filters.NumberFilter(
        method=filter_research_stale_days,
        label='项目停滞天数',
        widget=forms.NumberInput(attrs={
            'class': 'form-control',
            'placeholder': '项目停滞天数',
            'min': '1',
            'step': '1',
        }),
    )

    class Meta:
        model = ResearchProject
        fields = [
            'q', 'manager', 'group', 'category', 'grade',
            'stage', 'run_status', 'stale_days', 'start_date', 'end_date',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        category = self.data.get('category') if self.data is not None else None
        if category and str(category).isdigit():
            self.filters['stage'].queryset = ResearchStage.objects.filter(
                is_active=True, category_id=category,
            ).select_related('category')

    def filter_manager(self, queryset, name, value):
        if not value:
            return queryset
        try:
            return queryset.filter(manager_id=int(value))
        except (ValueError, TypeError):
            return queryset

    def filter_search(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.filter(
            Q(name__icontains=value) |
            Q(code__icontains=value) |
            Q(manager__username__icontains=value) |
            Q(description__icontains=value)
        )
