from django.apps import AppConfig


class AppQualityConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_quality'
    verbose_name = '成品质量标准'

    def ready(self):
        from django.core.exceptions import PermissionDenied

        from app_material.models.material import MaterialLibrary, TestConfig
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
            lambda customer: {'value': customer.pk, 'text': customer.company_name},
            'repo_customer_detail',
            access_filter=_quality_reader,
        )
        register_autocomplete(
            'quality_test_config',
            lambda q: text_q(
                TestConfig.objects.select_related('category').only(
                    'pk', 'name', 'standard', 'condition', 'unit', 'category__name',
                    'data_type', 'options_config',
                ),
                q, 'name', 'standard'),
            lambda config: {
                'value': config.pk,
                'text': f'[{config.category.name}] {config.name} - {config.standard}'
                        + (f' ({config.condition})' if config.condition else ''),
                'data_type': config.data_type,
                'options': config.get_options_list(),
                'unit': config.unit or '',
                'standard': config.standard or '',
                'condition': config.condition or '',
            },
        )

        # 审批实例「查看详情」和通知落地页都走这张路由表。流程挂的是版本，不是标准头。
        from django.urls import reverse

        from app_quality.models import QualityStandardVersion
        from app_workflow.utils import related_object_router, workflow_feature_registry

        def _version_detail_url(version):
            url = reverse('quality_standard_detail', kwargs={
                'material_pk': version.standard.material_id,
                'pk': version.standard_id,
            })
            return f'{url}?version={version.pk}'

        related_object_router.register(
            QualityStandardVersion,
            url_resolver=_version_detail_url,
            display_name_resolver=str,
            person_resolver=lambda version: version.created_by,
        )
        # 没有退回后改草稿、再重启同一实例的路径，开了退回发起人改不了。
        workflow_feature_registry.register(QualityStandardVersion, allow_return=False)
