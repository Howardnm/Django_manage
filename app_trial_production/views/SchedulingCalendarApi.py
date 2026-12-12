import logging

from django.http import JsonResponse
from django.views import View

from app_trial_production.mixins import TrialOrderListAccessMixin
from app_trial_production.models import ProductionOrder
from app_trial_production.services.extrusion_service import (
    build_extrusion_calendar_events, production_base_id_from_request,
)

logger = logging.getLogger(__name__)


class SchedulingCalendarEventsView(TrialOrderListAccessMixin, View):
    """试验排产中心 — 只读排产日历事件数据 API（GET only，无写操作）。

    L1/L2: TrialOrderListAccessMixin (module_code='trial_production.dashboard') 从 DB 读取。
    事件只含当前用户项目视野内的工单。
    """

    permission_required = 'app_trial_production.view_productionorder'

    def get(self, request):
        visible = self.apply_isolation(ProductionOrder.objects.all())
        events = build_extrusion_calendar_events(
            request.GET.get('start', ''),
            request.GET.get('end', ''),
            production_base_id_from_request(request),
            queryset=visible,
        )
        return JsonResponse(events, safe=False)
