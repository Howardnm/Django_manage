from django.apps import AppConfig

class AppProcessConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_process'
    verbose_name = '工艺库'

    def ready(self):
        # 注册自动补全
        from common_utils.autocomplete_registry import register_autocomplete, make_autocomplete_access_filter
        from app_process.mixins import ProcessAccessMixin
        from app_process.models import ProcessProfile
        from common_utils.text_search import text_q

        def _build_process_qs(query):
            qs = ProcessProfile.objects.select_related(
                'machine', 'screw_combination',
            ).prefetch_related('material_types').order_by('name')
            query = (query or '').strip()
            if query:
                qs = text_q(qs, query, 'name')
            return qs

        def _filter_process(qs, params):
            # 搜索弹窗多字段（AND）。TomSelect 只发 q，由 builder 处理，这里忽略空参数。
            name = params.get('name', '').strip()
            if name:
                qs = text_q(qs, name, 'name')
            process_type = params.get('process_type', '').strip()
            if process_type:
                qs = text_q(qs, process_type, 'process_type_name')
            material_type_id = params.get('material_type', '').strip()
            if material_type_id.isdigit():
                qs = qs.filter(material_types__pk=int(material_type_id)).distinct()
            machine_id = params.get('machine', '').strip()
            if machine_id.isdigit():
                qs = qs.filter(machine_id=int(machine_id))
            return qs

        def _format_process(profile):
            return {
                'value': profile.pk,
                'text': profile.name,
                'process_type': profile.process_type_name,
                'materials': '、'.join(t.name for t in profile.material_types.all()),
                'machine': str(profile.machine) if profile.machine_id else '',
                'screw': str(profile.screw_combination) if profile.screw_combination_id else '',
            }

        register_autocomplete('process',
            _build_process_qs,
            _format_process,
            'process_profile_detail',
            access_filter=make_autocomplete_access_filter(ProcessAccessMixin),
            filter_fn=_filter_process,
        )

        # 注册附件配置
        from app_attachment.registry import register_attachment
        from app_attachment.configs import AttachmentConfig
        from app_process.models import ScrewCombination, ProcessProfile
        from app_process.mixins import ProcessAccessMixin

        register_attachment(AttachmentConfig(
            parent_model=ScrewCombination,
            access_mixin=ProcessAccessMixin,
            view_permission='app_process.view_screwcombination',
            add_permission='app_process.add_screwcombination',
            delete_permission='app_process.change_screwcombination',
            categories=[
                ('DRAWING', '螺杆图纸'),
                ('OTHER', '其他文件'),
            ],
            folder_id_resolver=lambda s: str(s.pk),
        ))

        register_attachment(AttachmentConfig(
            parent_model=ProcessProfile,
            access_mixin=ProcessAccessMixin,
            view_permission='app_process.view_processprofile',
            add_permission='app_process.add_processprofile',
            delete_permission='app_process.change_processprofile',
            categories=[
                ('REPORT', '工艺报告'),
                ('DATA', '工艺数据'),
                ('OTHER', '其他文件'),
            ],
            folder_id_resolver=lambda p: str(p.pk),
        ))
