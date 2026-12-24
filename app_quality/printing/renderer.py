"""成品质量标准打印。版式对照纸质《产品标准》表。"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django.db.models import Prefetch
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from app_quality.models import ReleaseType, StandardType
from app_workflow.models import ApprovalHistory
from common_utils.printing.base import BasePrintRenderer, PrintConfig

_DECIMAL = re.compile(r'\d+\.\d+')
_SIGN = re.compile(r'[≥≤＞＜]')
# ≥、≤ 用宋体。≧、≦ 是宋体里的双线，半角 >、< 收成全角。
_CN_SIGNS = str.maketrans({'≧': '≥', '≦': '≤', '>': '＞', '<': '＜'})


def _trim_decimals(text: str) -> str:
    """18.000 印成 18。只动数字，≥、~ 和「报告值」这类文字留着。"""

    def replace(match):
        number = Decimal(match.group(0)).normalize()
        if number == 0:
            return '0'
        return format(number, 'f')

    return _DECIMAL.sub(replace, text)


def _with_sign_font(text: str):
    """比较符号单独用宋体，数字和文字仍走单元格字体。"""
    pieces = []
    last = 0
    for match in _SIGN.finditer(text):
        pieces.append(escape(text[last:match.start()]))
        pieces.append(format_html('<span class="std-sign">{}</span>', match.group()))
        last = match.end()
    pieces.append(escape(text[last:]))
    return mark_safe(''.join(str(piece) for piece in pieces))


class QualityStandardSheetRenderer(BasePrintRenderer):
    """某一版质量标准的 A4 打印页。"""

    template_name = 'apps/app_quality/standard_print.html'
    FORM_CODE = 'ST/(技)表—011(A/1)'
    COMPANY_LOGO_PATH = 'images/saite.png'

    def __init__(self, standard=None, version=None, config: PrintConfig | None = None) -> None:
        super().__init__(config)
        self.standard = standard
        self.version = version

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        standard, version = self.standard, self.version
        if standard is None or version is None:
            return {'standard': None, 'version': None, 'error': '未提供标准版本'}
        customer = standard.customer
        return {
            'standard': standard,
            'version': version,
            'title': '产品标准(出货)' if standard.standard_type == StandardType.CUSTOMER else '产品标准(内控)',
            'form_code': self.FORM_CODE,
            'is_formal': version.release_type == ReleaseType.FORMAL,
            'customer_name': (customer.short_name or customer.company_name) if customer else '',
            'items': self._items(),
            'history': self._history(),
            'company_logo_url': self._logo_url(),
        }

    def _items(self) -> list[dict[str, str]]:
        rows = []
        items = self.version.items.select_related('test_config').order_by(
            'test_config__category__order', 'test_config__order')
        for item in items:
            config = item.test_config
            rows.append({
                'name': config.name,
                'unit': config.unit or '',
                'method': config.standard or '',
                'standard': _with_sign_font(
                    _trim_decimals(item.standard_display or '').translate(_CN_SIGNS)),
                'condition': item.condition or '',
                'remark': item.remark or '',
            })
        return rows

    def _history(self) -> list[dict[str, Any]]:
        versions = (
            self.standard.versions.filter(version_no__lte=self.version.version_no)
            .select_related('created_by', 'workflow_instance')
            .prefetch_related(Prefetch(
                'workflow_instance__history',
                queryset=(
                    ApprovalHistory.objects.filter(action='APPROVE')
                    .select_related('approver')
                    .order_by('timestamp', 'pk')
                ),
                to_attr='approve_rows',
            ))
            .order_by('version_no')
        )
        return [self._history_row(version) for version in versions]

    def _history_row(self, version) -> dict[str, Any]:
        instance = version.workflow_instance
        if instance is None:
            names = []
        elif hasattr(instance, 'approve_rows'):
            names = [self._user_name(row.approver) for row in instance.approve_rows]
        else:
            names = [
                self._user_name(row.approver)
                for row in instance.history.filter(action='APPROVE').select_related('approver').order_by('timestamp', 'pk')
            ]
        names = [name for name in names if name]
        if len(names) > 1:
            reviewer, approver = '、'.join(names[:-1]), names[-1]
        elif len(names) == 1:
            reviewer, approver = '', names[0]
        else:
            reviewer, approver = '', ''
        return {
            'change_reason': version.change_reason or '',
            'version_no': version.version_no,
            'prepared_date': version.created_at.strftime('%Y-%m-%d') if version.created_at else '',
            'prepared_by': self._user_name(version.created_by),
            'reviewer': reviewer,
            'approver': approver,
        }

    @staticmethod
    def _user_name(user) -> str:
        if not user:
            return ''
        return user.get_full_name() or user.username

    def _logo_url(self) -> str:
        from django.contrib.staticfiles.storage import staticfiles_storage
        return staticfiles_storage.url(self.COMPANY_LOGO_PATH)
