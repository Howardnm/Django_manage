"""隔离引擎回归：门控 / 所有者隔离 / 角色组豁免 / dict 形状。

覆盖 UnifiedAccessMixin 引入 `_isolation_mode()` 后的四种模式：
    superuser > bypass_role_groups > enforce_owner_isolation > L4/L5 分层 > 全开放
"""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase

from app_mold_injection.models import MoldType
from app_project.models import Project
from app_user.mixins import UnifiedAccessMixin
from app_user.models import Department, ModuleAccessConfig, RoleGroup, UserRole
from app_user.services.identity_service import IdentityService

User = get_user_model()


class _View(UnifiedAccessMixin):
    """最小视图桩：module_code 走 DB 配置。"""
    module_code = 'engine_test'
    user_link_fields = ['manager']


class _NoOwnerView(UnifiedAccessMixin):
    """最小视图桩：模型上没有 manager 字段（用于 fail-closed 验证）。"""
    module_code = 'engine_test_noowner'
    user_link_fields = ['manager']


def _bind(view_cls, user):
    view = view_cls()
    view.request = RequestFactory().get('/')
    view.request.user = user
    return view


class EngineTestBase(TestCase):
    """建角色 / 角色组 / 部门 / 用户，各测试按需改配置后 invalidate_cache。"""

    def setUp(self):
        self.role = UserRole.objects.create(code='RD_ENGINEER', name='研发工程师')
        self.other_role = UserRole.objects.create(code='SALES', name='业务员')
        self.group = RoleGroup.objects.create(code='RND_Team', name='研发组')
        self.group.roles.add(self.role)
        self.other_group = RoleGroup.objects.create(code='Sales_Team', name='业务组')
        self.other_group.roles.add(self.other_role)

        self.dept_a = Department.objects.create(name='研发一部')
        self.dept_b = Department.objects.create(name='研发二部')

        self.owner = User.objects.create_user(
            username='owner', email='owner@t.dev', password='x')
        self.owner.user_type = self.role
        self.owner.department = self.dept_a
        self.owner.save()

        self.other = User.objects.create_user(
            username='other', email='other@t.dev', password='x')
        self.other.user_type = self.other_role
        self.other.department = self.dept_b
        self.other.save()

        self.superuser = User.objects.create_superuser(
            username='admin', email='a@t.dev', password='x')

    def _cfg(self, module_code='engine_test', **kwargs):
        """建/改配置并清缓存。"""
        defaults = dict(
            module_name='引擎测试',
            min_level=1,
            enforce_dept_isolation=False,
            enforce_group_isolation=False,
            enforce_owner_isolation=False,
        )
        defaults.update(kwargs)
        cfg, _ = ModuleAccessConfig.objects.update_or_create(
            module_code=module_code, defaults=defaults)
        cfg.role_groups.add(self.group, self.other_group)
        IdentityService.invalidate_cache()
        return cfg


class GateTests(EngineTestBase):
    """门控语义：L4/L5 都关 → 全开放；任一开 → L4/L5 生效。"""

    def test_all_off_is_open(self):
        """三项开关全关 → 准入成员可见全部。"""
        self._cfg()
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_OPEN)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(),
                         Project.objects.count())

    def test_l4_on_is_layered(self):
        self._cfg(enforce_dept_isolation=True)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_LAYERED)

    def test_l5_only_is_layered(self):
        """只开 L5 也是分层。"""
        self._cfg(enforce_group_isolation=True)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_LAYERED)

    def test_l4_filters_to_own_department(self):
        self._cfg(enforce_dept_isolation=True)
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 0)

    def test_superuser_always_open(self):
        """超管无论开关如何都不隔离。"""
        self._cfg(enforce_dept_isolation=True, enforce_owner_isolation=True)
        view = _bind(_View, self.superuser)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_SUPERUSER)

    def test_object_level_open_passes(self):
        self._cfg()
        project = Project.objects.create(code='P2', name='乙', manager=self.owner)
        self.assertTrue(_bind(_View, self.other).check_object_permission(project))


