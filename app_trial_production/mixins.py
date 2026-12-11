from django.core.exceptions import PermissionDenied
from django.db.models import Q

from app_user.mixins import UnifiedAccessMixin


class TrialProductionAccessMixin(UnifiedAccessMixin):
    """试验排产模块 — 基础权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    根上不写视野。项目视野在 RndAccessMixin，车间共享在 ExtrusionTaskAccessMixin。
    视图里只有自动补全直接继承根：总览、挤出列表、项目竞品页三处共用。
    """

    module_code = 'trial_production'
    module_name = '试验排产中心'
    module_description = (
        '试验排产中心基础（子模块父类）。控制排产相关 TomSelect 自动补全的各搜索项。'
    )
    module_notes = """
【视图】1 个直接继承（app_trial_production/views/Autocomplete.py:22 TrialAutocompleteView）
  · TomSelect 自动补全 API，9 个 model 分支：formula / project / project_pending /
    process_profile / mold / test_config / customer 等
  · 排产总览、挤出列表、项目竞品页三处共用
  · permission_required 未声明 → 继承 []
  · 配方/项目/待排产项目/客户 走 RndAccessMixin.project_visibility_q（受门控）；
    process_profile 走 visible_process_profiles()、mold 直接查 MoldType —— 都不经本 mixin

【非视图消费点】
  · 菜单：顶级「试验排产中心」的 module_access_code 是 trial_production.dashboard，
    不是本 code
  · app_user/checks.py 的 REQUIRES_GATE + apply_isolation_presets 的 GATE_PRESETS
    都监控本 code 的 L4/L5 是否全关
  · 作为父类被 RndAccessMixin / ExtrusionTaskAccessMixin 继承（两个子类各自
    重声明 module_code）

【覆写方法】
  · project_visibility_enabled()（:21-27）：返回 _isolation_mode() == ISOLATION_LAYERED，
    供视图直调 project_visibility_q 前先判门控。
    唯一调用点：Autocomplete.py:36
    （必须挂在根上而不是 RndAccessMixin —— TrialAutocompleteView 继承的是根）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 挤出工程师组 + 研发工程师组 + 研发管理层组
  L4=开  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 根上不写视野：项目视野在 RndAccessMixin，车间共享在 ExtrusionTaskAccessMixin
  · user_link_fields 含 5 个字段（creator / extruder_operator / operator /
    assigned_to / recorded_by）供子模块按模型探测 owner
"""
    user_link_fields = ['creator', 'extruder_operator', 'operator',
                        'assigned_to', 'recorded_by']

    def project_visibility_enabled(self) -> bool:
        """项目视野是否生效（供视图里直调 project_visibility_q 的地方先判门控）。

        必须在根上而不是 RndAccessMixin 上：TrialAutocompleteView 继承的是根，
        而它正是直调 project_visibility_q 最多的地方。
        """
        return self._isolation_mode() == self.ISOLATION_LAYERED


