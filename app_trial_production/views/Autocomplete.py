from django.db.models import Q
from django.http import JsonResponse
from django.views.generic import View

from common_utils.text_search import text_q
from app_trial_production.mixins import RndAccessMixin, TrialProductionAccessMixin


def visible_process_profiles(user):
    """工艺方案：超管全量；有部门则同部门创建人或无创建人；否则仅本人或无创建人。"""
    from app_process.models import ProcessProfile
    qs = ProcessProfile.objects.all()
    if user.is_superuser:
        return qs
    if user.department_id:
        return qs.filter(
            Q(creator__department=user.department) | Q(creator__isnull=True)
        )
    return qs.filter(Q(creator=user) | Q(creator__isnull=True))


class TrialAutocompleteView(TrialProductionAccessMixin, View):
    """TomSelect 自动补全 API。

    总览、挤出列表、项目竞品页共用，不挂工单权限码。
    配方、项目、客户按项目负责人或成员收口；工艺方案走 visible_process_profiles。
    """

    def get(self, request):
        query = request.GET.get('q', '').strip()
        model_name = request.GET.get('model', '')

        # 项目视野门控：L4/L5 都关闭时项目视野不生效，自动补全与列表页保持同一口径。
        # 注意不能改用 self.apply_isolation(qs) —— LabFormula 按项目成员收口，
        # 走 L4 会变成按 creator__department；Customer 没有 owner 字段会 fail-closed。
        gate_on = self.project_visibility_enabled()

        # 空查询时返回前 20 条，支持 TomSelect preload: 'focus' 预加载
        results = []
        if model_name == 'formula':
            from app_formula.models import LabFormula
            qs = LabFormula.objects.filter(name__icontains=query)
            if gate_on and not request.user.is_superuser:
                qs = qs.filter(RndAccessMixin.project_visibility_q(
                    request.user, 'project__')).distinct()
            qs = qs.values('id', 'name')[:20]
            results = [{'id': obj['id'], 'text': obj['name']} for obj in qs]

        elif model_name == 'project':
            from app_project.models import Project
            qs = Project.objects.filter(name__icontains=query)
            if gate_on and not request.user.is_superuser:
                qs = qs.filter(RndAccessMixin.project_visibility_q(request.user)).distinct()
            qs = qs.values('id', 'name')[:20]
            results = [{'id': obj['id'], 'text': obj['name']} for obj in qs]

        elif model_name == 'project_pending':
            # 仅返回有待排产工单的项目（挤出排产工作台专用）
            from app_project.models import Project
            from app_trial_production.models import ProductionOrder
            pending_project_ids = ProductionOrder.objects.filter(
                status='ACCEPTED',
                extrusion_scheduled_date__isnull=True,
            ).values_list('project_id', flat=True).distinct()
            qs = Project.objects.filter(
                pk__in=pending_project_ids,
                name__icontains=query,
            )
            if gate_on and not request.user.is_superuser:
                qs = qs.filter(RndAccessMixin.project_visibility_q(request.user)).distinct()
            qs = qs.values('id', 'name')[:20]
            results = [{'id': obj['id'], 'text': obj['name']} for obj in qs]

        elif model_name == 'process_profile':
            from app_process.models import ProcessProfile
            name_q = request.GET.get('name', '').strip() or query
            process_type = request.GET.get('process_type', '').strip()
            material_type_id = request.GET.get('material_type', '').strip()
            machine_id = request.GET.get('machine', '').strip()
            qs = visible_process_profiles(request.user).prefetch_related(
                'material_types',
                'machine_links__machine',
                'machine_links__screw_combinations',
            )
            if name_q:
                qs = text_q(qs, name_q, 'name')
            if process_type:
                qs = text_q(qs, process_type, 'process_type_name')
            if material_type_id.isdigit():
                qs = qs.filter(material_types__pk=int(material_type_id)).distinct()
            if machine_id.isdigit():
                qs = qs.filter(machine_links__machine_id=int(machine_id)).distinct()
            qs = qs.order_by('name')
            try:
                page = max(int(request.GET.get('page') or 1), 1)
                page_size = min(max(int(request.GET.get('page_size') or 8), 1), 50)
            except (TypeError, ValueError):
                page, page_size = 1, 8
            total = qs.count()
            start = (page - 1) * page_size
            results = []
            for profile in qs[start:start + page_size]:
                results.append({
                    'id': profile.pk,
                    'value': profile.pk,
                    'text': profile.name,
                    'process_type': profile.process_type_name,
                    'materials': '、'.join(t.name for t in profile.material_types.all()),
                    'machine': profile.machine_summary,
                    'screw': profile.screw_summary,
                })
            return JsonResponse({
                'results': results,
                'total': total,
                'page': page,
                'page_size': page_size,
                'has_next': start + page_size < total,
                'has_prev': page > 1,
            })

        elif model_name == 'mold':
            from app_mold_injection.models import MoldType
            qs = MoldType.objects.filter(
                name__icontains=query, status='AVAILABLE'
            ).values('id', 'mold_code', 'name', 'cavity_count')[:20]
            results = [{'id': obj['id'], 'text': f"[{obj['mold_code']}] {obj['name']}", 'cavity_count': obj['cavity_count']} for obj in qs]

        elif model_name == 'test_config':
            from app_material.models import TestConfig
            qs = TestConfig.objects.filter(
                name__icontains=query
            ).values('id', 'name')[:20]
            results = [{'id': obj['id'], 'text': obj['name']} for obj in qs]

        elif model_name == 'customer':
            from app_project.models import Project
            from app_repository.models import Customer
            qs = Customer.objects.filter(
                Q(company_name__icontains=query) | Q(short_name__icontains=query)
            )
            if gate_on and not request.user.is_superuser:
                visible_projects = Project.objects.filter(
                    RndAccessMixin.project_visibility_q(request.user))
                qs = qs.filter(repo_records__project__in=visible_projects).distinct()
            qs = qs.values('id', 'company_name', 'short_name')[:20]
            results = [{'id': obj['id'], 'text': obj['company_name'] or obj['short_name']} for obj in qs]

        return JsonResponse({'results': results})