class OwnerIsolationTests(EngineTestBase):
    """所有者隔离：优先级高于 L4/L5，探测不到 owner 时 fail-closed。"""

    def test_only_owner_visible(self):
        self._cfg(enforce_owner_isolation=True)
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_OWNER)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 0)

    def test_owner_sees_own_record(self):
        self._cfg(enforce_owner_isolation=True)
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.owner)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 1)

    def test_owner_isolation_overrides_l4_l5(self):
        """owner 隔离开启时 L4/L5 开关不影响结果。"""
        self._cfg(enforce_owner_isolation=True,
                  enforce_dept_isolation=True, enforce_group_isolation=True)
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_OWNER)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 0)

    def test_object_level_denies_non_owner(self):
        self._cfg(enforce_owner_isolation=True)
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_object_permission(project)

    def test_list_fail_closed_without_owner_field(self):
        """模型探测不到 owner 字段 → 列表返回空（fail-closed）。"""
        self._cfg(module_code='engine_test_noowner', enforce_owner_isolation=True)
        MoldType.objects.create(mold_code='M1', name='模具', cavity_count=1)
        view = _bind(_NoOwnerView, self.owner)
        self.assertEqual(view.apply_isolation(MoldType.objects.all()).count(), 0)

    def test_object_level_fail_closed_without_owner_field(self):
        self._cfg(module_code='engine_test_noowner', enforce_owner_isolation=True)
        mold = MoldType.objects.create(mold_code='M2', name='模具', cavity_count=1)
        with self.assertRaises(PermissionDenied):
            _bind(_NoOwnerView, self.owner).check_object_permission(mold)


class BypassRoleTests(EngineTestBase):
    """bypass_role_groups：跳过全部隔离，但不豁免编辑校验。"""

    def test_bypass_skips_l4(self):
        cfg = self._cfg(enforce_dept_isolation=True)
        cfg.bypass_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_BYPASS)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 1)

    def test_bypass_skips_owner_isolation(self):
        cfg = self._cfg(enforce_owner_isolation=True)
        cfg.bypass_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertTrue(view.check_object_permission(project))

    def test_bypass_does_not_exempt_edit(self):
        """bypass 只跳过可见性，不豁免 check_edit_permission。"""
        cfg = self._cfg()
        cfg.bypass_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_edit_permission(project)


class EditRoleTests(EngineTestBase):
    """edit_role_groups：豁免「仅所有者可编辑」，留空时文案不变。"""

    def test_edit_role_exempts_owner_check(self):
        cfg = self._cfg()
        cfg.edit_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        _bind(_View, self.other).check_edit_permission(project)  # 不抛异常

    def test_empty_edit_role_keeps_owner_only(self):
        self._cfg()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        with self.assertRaises(PermissionDenied) as ctx:
            _bind(_View, self.other).check_edit_permission(project)
        self.assertIn('仅数据所有者可编辑此记录。', str(ctx.exception))

    def test_owner_can_still_edit(self):
        self._cfg()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        _bind(_View, self.owner).check_edit_permission(project)


class _PermView(UnifiedAccessMixin):
    """最小视图桩：带 L3 权限码，验证额外准入不绕过权限码。"""
    module_code = 'engine_test'
    permission_required = 'app_project.view_project'


def _grant(user, codename, app_label, model):
    """给用户加一条模型权限码。"""
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType
    ct = ContentType.objects.get(app_label=app_label, model=model)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


