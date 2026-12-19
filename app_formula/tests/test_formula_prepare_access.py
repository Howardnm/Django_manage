"""新增配方页的项目关联跟项目可见性走，不跟「是否项目成员」走。

同组同事能打开项目、也能从进度页点到新增配方，但不能因为没被加进
ProjectMember 就把 session 里的项目清掉。外组且非成员的人仍然清掉，并给出提示。
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from app_material.models import MaterialLibrary, MaterialType
from app_project.models import Project
from app_user.models import Department, ModuleAccessConfig, RoleGroup, UserRole, WorkGroup
from app_user.services.identity_service import IdentityService

User = get_user_model()


def _grant(user, app_label, *codenames):
    perms = Permission.objects.filter(
        codename__in=codenames, content_type__app_label=app_label,
    )
    user.user_permissions.add(*perms)


class FormulaPrepareAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        role = UserRole.objects.create(code='FORMULA_PREP_RD', name='研发')
        group = RoleGroup.objects.create(code='FORMULA_PREP_RND', name='研发组')
        group.roles.add(role)
        for code, name in (('project', '项目'), ('formula', '配方')):
            cfg = ModuleAccessConfig.objects.create(
                module_code=code,
                module_name=name,
                min_level=1,
                enforce_dept_isolation=True,
                enforce_group_isolation=True,
                share_read=True,
            )
            cfg.role_groups.add(group)
        IdentityService.invalidate_cache('formula-prepare-setup')

        cls.dept = Department.objects.create(name='配方关联-部门')
        cls.team = WorkGroup.objects.create(name='配方组', department=cls.dept)
        cls.other_team = WorkGroup.objects.create(name='其他组', department=cls.dept)

        def make(username, work_group, superuser=False):
            user = User.objects.create_user(
                username=username, email=f'{username}@formula-prep.test', password='x',
                department=cls.dept, is_superuser=superuser,
            )
            user.user_type = role
            user.save(update_fields=['user_type'])
            work_group.members.add(user)
            _grant(user, 'app_project', 'view_project')
            _grant(user, 'app_formula', 'view_labformula', 'add_labformula')
            return user

        cls.manager = make('prep_mgr', cls.team)
        cls.colleague = make('prep_colleague', cls.team)
        cls.member = make('prep_member', cls.other_team)
        cls.outsider = make('prep_outsider', cls.other_team)
        cls.admin = make('prep_admin', cls.other_team, superuser=True)

        material_type = MaterialType.objects.create(name='配方关联-PP')
        material = MaterialLibrary.objects.create(
            grade_name='配方关联-牌号', sap_material_code='PREP-001',
            category=material_type, creator=cls.manager,
        )
        cls.project = Project.objects.create(
            code='FORMULA-PREP-1', name='关联项目', manager=cls.manager, material=material,
        )
        cls.project.members.create(user=cls.member)
        cls.node = cls.project.nodes.get(stage='RND')
        cls.node.status = 'DOING'
        cls.node.save(update_fields=['status'])

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        IdentityService.invalidate_cache('formula-prepare-teardown')

    def _open_add_page(self, user):
        self.client.force_login(user)
        prepared = self.client.post(reverse('formula_prepare'), {
            'project_id': self.project.pk,
            'project_node_id': self.node.pk,
            'name': '组内配方',
        })
        self.assertEqual(prepared.status_code, 302)
        self.assertEqual(prepared.url, reverse('formula_add'))
        return self.client.get(reverse('formula_add'))

    def _session_project(self):
        data = self.client.session.get('formula_prepare') or {}
        return data.get('project_id'), data.get('project_node_id')

    def test_same_group_non_member_keeps_project(self):
        page = self._open_add_page(self.colleague)
        self.assertContains(page, '关联项目')
        self.assertContains(page, '研发阶段')
        self.assertEqual(self._session_project(), (str(self.project.pk), str(self.node.pk)))

    def test_project_member_from_other_group_keeps_project(self):
        page = self._open_add_page(self.member)
        self.assertContains(page, '关联项目')
        self.assertEqual(self._session_project(), (str(self.project.pk), str(self.node.pk)))

    def test_outsider_loses_project_with_warning(self):
        # 中转页同样会拒绝外组用户，到不了新增页。这里模拟别人留在 session 里的关联。
        self.client.force_login(self.outsider)
        session = self.client.session
        session['formula_prepare'] = {
            'project_id': str(self.project.pk),
            'project_node_id': str(self.node.pk),
        }
        session.save()
        page = self.client.get(reverse('formula_add'))
        self.assertContains(page, '当前账号看不到该项目，项目关联已取消。')
        self.assertEqual(self._session_project(), (None, None))
        self.assertContains(page, 'value="-"')

    def test_superuser_keeps_project(self):
        page = self._open_add_page(self.admin)
        self.assertContains(page, '关联项目')
        self.assertEqual(self._session_project(), (str(self.project.pk), str(self.node.pk)))
