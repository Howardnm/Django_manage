"""试验排产中心只读排产日历 — 回归测试。

覆盖范围:
    1. 路由解析 (trial_scheduling_calendar / trial_scheduling_calendar_events / 原 trial_extrusion_board_events)
    2. 共享序列化函数 build_extrusion_calendar_events（从原事件接口提取）
    3. 原挤出排产工作台事件接口重构后无回归（与原实现输出一致）
    4. 新的只读事件接口（数据与原接口完全一致 / 权限控制）
    5. 只读页面视图（渲染 / 权限控制）
    6. 侧边栏菜单入口（menu_modules 定义 + 同步后位于试验排产中心下）
"""
import json

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model

from app_trial_production.models import ProductionOrder
from app_trial_production.services.extrusion_service import build_extrusion_calendar_events

User = get_user_model()


def _make_scheduled_order(code, start, end=None, status=ProductionOrder.Status.ACCEPTED, **kwargs):
    """构造一个已排产工单。"""
    return ProductionOrder.objects.create(
        creator=User.objects.first(),
        code=code,
        trial_code=f'LC-{code}',
        quantity_planned=500,
        status=status,
        extrusion_scheduled_date=start,
        extrusion_scheduled_end=end or start,
        **kwargs,
    )


class UrlReverseTests(TestCase):
    """路由解析回归。"""

    def test_readonly_page_url(self):
        self.assertEqual(reverse('trial_scheduling_calendar'), '/trial-production/calendar/')

    def test_readonly_events_url(self):
        self.assertEqual(reverse('trial_scheduling_calendar_events'), '/trial-production/calendar/events/')

    def test_original_board_events_url_still_resolves(self):
        """原排产工作台事件接口未被破坏。"""
        self.assertEqual(
            reverse('trial_extrusion_board_events'),
            '/trial-production/extrusion-board/events/',
        )


class BuildEventsFunctionTests(TestCase):
    """共享序列化函数回归（提取自 ExtrusionEventsApiView）。"""

    def setUp(self):
        self.user = User.objects.create_superuser(username='admin', email='a@t.dev', password='x')
        self.start = timezone.now() - timezone.timedelta(days=7)
        self.end = timezone.now() + timezone.timedelta(days=7)
        self.range_start = self.start.isoformat()
        self.range_end = self.end.isoformat()

    def test_no_scheduled_orders_returns_empty(self):
        self.assertEqual(build_extrusion_calendar_events(self.range_start, self.range_end), [])

    def test_scheduled_order_produces_valid_event(self):
        order = _make_scheduled_order('TP-1', timezone.now())
        events = build_extrusion_calendar_events(self.range_start, self.range_end)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev['id'], str(order.pk))
        self.assertEqual(ev['title'], order.code)
        self.assertIn('start', ev)
        self.assertIn('end', ev)
        self.assertIn('allDay', ev)
        self.assertIn('editable', ev)
        # 关键字段齐全
        for key in ('trial_code', 'quantity', 'formula_count', 'needs_color',
                    'project_name', 'production_base', 'process_profile_name',
                    'customer_due_date', 'created_at',
                    'material_type_name', 'rgb_value'):
            self.assertIn(key, ev['extendedProps'])

    def test_out_of_range_order_excluded(self):
        """范围过滤：排期在查询窗口外的工单不返回。"""
        past = self.start - timezone.timedelta(days=100)
        _make_scheduled_order('TP-old', past)
        events = build_extrusion_calendar_events(self.range_start, self.range_end)
        self.assertEqual(events, [])

    def test_empty_range_returns_all(self):
        """不传 start/end 时不按范围过滤。"""
        _make_scheduled_order('TP-all', timezone.now())
        events = build_extrusion_calendar_events('', '')
        self.assertEqual(len(events), 1)

    def test_production_base_filters_events(self):
        """传入基地只返回该基地；不传则全部，含未填基地的工单。"""
        from app_user.models import Subsidiary
        base_a = Subsidiary.objects.create(name='日历基地A')
        base_b = Subsidiary.objects.create(name='日历基地B')
        now = timezone.now()
        order_a = _make_scheduled_order('TP-A', now, production_base=base_a)
        _make_scheduled_order('TP-B', now, production_base=base_b)
        _make_scheduled_order('TP-N', now)
        titles = {
            event['title']
            for event in build_extrusion_calendar_events(self.range_start, self.range_end)
        }
        self.assertEqual(titles, {'TP-A', 'TP-B', 'TP-N'})
        only_a = build_extrusion_calendar_events(
            self.range_start, self.range_end, order_a.production_base_id,
        )
        self.assertEqual([event['title'] for event in only_a], ['TP-A'])
        self.assertEqual(only_a[0]['extendedProps']['production_base'], '日历基地A')

    def test_invalid_range_ignored(self):
        """非法时间范围不报错，退化为不过滤。"""
        order = _make_scheduled_order('TP-bad', timezone.now())
        events = build_extrusion_calendar_events('bogus', 'also-bogus')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['id'], str(order.pk))

    def test_allday_event_uses_date_format(self):
        """全天事件 start/end 为纯日期，且长度为 10（YYYY-MM-DD）。"""
        local_tz = timezone.get_current_timezone()
        start = timezone.localtime(timezone.now(), local_tz).replace(
            hour=0, minute=0, second=0, microsecond=0)
        _make_scheduled_order('TP-day', start, status=ProductionOrder.Status.EXTRUDING)
        events = build_extrusion_calendar_events(
            (start - timezone.timedelta(days=1)).isoformat(),
            (start + timezone.timedelta(days=1)).isoformat(),
        )
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]['allDay'])
        self.assertEqual(len(events[0]['start']), 10)
        self.assertEqual(len(events[0]['end']), 10)