class AllowedUserTests(EngineTestBase):
    """allowed_users：点名用户越过 L1 角色组，L2/L3 照常。"""

    def test_named_user_passes_l1(self):
        """角色不在组内、人在名单：准入通过。"""
        cfg = self._cfg()
        cfg.role_groups.set([self.group])
        cfg.allowed_users.add(self.other)
        IdentityService.invalidate_cache()
        self.assertTrue(_bind(_View, self.other).has_permission())

    def test_unnamed_user_still_denied(self):
        """同一角色不在组内、也不在名单：拒绝。"""
        cfg = self._cfg()
        cfg.role_groups.set([self.group])
        IdentityService.invalidate_cache()
        self.assertFalse(_bind(_View, self.other).has_permission())

    def test_named_user_still_blocked_by_level(self):
        """在名单但等级不够：L2 不放行。"""
        cfg = self._cfg(min_level=5)
        cfg.role_groups.set([self.group])
        cfg.allowed_users.add(self.other)
        IdentityService.invalidate_cache()
        self.other.user_level = 1
        self.other.save()
        self.assertFalse(_bind(_View, self.other).has_permission())

    def test_named_user_still_blocked_by_perm(self):
        """在名单但没有权限码：L3 不放行。"""
        cfg = self._cfg()
        cfg.role_groups.set([self.group])
        cfg.allowed_users.add(self.other)
        IdentityService.invalidate_cache()
        self.assertFalse(_bind(_PermView, self.other).has_permission())
        _grant(self.other, 'view_project', 'app_project', 'project')
        # user_permissions 缓存在实例上，加完必须重新取
        fresh = User.objects.get(pk=self.other.pk)
        self.assertTrue(_bind(_PermView, fresh).has_permission())

    def test_user_has_access_includes_named_user(self):
        """详情页按钮走的类方法同样认名单。"""
        cfg = self._cfg()
        cfg.role_groups.set([self.group])
        self.assertFalse(_View.user_has_access(self.other))
        cfg.allowed_users.add(self.other)
        IdentityService.invalidate_cache()
        self.assertTrue(_View.user_has_access(self.other))

    def test_empty_list_keeps_role_group_behavior(self):
        """名单为空：组内角色照常准入，组外照常拒绝。"""
        cfg = self._cfg()
        cfg.role_groups.set([self.group])
        IdentityService.invalidate_cache()
        self.assertTrue(_bind(_View, self.owner).has_permission())
        self.assertFalse(_bind(_View, self.other).has_permission())
        self.assertEqual(
            IdentityService.get_module_config('engine_test')['allowed_user_ids'], [])

    def test_named_user_does_not_bypass_isolation(self):
        """额外准入只过 L1，不豁免部门隔离。"""
        cfg = self._cfg(enforce_dept_isolation=True)
        cfg.role_groups.set([self.group])
        cfg.allowed_users.add(self.other)
        IdentityService.invalidate_cache()
        Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view._isolation_mode(), _View.ISOLATION_LAYERED)
        self.assertEqual(view.apply_isolation(Project.objects.all()).count(), 0)


class ClassMethodTests(EngineTestBase):
    """user_has_bypass / user_has_edit_role 身份标识。"""

    def test_user_has_bypass(self):
        cfg = self._cfg()
        self.assertFalse(_View.user_has_bypass(self.other))
        cfg.bypass_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        self.assertTrue(_View.user_has_bypass(self.other))
        self.assertFalse(_View.user_has_bypass(self.owner))

    def test_user_has_edit_role(self):
        cfg = self._cfg()
        self.assertFalse(_View.user_has_edit_role(self.other))
        cfg.edit_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        self.assertTrue(_View.user_has_edit_role(self.other))

    def test_superuser_always_true(self):
        self._cfg()
        self.assertTrue(_View.user_has_bypass(self.superuser))
        self.assertTrue(_View.user_has_edit_role(self.superuser))

    def test_inactive_role_group_not_counted(self):
        """RoleGroup.is_active=False → 不计入 bypass / edit role codes。"""
        cfg = self._cfg()
        cfg.bypass_role_groups.add(self.other_group)
        self.other_group.is_active = False
        self.other_group.save()
        IdentityService.invalidate_cache()
        self.assertFalse(_View.user_has_bypass(self.other))

    def test_inactive_role_not_counted(self):
        """UserRole.is_active=False → 不计入。"""
        cfg = self._cfg()
        cfg.bypass_role_groups.add(self.other_group)
        self.other_role.is_active = False
        self.other_role.save()
        IdentityService.invalidate_cache()
        self.assertFalse(_View.user_has_bypass(self.other))