class RndAccessMixin(TrialProductionAccessMixin):
    """排产发起/审批 — 仅研发工程师，按项目负责人或成员隔离。

    项目视野只定义在这里。总览和工单详情继承本类，只改 module_code。
    无项目的工单只留给创建者。

    ── 门控语义 ──
    项目视野受本模块 L4/L5 开关门控：
      * L4 与 L5 **都关闭** → 对通过 L1-L3 准入的所有成员**完全开放**（返回原 queryset）；
      * 任一开启          → 现有项目视野（负责人/成员 + 无项目工单归创建者），
                             **不叠加**部门/工作组过滤。
    更高优先级的开关（bypass_role_groups / enforce_owner_isolation）先于门控生效，
    判定统一走 UnifiedAccessMixin._isolation_mode()。
    """

    module_code = 'trial_production.rnd'
    module_name = '排产发起/审批'
    module_description = (
        '排产发起/审批。控制工单创建/编辑/发起审批/删除草稿、工艺方案参数查询。'
        '研发按项目成员隔离。'
    )
    module_notes = """
【视图】6 个直接继承
  · 排产工单 创建（ProductionOrder.py:486 ProductionOrderCreateView）
  · 编辑（:655，仅草稿状态可编辑）
  · DRAFT → 发起审批流程（:803 ProductionOrderStartWorkflowView）
  · 从配方过程页点「试验排产」（:834 ProductionOrderInitiateView）
  · 删除草稿工单（:878，仅创建人/超管）
  · 工艺方案参数查询（process_profile_params.py:21 ProcessProfileParamsView）

【非视图消费点 —— 跨模块复用最多，最容易漏】
  · 🔴 3 个静态方法被其他模块复用：
    - app_color_center/mixins.py:35,38,40,50,52,56（配色中心的项目视野穿透）
    - app_material_testing/mixins.py:30,32,47,49（测试任务沿工单的项目视野）
    - app_trial_production/views/Autocomplete.py:44,53,70,143（自动补全的项目视野）
    - app_formula/views/LabFormula.py:476（配方创建页的项目归属校验）
    改这 3 个方法的签名会同时影响 4 个模块
  · app_user/checks.py 的 REQUIRES_GATE + apply_isolation_presets 的 GATE_PRESETS
    都监控本 code 的 L4/L5 是否全关

【覆写方法】
  · project_visibility_q(user, prefix='')（静态）：manager=user OR members__user=user
  · order_visibility_q(user, project_prefix, creator_field)（静态）：项目视野
    + 「无项目且 creator 是自己」
  · check_project_ownership(project, user)（静态）：无权抛 PermissionDenied
  · apply_isolation()：非 LAYERED → 基类；LAYERED → Project / ProductionOrder
    走项目视野且不叠加部门/工作组过滤
  · check_object_permission()：非 LAYERED → 基类；LAYERED → Project /
    obj.project / creator_id == user.pk 三条放行

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组（不含挤出组）
  L4=开  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 项目视野受 L4/L5 门控：两者都关 → 对准入成员完全开放；任一开 → 恢复项目视野。
    **L4/L5 只作门控，不叠加部门/工作组过滤**
  · user_link_fields=['manager', 'creator']：Project 解析 manager、
    ProductionOrder 解析 creator（无 manager 字段），无需引擎支持点号路径
  · edit_mode=open：项目成员可编辑他人草稿工单、可代发起审批
  · 删除工单有独立校验（仅创建人/超管），不走 check_edit_permission
"""
    # Project 只有 manager，ProductionOrder 只有 creator（无 manager）。
    # 基类 _detect_user_link_field 做精确字段名匹配、_resolve_owner 用 hasattr/getattr
    # 取第一个非空 —— ['manager', 'creator'] 同时覆盖两个模型，无需引擎支持点号路径。
    user_link_fields = ['manager', 'creator']

    # ══════════════════════════════════════════════════════════
    #  跨模块静态方法（app_color_center / app_material_testing /
    #  app_formula / app_trial_production 多处直调，签名与语义保持不变）
    # ══════════════════════════════════════════════════════════

    @staticmethod
    def project_visibility_q(user, prefix=''):
        """项目负责人或成员。prefix 为空过滤 Project，工单用 'project__'。"""
        if user.is_superuser:
            return Q()
        return (
            Q(**{f'{prefix}manager': user})
            | Q(**{f'{prefix}members__user': user})
        )

    @staticmethod
    def order_visibility_q(user, project_prefix='project__', creator_field='creator'):
        """项目视野，再加上「没有项目、创建者是自己」。"""
        if user.is_superuser:
            return Q()
        return (
            RndAccessMixin.project_visibility_q(user, project_prefix)
            | Q(**{f'{project_prefix}isnull': True, creator_field: user})
        )

    @staticmethod
    def check_project_ownership(project, user):
        """验证用户是否属于该项目（负责人或成员），无权时抛出 PermissionDenied"""
        if user.is_superuser:
            return
        if project.manager_id == user.pk:
            return
        if project.members.filter(user=user).exists():
            return
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")

    # ══════════════════════════════════════════════════════════
    #  隔离引擎
    # ══════════════════════════════════════════════════════════

    def apply_isolation(self, qs):
        """L4/L5 门控的项目视野。

        只有 LAYERED（L4 或 L5 开启）才套项目视野；其余模式一律交给基类
        （超管/bypass/open → 原样返回；owner → 仅 owner + fail-closed）。
        LAYERED 下 Project / ProductionOrder 走项目视野、**不叠加**部门/工作组过滤；
        其他模型保持现状回落基类 L4/L5。
        """
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().apply_isolation(qs)

        user = self.request.user
        from app_project.models import Project
        from app_trial_production.models import ProductionOrder
        if qs.model is Project:
            return qs.filter(self.project_visibility_q(user)).distinct()
        if qs.model is ProductionOrder:
            return qs.filter(self.order_visibility_q(user)).distinct()
        return super().apply_isolation(qs)

    def check_object_permission(self, obj):
        """对象级：门控关闭 → 放行；门控开启 → 项目视野；owner 模式 → 基类 fail-closed。"""
        if self._isolation_mode() != self.ISOLATION_LAYERED:
            return super().check_object_permission(obj)

        user = self.request.user
        from app_project.models import Project
        if isinstance(obj, Project):
            self.check_project_ownership(obj, user)
            return True
        project = getattr(obj, 'project', None)
        if project is not None:
            self.check_project_ownership(project, user)
            return True
        if getattr(obj, 'creator_id', None) == user.pk:
            return True
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")