class OriginalBoardEventsEndpointTests(TestCase):
    """原排产工作台事件接口重构回归：输出应与共享函数一致。"""

    def setUp(self):
        self.superuser = User.objects.create_superuser(
            username='admin', email='a@t.dev', password='x')
        self.client.force_login(self.superuser)
        self.start = (timezone.now() - timezone.timedelta(days=7)).isoformat()
        self.end = (timezone.now() + timezone.timedelta(days=7)).isoformat()

    def test_anonymous_redirected(self):
        self.client.logout()
        resp = self.client.get(reverse('trial_extrusion_board_events'))
        self.assertIn(resp.status_code, [302, 403])

    def test_returns_events_for_superuser(self):
        _make_scheduled_order('BOARD-1', timezone.now())
        resp = self.client.get(
            reverse('trial_extrusion_board_events'),
            {'start': self.start, 'end': self.end},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['title'], 'BOARD-1')

    def test_output_matches_shared_function(self):
        """重构后接口输出与 build_extrusion_calendar_events 完全一致。"""
        _make_scheduled_order('BOARD-parity', timezone.now())
        endpoint = self.client.get(
            reverse('trial_extrusion_board_events'),
            {'start': self.start, 'end': self.end},
        ).json()
        direct = build_extrusion_calendar_events(self.start, self.end)
        self.assertEqual(endpoint, direct)


class ReadonlyEventsEndpointTests(TestCase):
    """新只读事件接口：数据一致性 + 权限。"""

    def setUp(self):
        self.superuser = User.objects.create_superuser(
            username='admin', email='a@t.dev', password='x')
        self.start = (timezone.now() - timezone.timedelta(days=7)).isoformat()
        self.end = (timezone.now() + timezone.timedelta(days=7)).isoformat()

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse('trial_scheduling_calendar_events'))
        self.assertIn(resp.status_code, [302, 403])

    def test_superuser_returns_events(self):
        self.client.force_login(self.superuser)
        _make_scheduled_order('RO-1', timezone.now())
        resp = self.client.get(
            reverse('trial_scheduling_calendar_events'),
            {'start': self.start, 'end': self.end},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()), 1)

    def test_regular_user_without_dashboard_role_denied(self):
        """无 trial_production.dashboard 权限的普通用户被拒绝（DashboardAccessMixin 生效）。"""
        dummy = User.objects.create_user(username='plain', password='x')
        self.client.force_login(dummy)
        resp = self.client.get(reverse('trial_scheduling_calendar_events'))
        self.assertIn(resp.status_code, [302, 403])

    def test_parity_with_board_endpoint(self):
        """只读接口与原工作台接口返回相同事件数据。"""
        self.client.force_login(self.superuser)
        _make_scheduled_order('RO-parity', timezone.now())
        ro = self.client.get(
            reverse('trial_scheduling_calendar_events'),
            {'start': self.start, 'end': self.end},
        ).json()
        board = self.client.get(
            reverse('trial_extrusion_board_events'),
            {'start': self.start, 'end': self.end},
        ).json()
        self.assertEqual(ro, board)