class ConfigShapeTests(EngineTestBase):
    """三处 dict 形状必须一致，且 6 个老键全在（防误删键）。"""

    LEGACY_KEYS = {
        'role_codes', 'min_level',
        'enforce_dept_isolation', 'enforce_group_isolation',
        'l4_bypass_min_level', 'l5_bypass_min_level',
    }
    NEW_KEYS = {
        'enforce_owner_isolation', 'edit_role_codes', 'bypass_role_codes',
        'edit_mode', 'share_read', 'share_edit', 'allowed_user_ids',
    }

    def test_cached_config_has_all_keys(self):
        self._cfg()
        cfg = IdentityService.get_module_config('engine_test')
        self.assertTrue(self.LEGACY_KEYS.issubset(cfg))
        self.assertTrue(self.NEW_KEYS.issubset(cfg))

    def test_fallback_config_has_all_keys(self):
        """未命中 module_code 的兜底 dict 形状一致。"""
        cfg = IdentityService.get_module_config('nonexistent.module')
        self.assertTrue(self.LEGACY_KEYS.issubset(cfg))
        self.assertTrue(self.NEW_KEYS.issubset(cfg))

    def test_static_branch_has_all_keys(self):
        """module_code=None 的静态分支形状一致。"""
        class _Static(UnifiedAccessMixin):
            module_code = None

        view = _bind(_Static, self.other)
        cfg = view._resolve_config()
        self.assertTrue(self.LEGACY_KEYS.issubset(cfg))
        self.assertTrue(self.NEW_KEYS.issubset(cfg))


