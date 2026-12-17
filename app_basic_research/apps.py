from django.apps import AppConfig


class AppBasicResearchConfig(AppConfig):
    name = 'app_basic_research'
    verbose_name = '基础研究项目'

    def ready(self):
        import app_basic_research.utils.signals

        # 注册自动补全
        from common_utils.autocomplete_registry import register_autocomplete, make_autocomplete_access_filter
        from app_basic_research.mixins import BasicResearchAccessMixin
        from app_basic_research.models import ResearchProject
        from common_utils.text_search import text_q

        register_autocomplete('research_project',
            lambda q: text_q(
                ResearchProject.objects.only('pk', 'code', 'name'), q, 'code', 'name'),
            lambda r: {'value': r.pk, 'text': f'{r.code} {r.name}'},
            access_filter=make_autocomplete_access_filter(BasicResearchAccessMixin),
        )

        # 注册附件配置
        from app_attachment.registry import register_attachment
        from app_attachment.configs import AttachmentConfig
        from app_basic_research.models import ResearchProject
        from app_basic_research.mixins import BasicResearchAccessMixin

        register_attachment(AttachmentConfig(
            parent_model=ResearchProject,
            access_mixin=BasicResearchAccessMixin,
            view_permission='app_basic_research.view_researchproject',
            add_permission='app_basic_research.change_researchproject',
            delete_permission='app_basic_research.change_researchproject',
            categories=[
                ('REPORT', '研究报告'),
                ('DATA', '实验数据'),
                ('LITERATURE', '参考文献'),
                ('OTHER', '其他文件'),
            ],
            folder_id_resolver=lambda p: str(p.pk),
            group_field='node_id',
            group_label='关联研究节点',
            write_requires_edit_permission=True,
            group_choices_resolver=lambda project: [
                (
                    f'node:{n.pk}',
                    n.stage.name + (f' (第{n.round}轮)' if n.round > 1 else ''),
                )
                for n in project.nodes.select_related('stage').order_by('order')
            ],
        ))

        from django.urls import reverse
        from app_workflow.utils import related_object_router
        from app_basic_research.models import ResearchProjectNode

        related_object_router.register(
            ResearchProject,
            url_resolver=lambda obj: reverse('basic_research_detail', kwargs={'pk': obj.pk}),
            display_name_resolver=lambda obj: obj.name,
            person_resolver=lambda obj: obj.manager,
        )
        related_object_router.register(
            ResearchProjectNode,
            url_resolver=lambda obj: reverse('basic_research_detail', kwargs={'pk': obj.project_id}),
            display_name_resolver=lambda obj: str(obj),
            person_resolver=lambda obj: obj.project.manager,
        )