class ReadonlyPageViewTests(TestCase):
    """只读页面视图：渲染 + 权限。"""

    def setUp(self):
        self.superuser = User.objects.create_superuser(
            username='admin', email='a@t.dev', password='x')

    def test_anonymous_redirected(self):
        resp = self.client.get(reverse('trial_scheduling_calendar'))
        self.assertIn(resp.status_code, [302, 403])

    def test_regular_user_without_dashboard_role_denied(self):
        dummy = User.objects.create_user(username='plain', password='x')
        self.client.force_login(dummy)
        resp = self.client.get(reverse('trial_scheduling_calendar'))
        self.assertIn(resp.status_code, [302, 403])

    def test_superuser_page_renders_calendar(self):
        self.client.force_login(self.superuser)
        resp = self.client.get(reverse('trial_scheduling_calendar'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('id="scheduling-calendar"', content)
        self.assertIn('fullcalendar', content)
        self.assertIn('scheduling_calendar.js', content)
        self.assertIn('scheduling_calendar.css', content)
        # 只读页面不应注入任何排期写操作 URL
        self.assertNotIn('SCHEDULE_URL', content)
        self.assertNotIn('UNSCHEDULE_URL_PREFIX', content)


class SidebarMenuTests(TestCase):
    """侧边栏菜单入口回归。"""

    def setUp(self):
        self.superuser = User.objects.create_superuser(
            username='admin', email='a@t.dev', password='x')

    def test_menu_definition_contains_readonly_calendar(self):
        """menu_modules.get_trial_production() 代码定义含「排产日历」子项（sync_menus 数据源）。"""
        from app_user.services.menu_modules import MenuModule
        trial = MenuModule.get_trial_production()
        names = [s['name'] for s in trial['sub_items']]
        self.assertIn('排产日历', names)
        sub = next(s for s in trial['sub_items'] if s['name'] == '排产日历')
        self.assertEqual(sub['url_name'], 'trial_scheduling_calendar')
        self.assertEqual(sub['permissions'], ['app_trial_production.view_productionorder'])
        # 已从看板工作台移除
        dash = MenuModule.get_dashboard()
        dash_names = [s['name'] for s in dash['sub_items']]
        self.assertNotIn('排产日历', dash_names)

    def test_synced_subitem_lives_under_trial_production_module(self):
        """按 sync_menus 的写入形态自建数据，验证挂在「试验排产中心」下且可被菜单服务渲染。"""
        from app_user.models import SidebarModule, SidebarSubItem
        from app_user.services.menu_service import MenuService

        # 模拟 sync_menus 对 get_trial_production() 的写入结果
        trial = SidebarModule.objects.create(
            code='trial_production', name='试验排产中心', icon='building-factory',
            url_name='trial_dashboard', module_access=None, sort_order=0,
        )
        SidebarSubItem.objects.create(
            module=trial, name='排产日历',
            url_name='trial_scheduling_calendar', permissions=[],
        )
        sub = SidebarSubItem.objects.get(module=trial, name='排产日历')
        self.assertEqual(sub.url_name, 'trial_scheduling_calendar')

        # 超管菜单应渲染出该子项且激活态正确
        class R:
            user = self.superuser
            resolver_match = type('RM', (), {'view_name': 'trial_scheduling_calendar'})()

        menu = MenuService.get_user_menu(R())
        trial_rendered = next((m for m in menu if m['name'] == '试验排产中心'), None)
        self.assertIsNotNone(trial_rendered)
        names = [s['name'] for s in trial_rendered['sub_items']]
        self.assertIn('排产日历', names)
        active = next(s for s in trial_rendered['sub_items'] if s['name'] == '排产日历')
        self.assertTrue(active['is_active'])


class ReadonlyCalendarVisibilityTests(TestCase):
    """日历与总览的列表口径：全量（研发看得到全部工单）。

    口径分层：搜索/列表/详情只读 全量，写操作仅创建人。
    outsider 能看到别人的工单事件、列表行、详情页，但编辑被拒。
    """

    def test_list_full_detail_readable_write_denied(self):
        from django.contrib.auth.models import Permission
        from app_project.models import Project
        from app_user.models import ModuleAccessConfig, RoleGroup, UserRole
        from app_user.services.identity_service import IdentityService

        role = UserRole.objects.create(code='RD_ENGINEER', name='研发')
        group = RoleGroup.objects.create(code='RND_Dash', name='研发')
        group.roles.add(role)
        # 根 trial_production — 自动补全，全量搜索
        cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production', module_name='试验排产中心',
            enforce_dept_isolation=False, enforce_group_isolation=False)
        cfg.role_groups.add(group)
        # trial_production.list — 总览/日历，列表全量
        list_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.list', module_name='排产总览',
            enforce_dept_isolation=False, enforce_group_isolation=False)
        list_cfg.role_groups.add(group)
        # trial_production.detail_view — 详情/打印只读，全量可看
        view_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.detail_view', module_name='工单详情',
            enforce_dept_isolation=False, enforce_group_isolation=False)
        view_cfg.role_groups.add(group)
        # trial_production.detail_write — 写操作，owner 隔离
        write_cfg = ModuleAccessConfig.objects.create(
            module_code='trial_production.detail_write', module_name='工单写操作',
            enforce_dept_isolation=False, enforce_group_isolation=False,
            enforce_owner_isolation=True)
        write_cfg.role_groups.add(group)
        IdentityService.invalidate_cache()

        owner = User.objects.create_user(
            username='owner', email='owner@cal.test', password='x')
        owner.user_type = role
        owner.save()
        outsider = User.objects.create_user(
            username='outsider', email='outsider@cal.test', password='x')
        outsider.user_type = role
        outsider.save()
        perm = Permission.objects.get(
            codename='view_productionorder',
            content_type__app_label='app_trial_production')
        owner.user_permissions.add(perm)
        outsider.user_permissions.add(perm)
        change_perm = Permission.objects.get(
            codename='change_productionorder',
            content_type__app_label='app_trial_production')
        owner.user_permissions.add(change_perm)
        outsider.user_permissions.add(change_perm)

        project = Project.objects.create(code='CAL-1', name='日历项目', manager=owner)
        start = timezone.now()
        order = ProductionOrder.objects.create(
            creator=owner, code='CAL-ORDER', trial_code='LC-CAL',
            quantity_planned=500, status=ProductionOrder.Status.ACCEPTED,
            extrusion_scheduled_date=start, extrusion_scheduled_end=start,
            project=project,
        )

        # ── 列表口径：全量 —— outsider 能看到别人的工单事件与总览列表行 ──
        self.client.force_login(outsider)
        resp = self.client.get(reverse('trial_scheduling_calendar_events'), {
            'start': (start - timezone.timedelta(days=1)).isoformat(),
            'end': (start + timezone.timedelta(days=1)).isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()[0]['title'], 'CAL-ORDER')

        page = self.client.get(reverse('trial_dashboard'))
        self.assertContains(page, 'CAL-ORDER')

        # ── 详情只读：全量可看 ──
        detail = self.client.get(reverse('trial_order_detail', args=[order.pk]))
        self.assertEqual(detail.status_code, 200)

        # ── 写操作：owner 隔离 —— outsider 编辑被拒 ──
        edit = self.client.get(reverse('trial_order_edit', args=[order.pk]))
        self.assertIn(edit.status_code, [302, 403])

        # ── owner 自己全部可用 ──
        self.client.force_login(owner)
        resp = self.client.get(reverse('trial_scheduling_calendar_events'), {
            'start': (start - timezone.timedelta(days=1)).isoformat(),
            'end': (start + timezone.timedelta(days=1)).isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()[0]['title'], 'CAL-ORDER')
        detail = self.client.get(reverse('trial_order_detail', args=[order.pk]))
        self.assertEqual(detail.status_code, 200)