class EditModeTests(EngineTestBase):
    """edit_mode 五个档位 + 可见性前置（§3.2 / §3.2.1）。"""

    def test_owner_mode_is_default_and_unchanged(self):
        """默认 owner：非 owner 被拒，文案不变。"""
        self._cfg()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        view = _bind(_View, self.other)
        self.assertEqual(view._resolve_config()['edit_mode'], 'owner')
        with self.assertRaises(PermissionDenied) as ctx:
            view.check_edit_permission(project)
        self.assertIn('仅数据所有者可编辑此记录。', str(ctx.exception))

    def test_owner_can_edit_in_owner_mode(self):
        self._cfg()
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        _bind(_View, self.owner).check_edit_permission(project)

    def test_dept_mode_allows_same_department(self):
        self._cfg(edit_mode='dept')
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        # other 与 owner 不同部门 → 拒绝
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_edit_permission(project)

        # 同部门用户 → 放行
        colleague = User.objects.create_user(
            username='colleague', email='colleague@t.dev', password='x')
        colleague.user_type = self.role
        colleague.department = self.dept_a
        colleague.save()
        _bind(_View, colleague).check_edit_permission(project)

    def test_group_mode_allows_shared_work_group(self):
        from app_user.models import WorkGroup
        self._cfg(edit_mode='group')
        wg = WorkGroup.objects.create(name='研发一组', department=self.dept_a)
        self.owner.work_groups.add(wg)
        colleague = User.objects.create_user(
            username='wg_peer', email='wg_peer@t.dev', password='x')
        colleague.user_type = self.role
        colleague.department = self.dept_b
        colleague.save()
        colleague.work_groups.add(wg)

        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        _bind(_View, colleague).check_edit_permission(project)  # 同组 → 放行
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_edit_permission(project)  # 无组交集

    def test_open_mode_skips_owner_probe(self):
        """open 档：探测不到 owner 的模型也放行。"""
        self._cfg(module_code='engine_test_noowner', edit_mode='open')
        mold = MoldType.objects.create(mold_code='M1', name='模具', cavity_count=1)
        _bind(_NoOwnerView, self.other).check_edit_permission(mold)

    def test_owner_mode_fails_closed_without_owner_field(self):
        """owner 档 + 探测不到 owner → 拒绝（fail-closed）。"""
        self._cfg(module_code='engine_test_noowner', edit_mode='owner')
        mold = MoldType.objects.create(mold_code='M2', name='模具', cavity_count=1)
        with self.assertRaises(PermissionDenied) as ctx:
            _bind(_NoOwnerView, self.other).check_edit_permission(mold)
        self.assertIn('仅数据所有者可编辑此记录。', str(ctx.exception))

    def test_owner_or_orphan_allows_null_owner(self):
        """owner_or_orphan：无 owner 放行，有 owner 仅本人。"""
        self._cfg(module_code='engine_test_noowner', edit_mode='owner_or_orphan')
        mold = MoldType.objects.create(mold_code='M3', name='模具', cavity_count=1)
        _bind(_NoOwnerView, self.other).check_edit_permission(mold)  # 无 owner → 放行

        self._cfg(edit_mode='owner_or_orphan')
        project = Project.objects.create(code='P2', name='乙', manager=self.owner)
        _bind(_View, self.owner).check_edit_permission(project)     # owner 本人 → 放行
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_edit_permission(project)  # 非 owner → 拒绝

    def test_dept_mode_respects_l4_bypass_level(self):
        """dept 档复用 _bypass_level：等级达标跨部门也可编辑。"""
        self._cfg(edit_mode='dept', l4_bypass_min_level=5)
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        # other 默认 level=1 → 仍被拒
        with self.assertRaises(PermissionDenied):
            _bind(_View, self.other).check_edit_permission(project)
        self.other.user_level = 5
        self.other.save()
        _bind(_View, self.other).check_edit_permission(project)  # 等级达标 → 放行

    def test_bypass_role_still_does_not_exempt_edit(self):
        """bypass 只跳过可见性，不改变编辑权的判定结果。

        对每个档位断言「加 bypass 前后结果一致」：
          owner / dept / owner_or_orphan（有 owner 且非本人）→ 拒绝
          open 档本身放行（准入即可编辑），与 bypass 无关
        group 档不在此列：双方都没有启用工作组时 _shares_work_group 返回 True
        （与 check_object_permission 的 L5 逻辑一致），所以 group 档下会被放行
        —— 这是「同组」语义的结果，不是 bypass 的作用。
        """
        for mode, expect_denied in (
            ('owner', True), ('dept', True), ('owner_or_orphan', True),
            ('open', False),
        ):
            with self.subTest(mode=mode):
                project = Project.objects.create(
                    code=f'P-{mode}', name='甲', manager=self.owner)
                # 不加 bypass
                self._cfg(edit_mode=mode)
                denied_without = self._is_edit_denied(project)
                # 加 bypass
                cfg = self._cfg(edit_mode=mode)
                cfg.bypass_role_groups.add(self.other_group)
                IdentityService.invalidate_cache()
                denied_with = self._is_edit_denied(project)

                self.assertEqual(denied_without, expect_denied)
                self.assertEqual(denied_with, denied_without,
                                 f'{mode} 档下 bypass 改变了编辑权判定')

    def _is_edit_denied(self, obj) -> bool:
        """other 用户编辑 obj 是否被拒。"""
        try:
            _bind(_View, self.other).check_edit_permission(obj)
        except PermissionDenied:
            return True
        return False

    def test_edit_role_groups_short_circuits_before_owner_probe(self):
        """edit_role_groups 命中时，无 owner 字段的模型也放行。"""
        cfg = self._cfg(module_code='engine_test_noowner', edit_mode='owner')
        cfg.edit_role_groups.add(self.other_group)
        IdentityService.invalidate_cache()
        mold = MoldType.objects.create(mold_code='M4', name='模具', cavity_count=1)
        _bind(_NoOwnerView, self.other).check_edit_permission(mold)