class DashboardAccessMixin(RndAccessMixin):
    """排产总览 — 仅研发工程师。视野继承 RndAccessMixin。"""

    module_code = 'trial_production.dashboard'
    module_name = '排产总览'
    module_description = (
        '排产总览。控制排产总览面板、只读排产日历页与事件接口。'
        '研发按项目成员隔离。'
    )
    module_notes = """
【视图】3 个（全部只读）
  · 排产总览面板（views/Dashboard.py:8 TrialDashboardView，工单列表 + 状态统计）
  · 只读排产日历页（views/SchedulingCalendar.py:12，月/周/日/日程切换，不可拖拽）
  · 日历事件数据接口（views/SchedulingCalendarApi.py:15，GET only）
  · 日历的「只读」靠不注入写 URL 保证：模板只有 EVENTS_URL 与 ORDER_DETAIL_URL，
    没有 SCHEDULE_URL / UNSCHEDULE_URL_PREFIX

【非视图消费点】
  · 菜单：顶级「试验排产中心」+ 2 个子项（排产总览 / 排产日历）
  · app_user/checks.py 的 REQUIRES_GATE + apply_isolation_presets 的 GATE_PRESETS
    都监控本 code 的 L4/L5 是否全关

【覆写方法】无（完整继承 RndAccessMixin 的 apply_isolation / check_object_permission）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 挤出工程师组 + 研发工程师组 + 研发管理层组
    （比 trial_production.rnd 多挤出组 —— 挤出工程师能看总览）
  L4=开  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 挤出工程师在 L1 层能进总览，但**看不到别人的工单**（项目视野不含他们）。
    想让挤出工程师看全部工单需走 trial_production.order_manage 的 bypass_role_groups
  · 三个视图都是 view_productionorder，无写操作，edit_mode 无实际作用
  · 日历页的基地下拉是 Subsidiary.objects.all() 全量下发，未做隔离
"""


