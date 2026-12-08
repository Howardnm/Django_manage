"""配方 BOM 粘贴识别。只读，不写库。"""

import json

from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.views import View

from app_formula.mixins import FormulaAccessMixin
from app_formula.services.bom_paste import recognize_bom_paste

_MAX_TEXT = 100_000


class BomPasteRecognizeView(FormulaAccessMixin, View):
    """识别粘贴的 SAP / 名称 / 比例。新增或编辑配方的人都可以调用。"""

    permission_required = []

    def has_permission(self):
        if not super().has_permission():
            return False
        user = self.request.user
        if user.is_superuser:
            return True
        return (
            user.has_perm('app_formula.add_labformula')
            or user.has_perm('app_formula.change_labformula')
        )

    def post(self, request):
        try:
            payload = json.loads(request.body.decode() or '{}')
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'error': '请求格式不正确'}, status=400)
        text = payload.get('text', '')
        if not isinstance(text, str):
            return JsonResponse({'error': '请求格式不正确'}, status=400)
        if len(text) > _MAX_TEXT:
            return JsonResponse({'error': '内容过长'}, status=400)
        try:
            result = recognize_bom_paste(
                text, request.user, group_mode=payload.get('group_mode') is True,
            )
        except PermissionDenied:
            return JsonResponse({'error': '没有原材料查询权限'}, status=403)
        return JsonResponse(result, status=400 if result.get('error') else 200)