class VisibilityPreconditionTests(EngineTestBase):
    """§3.2.1：可见性是编辑权的前置 —— 看不见的记录不可能被编辑。"""

    def test_edit_requires_visibility_first(self):
        """对无可见权的对象调 check_edit_permission → 抛的是可见性文案。"""
        # LAYERED + 跨部门 → check_object_permission 抛部门文案
        self._cfg(enforce_dept_isolation=True, edit_mode='open')
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        with self.assertRaises(PermissionDenied) as ctx:
            _bind(_View, self.other).check_edit_permission(project)
        self.assertIn('其他部门', str(ctx.exception))
        self.assertNotIn('仅数据所有者可编辑', str(ctx.exception))

    def test_open_mode_still_requires_visibility(self):
        """open 档放宽的是编辑权，不放宽可见性。"""
        self._cfg(enforce_dept_isolation=True, edit_mode='open')
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        # 同部门 → 可见 + 可编辑
        colleague = User.objects.create_user(
            username='vis_peer', email='vis_peer@t.dev', password='x')
        colleague.user_type = self.role
        colleague.department = self.dept_a
        colleague.save()
        _bind(_View, colleague).check_edit_permission(project)

    def test_member_penetration_still_reaches_edit_denial(self):
        """项目成员靠 members 穿透过可见性 → 仍走到编辑拒绝，文案不变。

        回归 app_project/tests/test_edit_permissions.py 的 test_member_* 场景。
        必须用 ProjectAccessMixin（基类 _View 没有成员穿透）。
        """
        from app_project.mixins import ProjectAccessMixin
        from app_project.models import ProjectMember

        class _ProjectView(ProjectAccessMixin):
            module_code = 'engine_test'
            user_link_fields = ['manager']

        self._cfg(enforce_dept_isolation=True, edit_mode='owner', share_read=True)
        project = Project.objects.create(code='P1', name='甲', manager=self.owner)
        ProjectMember.objects.create(project=project, user=self.other, role='RND')

        view = _bind(_ProjectView, self.other)
        # 成员穿透过可见性
        self.assertTrue(view.check_object_permission(project))
        # 但非 owner → 编辑仍被拒，且文案是编辑文案
        with self.assertRaises(PermissionDenied) as ctx:
            view.check_edit_permission(project)
        self.assertIn('仅数据所有者可编辑此记录。', str(ctx.exception))


class CleanValidationTests(EngineTestBase):
    """§2.1：所有者隔离 + 编辑放宽互斥（clean() 硬校验）。"""

    def test_owner_isolation_with_dept_mode_rejected(self):
        from django.core.exceptions import ValidationError
        cfg = ModuleAccessConfig(
            module_code='clean_test', module_name='校验',
            enforce_owner_isolation=True, edit_mode='dept')
        with self.assertRaises(ValidationError) as ctx:
            cfg.full_clean()
        self.assertIn('edit_mode', ctx.exception.message_dict)

    def test_owner_isolation_with_owner_mode_ok(self):
        cfg = ModuleAccessConfig(
            module_code='clean_test2', module_name='校验',
            enforce_owner_isolation=True, edit_mode='owner')
        cfg.full_clean()  # 不抛异常

    def test_no_owner_isolation_with_dept_mode_ok(self):
        """未开所有者隔离时，dept 档合法（编辑比可见性更严是允许的）。"""
        cfg = ModuleAccessConfig(
            module_code='clean_test3', module_name='校验',
            enforce_owner_isolation=False, edit_mode='dept')
        cfg.full_clean()  # 不抛异常

    def test_share_edit_requires_share_read(self):
        from django.core.exceptions import ValidationError
        cfg = ModuleAccessConfig(
            module_code='clean_share', module_name='校验',
            share_edit=True, share_read=False)
        with self.assertRaises(ValidationError) as ctx:
            cfg.full_clean()
        self.assertIn('share_edit', ctx.exception.message_dict)
