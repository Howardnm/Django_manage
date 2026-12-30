from django.apps import AppConfig

class AppMaterialConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'app_material'
    verbose_name = '材料库'

    def ready(self):
        # 挂载材料库缓存失效信号
        import app_material.signals  # noqa: F401

        # 注册自动补全（供 common_utils MaterialAutocompleteView 使用）
        from common_utils.autocomplete_registry import register_autocomplete, make_autocomplete_access_filter
        from app_material.mixins import MaterialAccessMixin
        from app_material.models.material import (MaterialLibrary, ApplicationScenario, TestConfig,
                                                  MaterialCharacteristic, MaterialType)
        from django.db.models import Prefetch

        from common_utils.text_search import text_q

        def _material_label(m):
            from app_material.utils.search_picker_config import format_material_choice_label
            return format_material_choice_label(m.grade_name, m.sap_material_code)

        register_autocomplete('material',
            lambda q: text_q(
                MaterialLibrary.objects.only('pk', 'grade_name', 'manufacturer', 'sap_material_code'),
                q, 'grade_name', 'manufacturer'),
            lambda m: {'value': m.pk, 'text': _material_label(m)},
            'material_detail',
            access_filter=make_autocomplete_access_filter(MaterialAccessMixin),
        )

        def _filter_material_import(qs, params):
            """material_import 选择器的具名筛选字段（多字段搜索模式）。

            前端只发送非空字段，因此缺省即不过滤（等价于浏览全部）。
            """
            grade_name = params.get('grade_name', '').strip()
            if grade_name:
                qs = text_q(qs, grade_name, 'grade_name')
            manufacturer = params.get('manufacturer', '').strip()
            if manufacturer:
                qs = text_q(qs, manufacturer, 'manufacturer')
            category_id = params.get('category_id', '').strip()
            if category_id.isdigit():
                qs = qs.filter(category_id=category_id)
            return qs

        # 搜索选择器表格里 M2M 列表列的展示长度上限（超出截断加省略号）
        M2M_LIST_CAP = 20

        def _join_names(manager, cap=M2M_LIST_CAP):
            """把 M2M 名称拼成表格单元格文本，超长截断。

            表格带 text-nowrap，多值全量展开会把表格撑得很宽，故限制展示长度。
            """
            names = [obj.name for obj in manager.all()]
            text = '、'.join(names)
            if len(text) > cap:
                text = text[:cap] + '…'
            return text

        # 导入数据选择器专用：与 'material' 同源查询，但额外吐出表格列所需字段。
        # 单独注册一个 key，避免改动 'material' 的契约（app_project/forms.py 的远程搜索在用它）。
        register_autocomplete('material_import',
            lambda q: text_q(MaterialLibrary.objects.only(
                'pk', 'grade_name', 'manufacturer',
                'sap_material_code', 'material_color_name',
            ).prefetch_related('characteristics', 'scenarios'),
                q, 'grade_name', 'manufacturer'),
            lambda m: {
                'value': m.pk,
                'text': _material_label(m),
                'grade_name': m.grade_name,
                'manufacturer': m.manufacturer,
                'sap_material_code': m.sap_material_code,
                'material_color_name': m.material_color_name,
                'characteristics': _join_names(m.characteristics),
                'scenarios': _join_names(m.scenarios),
            },
            'material_detail',
            access_filter=make_autocomplete_access_filter(MaterialAccessMixin),
            filter_fn=_filter_material_import,
        )

        def _filter_material_project(qs, params):
            """项目表单成品材料选择器的具名筛选（SAP / 牌号 / 材料类型，AND）。"""
            sap_material_code = params.get('sap_material_code', '').strip()
            if sap_material_code:
                qs = text_q(qs, sap_material_code, 'sap_material_code')
            grade_name = params.get('grade_name', '').strip()
            if grade_name:
                qs = text_q(qs, grade_name, 'grade_name')
            category_id = params.get('category_id', '').strip()
            if category_id.isdigit():
                qs = qs.filter(category_id=category_id)
            return qs

        def _join_all_names(manager):
            return '、'.join(obj.name for obj in manager.all())

        def _format_material_project(m):
            from app_material.utils.search_picker_config import format_material_choice_label
            return {
                'value': m.pk,
                'text': format_material_choice_label(m.grade_name, m.sap_material_code),
                'grade_name': m.grade_name,
                'manufacturer': m.manufacturer or '-',
                'sap_material_code': m.sap_material_code,
                'category_name': m.category.name,
                'flammability': m.flammability or '-',
                'material_color_name': m.material_color_name or '-',
                'pantone_code': m.pantone_code or '-',
                'rgb_value': m.rgb_value or '-',
                'characteristics': _join_all_names(m.characteristics) or '-',
                'scenarios': _join_all_names(m.scenarios) or '-',
                'is_published': '已发布' if m.is_published else '未发布',
                'creator_name': m.creator.username if m.creator_id else '-',
            }

        def _build_material_project(q):
            """多字段模式不传 q，空关键词不再拼 LIKE '%%'，避免全表扫描。

            select_related 带出类型名和创建人；M2M 用 prefetch，一页固定 2 条，
            不随行数增长。only 丢掉特性描述和用户表里用不到的列。
            """
            qs = MaterialLibrary.objects.select_related('category', 'creator').prefetch_related(
                Prefetch('characteristics', queryset=MaterialCharacteristic.objects.only('id', 'name')),
                Prefetch('scenarios', queryset=ApplicationScenario.objects.only('id', 'name')),
            ).only(
                'grade_name', 'manufacturer', 'sap_material_code', 'flammability',
                'material_color_name', 'pantone_code', 'rgb_value', 'is_published',
                'category__name', 'creator__username',
            )
            q = (q or '').strip()
            if q:
                qs = text_q(qs, q, 'grade_name', 'sap_material_code')
            return qs

        # 项目表单选用成品材料。单独注册，避免改 material / material_import 的契约。
        register_autocomplete('material_project',
            _build_material_project,
            _format_material_project,
            'material_detail',
            access_filter=make_autocomplete_access_filter(MaterialAccessMixin),
            filter_fn=_filter_material_project,
        )

        # 材料类型：供搜索选择器的 remote-select 筛选字段使用
        register_autocomplete('material_type',
            lambda q: text_q(MaterialType.objects.only('pk', 'name'), q, 'name'),
            lambda t: {'value': t.pk, 'text': t.name})

        register_autocomplete('scenario',
            lambda q: text_q(ApplicationScenario.objects.only('pk', 'name'), q, 'name'),
            lambda s: {'value': s.pk, 'text': s.name})

        register_autocomplete('test_config',
            lambda q: text_q(TestConfig.objects.select_related('category').only(
                'pk', 'name', 'standard', 'condition', 'unit', 'category__name',
                'data_type', 'options_config',
            ), q, 'name', 'standard'),
            lambda t: {'value': t.pk,
                'text': f'[{t.category.name}] {t.name} - {t.standard}{f" ({t.condition})" if t.condition else ""}',
                'data_type': t.data_type,
                'options': t.get_options_list(),
                'unit': t.unit})

        register_autocomplete('characteristic',
            lambda q: text_q(MaterialCharacteristic.objects.only('pk', 'name'), q, 'name'),
            lambda c: {'value': c.pk, 'text': c.name})

        # 注册附件配置
        from app_attachment.registry import register_attachment
        from app_attachment.configs import AttachmentConfig
        from app_material.models.material import MaterialLibrary
        from app_material.mixins import MaterialAccessMixin

        register_attachment(AttachmentConfig(
            parent_model=MaterialLibrary,
            access_mixin=MaterialAccessMixin,
            view_permission='app_material.view_materiallibrary',
            add_permission='app_material.add_materiallibrary',
            delete_permission='app_material.change_materiallibrary',
            categories=[
                ('TDS', 'TDS 技术数据表'),
                ('MSDS', 'MSDS 安全数据表'),
                ('RoHS', 'RoHS 环保报告'),
                ('UL', 'UL 认证'),
                ('REACH', 'REACH 报告'),
                ('COC', 'COC 符合证明'),
                ('SPEC', '产品规格书'),
                ('OTHER', '其他文件'),
                ('BACKGROUND', '背景图'),
            ],
            folder_id_resolver=lambda m: str(m.pk),
        ))

        # 导航背景图：三个维度各一张，只收图片。编辑页挂附件面板，不走 Admin
        background_extensions = ('jpg', 'jpeg', 'png', 'webp')

        def _register_background(model, perm_name):
            register_attachment(AttachmentConfig(
                parent_model=model,
                access_mixin=MaterialAccessMixin,
                view_permission=f'app_material.view_{perm_name}',
                add_permission=f'app_material.add_{perm_name}',
                delete_permission=f'app_material.change_{perm_name}',
                categories=[('BACKGROUND', '导航背景图')],
                max_attachments=1,
                allowed_extensions=background_extensions,
                folder_id_resolver=lambda obj: str(obj.pk),
            ))

        _register_background(ApplicationScenario, 'applicationscenario')
        _register_background(MaterialType, 'materialtype')
        _register_background(MaterialCharacteristic, 'materialcharacteristic')
