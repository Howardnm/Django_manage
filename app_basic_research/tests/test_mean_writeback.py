"""基础研究均值回写页能打开。

矩阵方法是实例方法，不能拿类直接调。
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from app_user.models import ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService

from app_basic_research.models import (
    ResearchCategory, ResearchProject, ResearchProjectNode, ResearchStage,
)
from app_formula.models import LabFormula
from app_material.models import MaterialType

User = get_user_model()


class ResearchMeanWritebackTests(TestCase):
    def setUp(self):
        role = UserRole.objects.create(code='RD_ENGINEER', name='研发')
        group = RoleGroup.objects.create(code='RND', name='研发')
        group.roles.add(role)
        config = ModuleAccessConfig.objects.create(
            module_code='basic_research', module_name='基础研究中心',
            enforce_dept_isolation=False, enforce_group_isolation=False,
            edit_mode='open',
        )
        config.role_groups.add(group)
        IdentityService.invalidate_cache()

        self.user = User.objects.create_user(
            username='research_writer', email='research_writer@test.dev', password='x',
        )
        self.user.user_type = role
        self.user.save()
        perm = Permission.objects.get(
            codename='view_researchproject', content_type__app_label='app_basic_research',
        )
        self.user.user_permissions.add(perm)

        category = ResearchCategory.objects.create(name='配方研究')
        stage = ResearchStage.objects.create(
            category=category, name='实验', order=1, allows_formula=True,
        )
        self.project = ResearchProject.objects.create(
            name='耐热研究', manager=self.user, category=category,
        )
        node = ResearchProjectNode.objects.create(
            project=self.project, stage=stage, round=1, order=1, status='DOING',
        )
        material_type = MaterialType.objects.create(name='PA66基材')
        self.formula = LabFormula.objects.create(
            code='L20261218-01', name='研究配方', material_type=material_type,
            research_project=self.project, research_node=node, creator=self.user,
        )

    def test_get_opens_writeback_page(self):
        self.client.force_login(self.user)
        url = reverse('basic_research_formula_mean_writeback', kwargs={
            'pk': self.project.pk, 'formula_code': self.formula.code,
        })
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'L20261218-01')
        self.assertContains(resp, '测试数据回写')
        back = reverse('basic_research_formula_process', kwargs={'pk': self.project.pk})
        self.assertContains(resp, f'href="{back}"')
        self.assertNotContains(
            resp, reverse('project_formula_process', kwargs={'pk': self.project.pk}),
        )
