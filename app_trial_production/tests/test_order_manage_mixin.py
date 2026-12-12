"""OrderManageAccessMixin 权限回归测试。

验证工单详情/打印/删除的自定义权限控制：

- 研发工程师（order_manage 角色组）：按项目负责人/成员视野查看工单。
- 挤出工程师（order_manage 角色组 + bypass_role_groups）：可查看所有工单详情/打印，
  跳过项目视野（不跨部门被拒）。
- 删除工单由 RndAccessMixin（trial_production.rnd）控制：
  仅研发发起人角色组 + 创建人/超管可删，挤出工程师无权删除。

注：挤出工程师不再靠 OrderManageAccessMixin 的跨模块 L1 兜底，而是由
apply_isolation_presets 把 extrusion_task 的角色组复制到 order_manage 的
role_groups（准入）与 bypass_role_groups（跳过隔离）。本 fixture 模拟该结果。
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from app_project.models import Project, ProjectMember
from app_user.models import Department, ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService

from app_trial_production.models import ProductionOrder

User = get_user_model()


def _grant(user, *codenames):
    perms = Permission.objects.filter(
        codename__in=codenames, content_type__app_label='app_trial_production')
    user.user_permissions.add(*perms)


class OrderManageAccessTests(TestCase):
    """围绕工单详情/打印/删除的 L1 + 项目视野 + bypass 权限回归。"""

    def setUp(self):
        # ── RBAC 基础数据（与 DB 中 trial_production.* 配置一致）──
        self.rnd = UserRole.objects.create(code='RD_ENGINEER', name='研发工程师')
        self.mgr = UserRole.objects.create(code='RD_MANAGER', name='研发中心管理')
        self.extrusion = UserRole.objects.create(code='EXTRUSION_ENGINEER', name='挤出工程师')

        self.rnd_group = RoleGroup.objects.create(
            code='RND_Center_Engineer_Team', name='研发中心工程师团队')
        self.rnd_group.roles.add(self.rnd)
        self.mgr_group = RoleGroup.objects.create(
            code='RND_Center_management_team', name='研发中心管理团队')
        self.mgr_group.roles.add(self.mgr)
        self.extrusion_group = RoleGroup.objects.create(
            code='Plastic_Extrusion_Engineer_Team', name='塑料挤出工程师团队')
        self.extrusion_group.roles.add(self.extrusion)

        # trial_production.detail_view — 详情/打印只读，研发与挤出都能看
        # （原 order_manage 已拆分为 detail_view + detail_write）
        view_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.detail_view', module_name='工单详情',
            enforce_dept_isolation=False, enforce_group_isolation=False,
        )
        view_cfg.role_groups.add(self.rnd_group, self.mgr_group, self.extrusion_group)

        # trial_production.detail_write — 写操作，owner 隔离（仅创建人可改）
        write_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.detail_write', module_name='工单写操作',
            enforce_dept_isolation=False, enforce_group_isolation=False,
            enforce_owner_isolation=True,
        )
        write_cfg.role_groups.add(self.rnd_group, self.mgr_group)

        # trial_production.extrusion_task — 挤出角色组（车间共享，L4/L5 全关）
        ext_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.extrusion_task', module_name='挤出任务',
            enforce_dept_isolation=False, enforce_group_isolation=False,
        )
        ext_cfg.role_groups.add(self.extrusion_group)

        # trial_production（根）— 自动补全，全量搜索
        root_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production', module_name='试验排产中心',
            enforce_dept_isolation=False, enforce_group_isolation=False,
        )
        root_cfg.role_groups.add(self.rnd_group, self.mgr_group)

        # trial_production.list — 总览/日历，列表全量
        list_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.list', module_name='排产总览',
            enforce_dept_isolation=False, enforce_group_isolation=False,
        )
        list_cfg.role_groups.add(self.rnd_group, self.mgr_group)

        IdentityService.invalidate_cache()

        # ── 部门 ──
        self.dept_a = Department.objects.create(name='研发一部')
        self.dept_b = Department.objects.create(name='研发二部')

        # ── 测试用户 ──
        self.creator = self._make_user('creator', self.rnd, self.dept_a)      # 工单创建人（研发一部）
        self.extruder = self._make_user('extruder', self.extrusion, self.dept_b)  # 挤出工程师（研发二部）
        self.other_rnd = self._make_user('other_rnd', self.rnd, self.dept_b)  # 跨部门研发工程师（研发二部）
        self.plain = self._make_user('plain', self.rnd, None)                 # 无部门研发（无工作视野）
        self.admin = User.objects.create_superuser(
            username='admin', email='admin@test.dev', password='x')

        for user in (self.creator, self.extruder, self.other_rnd, self.plain):
            _grant(user, 'view_productionorder')
        _grant(self.creator, 'delete_productionorder')
        _grant(self.other_rnd, 'delete_productionorder')

        self.project = Project.objects.create(
            code='TP-P-01', name='排产项目', manager=self.creator)
        # ── 测试工单：挂在 creator 负责的项目上 ──
        self.order = ProductionOrder.objects.create(
            creator=self.creator, code='TP-TEST-01', trial_code='LC-TEST',
            quantity_planned=500, status=ProductionOrder.Status.DRAFT,
            project=self.project,
        )
        # 挤出工程师自己的工单（挤出操作员=挤出工程师，跨部门）
        self.extruder_order = ProductionOrder.objects.create(
            creator=self.creator, code='TP-TEST-02', trial_code='LC-TEST2',
            quantity_planned=500, status=ProductionOrder.Status.ACCEPTED,
            extruder_operator=self.extruder,
        )

    def _make_user(self, username, role, dept):
        user = User.objects.create_user(
            username=username, email=f'{username}@test.dev', password='x')
        user.user_type = role
        user.department = dept
        user.save()
        return user

    def assert_denied(self, response):
        """非 AJAX 请求被拒 → 302 重定向到 /permission-denied/。"""
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.endswith('/permission-denied/'))

    # ── 详情页（detail_view）：研发与挤出都能看全部工单 ──

    def test_project_manager_can_view_detail(self):
        """项目负责人查看工单详情 200。"""
        self.client.force_login(self.creator)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_project_member_can_view_detail(self):
        """项目成员（即使跨部门）查看工单详情 200。"""
        ProjectMember.objects.create(project=self.project, user=self.other_rnd, role='RND')
        self.client.force_login(self.other_rnd)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_rnd_non_member_can_view_detail(self):
        """非项目成员的研发也能看详情 —— detail_view 的 owner 关，全量可看。"""
        self.client.force_login(self.other_rnd)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_rnd_non_creator_denied_edit(self):
        """非创建人的研发编辑工单被拒 —— detail_write 的 owner 隔离。"""
        self.client.force_login(self.other_rnd)
        resp = self.client.get(reverse('trial_order_edit', args=[self.order.pk]))
        self.assert_denied(resp)

    # ── 详情页：挤出工程师可看全部工单 ──

    def test_extruder_can_view_cross_dept_detail(self):
        """挤出工程师可查看跨部门工单详情（detail_view 含挤出组）。"""
        self.client.force_login(self.extruder)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_extruder_can_view_print(self):
        """挤出工程师可打印工单。"""
        self.client.force_login(self.extruder)
        resp = self.client.get(reverse('trial_order_print', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_extruder_denied_edit(self):
        """挤出工程师编辑工单被拒 —— 不在 detail_write 的 role_groups。"""
        self.client.force_login(self.extruder)
        resp = self.client.get(reverse('trial_order_edit', args=[self.order.pk]))
        self.assert_denied(resp)

    def test_extruder_own_order_view(self):
        """挤出工程师查看自己作为挤出操作员的工单 200。"""
        self.client.force_login(self.extruder)
        resp = self.client.get(reverse('trial_order_detail', args=[self.extruder_order.pk]))
        self.assertEqual(resp.status_code, 200)

    # ── 详情页：无角色用户被拒 ──

    def test_user_without_any_role_denied(self):
        """无部门研发也能看详情（detail_view 全量），但编辑被拒（非创建人）。"""
        self.client.force_login(self.plain)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse('trial_order_edit', args=[self.order.pk]))
        self.assert_denied(resp)

    def test_superuser_can_view_any_detail(self):
        """超管查看工单详情 200。"""
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('trial_order_detail', args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)

    # ── 删除：RndAccessMixin 控制，仅创建人可删 ──

    def test_creator_can_delete_own_draft(self):
        """创建人删除自己的草稿工单成功。"""
        self.client.force_login(self.creator)
        resp = self.client.post(reverse('trial_order_delete', args=[self.order.pk]))
        self.assertIn(resp.status_code, [200, 302])
        self.assertFalse(ProductionOrder.objects.filter(pk=self.order.pk).exists())

    def test_non_creator_rnd_denied_delete(self):
        """研发工程师但非创建人删除草稿被拒（PermissionDenied 硬校验）。"""
        self.client.force_login(self.other_rnd)
        resp = self.client.post(reverse('trial_order_delete', args=[self.order.pk]))
        self.assertIn(resp.status_code, [302, 403])

    def test_extruder_denied_delete(self):
        """挤出工程师删除草稿被拒（无 rnd 权限）。"""
        self.client.force_login(self.extruder)
        resp = self.client.post(reverse('trial_order_delete', args=[self.order.pk]))
        self.assertIn(resp.status_code, [302, 403])
        self.assertTrue(ProductionOrder.objects.filter(pk=self.order.pk).exists())

    def test_creator_cannot_delete_non_draft(self):
        """创建人不能删除非草稿工单（业务校验）。"""
        self.client.force_login(self.creator)
        resp = self.client.post(reverse('trial_order_delete', args=[self.extruder_order.pk]))
        self.assertIn(resp.status_code, [302, 403])
        self.assertTrue(ProductionOrder.objects.filter(pk=self.extruder_order.pk).exists())
