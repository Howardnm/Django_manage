import logging

from django.db.models import Case, Count, F, IntegerField, Value, When
from django.views.generic import ListView, View
from django.shortcuts import redirect, get_object_or_404
from django.contrib import messages
from app_trial_production.mixins import ExtrusionTaskAccessMixin
from app_trial_production.models import ExtrusionTask
from app_trial_production.filters import ExtrusionTaskFilter
from app_trial_production.services import ExtrusionTaskService

from common_utils.state_machine import InvalidStateTransition

logger = logging.getLogger(__name__)


class ExtrusionTaskListView(ExtrusionTaskAccessMixin, ListView):
    """挤出任务列表"""
    permission_required = 'app_trial_production.view_extrusiontask'
    model = ExtrusionTask
    template_name = 'apps/app_trial_production/extrusion/list.html'
    context_object_name = 'tasks'
    paginate_by = 20

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            qs = self.model.objects.all()
        qs = qs.select_related(
            'production_order', 'production_order__project',
            'production_order__production_base',
            'operator',
        ).annotate(
            formula_count=Count('production_order__formula_details'),
        ).filter(
            production_order__extrusion_scheduled_date__isnull=False,
            production_order__status__in=[
                'ACCEPTED', 'EXTRUDING', 'INJECTION_MOLDING', 'TESTING', 'COMPLETED',
            ],
        )

        self.filter = ExtrusionTaskFilter(self.request.GET, queryset=qs)
        qs = self.filter.qs
        if not self.request.GET.get('sort'):
            qs = qs.annotate(
                _status_rank=Case(
                    When(status=ExtrusionTask.Status.PENDING, then=Value(0)),
                    When(status=ExtrusionTask.Status.IN_PROGRESS, then=Value(1)),
                    When(status=ExtrusionTask.Status.COMPLETED, then=Value(2)),
                    default=Value(9),
                    output_field=IntegerField(),
                ),
            ).order_by(
                '_status_rank',
                F('production_order__extrusion_scheduled_date').asc(nulls_last=True),
                F('production_order__customer_due_date').asc(nulls_last=True),
                'created_at',
            )
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['filter'] = self.filter
        sort_list = self.request.GET.getlist('sort')
        context['current_sort'] = sort_list[0] if sort_list else ''
        return context


class ExtrusionTaskDetailView(ExtrusionTaskAccessMixin, View):
    """旧的挤出详情地址。工艺参数已在工单详情上展示。"""
    permission_required = 'app_trial_production.view_extrusiontask'

    def get(self, request, pk):
        return redirect('trial_order_detail', pk=pk)


class ExtrusionTaskStartView(ExtrusionTaskAccessMixin, View):
    """开始挤出任务"""
    permission_required = 'app_trial_production.change_extrusiontask'

    def post(self, request, pk):
        task = get_object_or_404(ExtrusionTask, production_order_id=pk)
        self.check_object_permission(task)
        self.check_edit_permission(task)      # 写路径补编辑权
        if task.status != 'PENDING':
            messages.warning(request, '任务状态不允许开始')
            return redirect('trial_order_detail', pk=pk)

        try:
            ExtrusionTaskService.start_task(task, request.user)
            messages.success(request, '挤出任务已开始')
        except InvalidStateTransition as e:
            logger.exception(f"Extrusion start failed: pk={pk}")
            messages.error(request, f'启动挤出任务失败：{e}')
        return redirect('trial_order_detail', pk=pk)


class ExtrusionRecordFormView(ExtrusionTaskAccessMixin, View):
    """旧的记录参数地址。工艺参数改在工单上维护，这里只跳回详情。"""
    permission_required = 'app_trial_production.view_extrusiontask'

    def get(self, request, pk):
        return redirect('trial_order_detail', pk=pk)

    def post(self, request, pk):
        return redirect('trial_order_detail', pk=pk)


