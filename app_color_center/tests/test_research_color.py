"""基础研究工单在配色中心的入口与配色页。

商业项目工单走 color_center:project。基础研究工单没有 project，
列表按钮和项目列表都要落到 color_center:research_project。
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from app_user.models import Department, ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService

from app_basic_research.models import (
    ResearchCategory, ResearchProject, ResearchProjectNode, ResearchStage,
)
from app_color_center.models import ColorMatchingTask
from app_formula.models import LabFormula, ColorPowderBOM
from app_material.models import MaterialType
from app_raw_material.models import RawMaterial, RawMaterialType
from app_trial_production.models import ProductionOrder, ProductionOrderFormulaDetail

User = get_user_model()


def _grant(user, *codenames):
    perms = Permission.objects.filter(
        codename__in=codenames, content_type__app_label='app_color_center')
    user.user_permissions.add(*perms)


class ResearchColorTests(TestCase):
    def setUp(self):
        self.color_op = UserRole.objects.create(code='COLOR_OP', name='配色操作员')
        color_group = RoleGroup.objects.create(
            code='Color_Center_Operators', name='配色中心操作员组')
        color_group.roles.add(self.color_op)

        read_cfg = ModuleAccessConfig.objects.create(
            module_code='color_center', module_name='材料配色中心',
            enforce_dept_isolation=False, enforce_group_isolation=False,
            edit_mode='open',
        )
        read_cfg.role_groups.add(color_group)
        read_cfg.bypass_role_groups.add(color_group)
        IdentityService.invalidate_cache()

        self.dept = Department.objects.create(name='配色一部')
        self.writer = self._make_user(
            'writer', 'view_colormatchingtask', 'change_colormatchingtask')

        self.category = ResearchCategory.objects.create(name='配方研究')
        self.later_stage = ResearchStage.objects.create(
            category=self.category, name='实验', order=2, allows_formula=True)
        self.stage = ResearchStage.objects.create(
            category=self.category, name='立项', order=1, allows_formula=True)

        self.project = ResearchProject.objects.create(
            name='耐热研究', manager=self.writer, category=self.category)
        self.node = ResearchProjectNode.objects.create(
            project=self.project, stage=self.stage, round=2, order=1, status='DOING')
        later_node = ResearchProjectNode.objects.create(
            project=self.project, stage=self.later_stage, round=1, order=2, status='PENDING')

        mt = MaterialType.objects.create(name='PA66基材')
        self.formula = LabFormula.objects.create(
            code='RS-F-001', name='研究配方', material_type=mt,
            research_project=self.project, research_node=self.node, creator=self.writer)
        LabFormula.objects.create(
            code='RS-F-002', name='后阶段配方', material_type=mt,
            research_project=self.project, research_node=later_node, creator=self.writer)

        self.order = ProductionOrder.objects.create(
            creator=self.writer, code='RS-O-001', trial_code=self.formula.code,
            quantity_planned=100, status=ProductionOrder.Status.EXTRUDING,
            research_project=self.project, research_node=self.node)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.formula,
            planned_quantity=100, needs_color_matching=True)
        ColorMatchingTask.objects.create(
            production_order=self.order, status=ColorMatchingTask.Status.PENDING)

        raw_type = RawMaterialType.objects.create(name='色粉', code='PIGMENT', order=1)
        self.raw = RawMaterial.objects.create(
            name='炭黑', model_name='CB-01', category=raw_type)

        bare = ResearchProject.objects.create(
            name='没有配方', manager=self.writer, category=self.category)
        self.bare_pk = bare.pk

    def _make_user(self, username, *perms):
        user = User.objects.create_user(
            username=username, email=f'{username}@test.dev', password='x')
        user.user_type = self.color_op
        user.department = self.dept
        user.save()
        if perms:
            _grant(user, *perms)
        return user

    def _page_url(self, project=None):
        return reverse(
            'color_center:research_project', args=[(project or self.project).pk])

    def _save_url(self, project=None):
        return reverse(
            'color_center:research_project_save', args=[(project or self.project).pk])

    def test_task_list_links_research_order(self):
        self.client.force_login(self.writer)
        resp = self.client.get(reverse('color_center:list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '填写配色')
        self.assertContains(resp, self._page_url())
        self.assertContains(resp, f'stage={self.stage.pk}')
        self.assertContains(resp, 'round=2')
        self.assertContains(resp, f'formula_id={self.formula.pk}')

    def test_task_search_matches_research_project_name(self):
        self.client.force_login(self.writer)
        resp = self.client.get(reverse('color_center:list'), {'q': '耐热研究'})
        self.assertContains(resp, 'RS-O-001')
        resp = self.client.get(reverse('color_center:list'), {'q': '不存在的项目'})
        self.assertNotContains(resp, 'RS-O-001')

    def test_research_project_list_only_projects_with_formulas(self):
        self.client.force_login(self.writer)
        resp = self.client.get(reverse('color_center:research_project_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '耐热研究')
        self.assertNotContains(resp, '没有配方')
        self.assertContains(resp, '0/1')

    def test_color_page_groups_by_stage_order(self):
        self.client.force_login(self.writer)
        resp = self.client.get(self._page_url(), {
            'stage': self.stage.pk, 'round': 2, 'formula_id': self.formula.pk,
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        tabs = body[body.index('nav-tabs'):body.index('配方列表')]
        self.assertLess(tabs.index('立项'), tabs.index('实验'))
        self.assertContains(resp, 'RS-F-001')
        self.assertContains(resp, self._save_url())

    def test_save_bom_redirects_back_to_research_page(self):
        self.client.force_login(self.writer)
        resp = self.client.post(self._save_url(), {
            'formula_id': self.formula.pk,
            'remark': '研究配色',
            'entries-TOTAL_FORMS': '1',
            'entries-INITIAL_FORMS': '0',
            'entries-MIN_NUM_FORMS': '0',
            'entries-MAX_NUM_FORMS': '1000',
            'entries-0-feeding_port': '1_MAIN',
            'entries-0-weighing_scale': 'D',
            'entries-0-raw_material': str(self.raw.pk),
            'entries-0-percentage': '125',
            'entries-0-pre_mix_order': '0',
            'entries-0-pre_mix_time': '0',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn(self._page_url(), resp.url)
        self.assertIn(f'stage={self.stage.pk}', resp.url)
        self.assertIn('round=2', resp.url)
        self.assertTrue(ColorPowderBOM.objects.filter(formula=self.formula).exists())

    def test_foreign_research_formula_is_denied(self):
        other = ResearchProject.objects.create(
            name='另一个研究', manager=self.writer, category=self.category)
        node = ResearchProjectNode.objects.create(
            project=other, stage=self.stage, round=1, order=1, status='DOING')
        foreign = LabFormula.objects.create(
            code='RS-F-OTHER', name='他项配方', material_type=self.formula.material_type,
            research_project=other, research_node=node, creator=self.writer)

        self.client.force_login(self.writer)
        resp = self.client.post(self._save_url(), {'formula_id': foreign.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('permission_denied'), resp.url)
        self.assertFalse(ColorPowderBOM.objects.filter(formula=foreign).exists())
