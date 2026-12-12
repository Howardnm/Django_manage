"""工艺方案参数预填。

建议路由（本文件不注册）::

    path(
        'orders/process-profiles/<int:pk>/params/',
        ProcessProfileParamsView.as_view(),
        name='trial_process_profile_params',
    )
"""

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.generic import View

from app_process.models import ProcessProfile
from app_trial_production.mixins import TrialOrderWriteAccessMixin
from app_trial_production.views.Autocomplete import visible_process_profiles


class ProcessProfileParamsView(TrialOrderWriteAccessMixin, View):
    """GET：按主键返回工艺方案参数，供工单页换方案时覆盖输入框。

    与自动补全共用 visible_process_profiles，视野外的方案不返回。
    """

    permission_required = 'app_trial_production.view_productionorder'

    def get(self, request, pk):
        profile = get_object_or_404(
            visible_process_profiles(request.user).prefetch_related(
                'machine_links__machine',
                'machine_links__screw_combinations',
            ),
            pk=pk,
        )
        data = {
            'name': profile.name,
            'machine': profile.machine_summary,
            'screw_combination': profile.screw_summary,
        }
        for field_name in ProcessProfile.ALL_PARAM_FIELDS:
            data[field_name] = getattr(profile, field_name)
        return JsonResponse(data)
