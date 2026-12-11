from django.apps import AppConfig


class AppQualityConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_quality'
    verbose_name = '成品质量标准'

    def ready(self):
        from django.core.exceptions import PermissionDenied

        from app_material.models.material import MaterialLibrary
        from app_quality.mixins import QualityAccessMixin
        from app_repository.models import Customer
        from common_utils.autocomplete_registry import register_autocomplete
        from common_utils.text_search import text_q

        def _quality_reader(user, queryset):
            """只校验质量模块准入，不按材料库或客户库的归属再滤一遍。"""
            if not QualityAccessMixin.user_has_access(user):
                raise PermissionDenied
            return queryset

        register_autocomplete(
            'quality_material',
            lambda q: text_q(
                MaterialLibrary.objects.only('pk', 'grade_name', 'sap_material_code'),
                q, 'grade_name', 'sap_material_code'),
            lambda material: {
                'value': material.pk,
                'text': f'{material.grade_name} ({material.sap_material_code})' if material.sap_material_code else material.grade_name,
            },
            'material_detail',
            access_filter=_quality_reader,
        )
        register_autocomplete(
            'quality_customer',
            lambda q: text_q(
                Customer.objects.only('pk', 'customer_code', 'company_name', 'short_name'),
                q, 'company_name', 'short_name', 'customer_code'),
            lambda customer: {'value': customer.pk, 'text': str(customer)},
            'repo_customer_detail',
            access_filter=_quality_reader,
        )