class ExtrusionTaskAccessMixin(TrialProductionAccessMixin):
    """挤出任务 — 车间共享。

    L1–L3 通过后看全部工单，不按部门或项目收窄（ModuleAccessConfig 里
    trial_production.extrusion_task 的 L4/L5 保持关闭，即 ISOLATION_OPEN）。
    操作员不预先指定，完成挤出时写成提交人。
    """

    module_code = 'trial_production.extrusion_task'
    module_name = '挤出任务'
    module_description = (
        '挤出任务（车间共享）。控制排产工作台及排期接口、任务列表、开始挤出、产量登记。'
    )
    module_notes = """
【视图】12 个
  · 挤出排产工作台（views/ExtrusionBoard.py:11，日历 + 待排产池 + 生产中看板）
  · 工作台 4 个 API（views/ExtrusionBoardApi.py）：事件数据、排期、取消排期、统计指标
  · 待排产工单卡片（ExtrusionBoardApi.py:141，HTMX 片段）
  · 挤出任务列表/详情/开始挤出/记录表单（views/ExtrusionTask.py）
  · 产量登记（views/PelletSplit.py:44，成品颗粒 + 样条颗粒）
  · 工单开始挤出（views/ProductionOrder.py:936，建 ExtrusionTask + ColorMatchingTask）
  · 写操作有 check_edit_permission：ExtrusionBoardApi.py:48/105、
    ExtrusionTask.py:81、PelletSplit.py:118、ProductionOrder.py:943

【非视图消费点】
  · 工单详情页「开始挤出」按钮显隐（ProductionOrder.py:448 的
    ExtrusionTaskAccessMixin.user_has_access → order/detail.html:66 的 can_start_extrusion）
  · 菜单：顶级「挤出排产中心」+ 2 个子项
  · app_user/checks.py 的 MUST_STAY_OPEN 监控本 code
  · apply_isolation_presets 的 COPY_ROLE_GROUPS_FROM 把它当作
    trial_production.order_manage 角色组的复制源

【覆写方法】无（车间共享靠 DB 全关 = ISOLATION_OPEN）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 挤出工程师组 + 研发管理层组（不含研发工程师组）
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 ExtrusionTask.operator 启动前为 NULL（实测 3/25 为空）→
    edit_mode 配 owner 会让开始挤出全拒，必须用 open
  · 🔴 排期/取消排期/产量登记都是跨人操作（挤出工程师给研发创建的工单排期），
    edit_mode=open 才能保持现状
  · 本 mixin 继承根而非 RndAccessMixin → 无项目视野，与 order_manage 不同
  · app_user/checks.py 的 MUST_STAY_OPEN：任一隔离开关被打开即报 W002
"""


class OrderManageAccessMixin(RndAccessMixin):
    """工单管理 — 详情/打印。

    研发走父类的项目视野；挤出工程师与研发管理层通过
    ModuleAccessConfig(trial_production.order_manage) 的 role_groups 准入、
    bypass_role_groups 看全部工单。
    """

    module_code = 'trial_production.order_manage'
    module_name = '工单管理'
    module_description = (
        '工单管理（详情/打印）。控制排产工单详情页与 A4 打印页。'
        '研发按项目成员隔离。'
    )
    module_notes = """
【视图】2 个（app_trial_production/views/ProductionOrder.py）
  · 排产工单详情（:339 ProductionOrderDetailView）
  · 工单 A4 HTML 打印页（:898 ProductionOrderPrintView）
  · 详情页复用 ExtrusionTaskAccessMixin 算「开始挤出」按钮（:448）
  · 两个视图都走 get_object_or_deny，无写操作

【非视图消费点】
  · 无附件 / 无自动补全 / 无菜单直接挂载
    （菜单里工单详情是从排产总览/日历跳转进入，不作为独立菜单项）
  · apply_isolation_presets 的 COPY_ROLE_GROUPS_FROM 从
    trial_production.extrusion_task 整体复制角色组到本 code 的
    role_groups 与 bypass_role_groups

【覆写方法】无（继承 RndAccessMixin 项目视野；挤出工程师/研发管理层靠
  bypass_role_groups 看全部）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 挤出工程师组 + 研发工程师组 + 研发管理层组
  L4=开  L5=关  所有者隔离=关  edit_mode=owner
  bypass_role_groups = 挤出工程师组 + 研发管理层组
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 角色组必须与 trial_production.extrusion_task 保持同步 ——
    原来靠 OrderManageAccessMixin.has_permission() 的跨模块兜底，
    覆写删除后改由 apply_isolation_presets 复制。
    **在 Admin 给 extrusion_task 加新角色组时必须手动同步到本 code**，
    否则新角色会丢掉工单详情/打印权限
  · 研发管理层（GENERAL_MANAGER / SR_PROJECT_CLERK / RD_MANAGER）在
    bypass_role_groups 里 → 能看全部工单（这是原有行为，回填时必须保留）
  · 与 trial_production.dashboard 的区别：本 code 的挤出组走 bypass 看全部，
    dashboard 的挤出组只过 L1 但仍受项目视野约束
"""
