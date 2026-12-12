"""试验排产中心权限 mixin — 5 个纯声明 mixin，零覆写。

按**用途**拆分，每个 mixin 只声明 `module_code` + `user_link_fields`，
所有权限行为（L4/L5/所有者隔离/edit_mode/role_groups）都在 Admin 的
`ModuleAccessConfig` 里配置。引擎的隔离开关是**模块级单值**，
所以「列表全量 / 详情只读 / 写操作仅创建人 / 车间共享」四种组合
必须拆成独立 code 才能各自配置。

| module_code                        | 用途              | L4/L5/owner | role_groups        |
|------------------------------------|-------------------|-------------|--------------------|
| `trial_production`                 | 自动补全（搜索）  | 全关        | 研发 + 管理层      |
| `trial_production.list`            | 总览 + 日历列表   | 全关        | 研发 + 管理层      |
| `trial_production.detail_view`     | 详情 + 打印（只读）| 全关        | 研发 + 管理层 + 挤出|
| `trial_production.detail_write`    | 创建/编辑/审批/删除| owner 开    | 研发 + 管理层      |
| `trial_production.extrusion_task`  | 挤出排产工作台     | 全关        | 挤出 + 管理层      |

分权靠 L1 角色组：挤出工程师的 Django 权限码含 add/change/delete_productionorder
（与研发完全相同），L3 不区分。
"""

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from app_user.mixins import UnifiedAccessMixin


class TrialProductionAccessMixin(UnifiedAccessMixin):
    """排产自动补全（搜索）— 纯声明，无覆写。

    Admin 配 L4/L5/所有者隔离全关 → 全量搜索（研发能搜到别人项目的配方名/项目名）。
    """

    module_code = 'trial_production'
    module_name = '试验排产中心'
    module_description = (
        '试验排产中心。控制排产相关 TomSelect 自动补全的各搜索项（配方/项目/客户等）。'
        '全量搜索，不做数据隔离。'
    )
    module_notes = """
【视图】1 个（app_trial_production/views/Autocomplete.py:22 TrialAutocompleteView）
  · TomSelect 自动补全 API，9 个 model 分支：formula / project / project_pending /
    process_profile / mold / test_config / customer 等
  · permission_required 未声明 → 继承 []
  · 排产总览、挤出列表、项目竞品页三处共用

【非视图消费点】
  · 3 个静态方法被跨模块复用（project_visibility_q / order_visibility_q /
    check_project_ownership）：app_color_center、app_material_testing、
    app_formula、app_trial_production 自身

【覆写方法】无 —— 纯声明，权限全部在 Admin 配置

【当前 DB 配置】快照，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组（不含挤出组）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 全量搜索：研发能搜到别人项目的配方名/项目名/客户名。
    已确认「按创建人鉴权，不需要项目协同成员」—— 搜索不需要隔离
  · Customer 无任何 owner 字段：若误开所有者隔离会 fail-closed 返回空
  · 菜单「试验排产中心」绑的是 trial_production.list，不是本 code
"""
    user_link_fields = ['creator']

    # ══════════════════════════════════════════════════════════
    #  跨模块静态方法（app_color_center / app_material_testing /
    #  app_formula / app_trial_production 多处直调，签名与语义保持不变）
    #
    #  静态方法不是权限覆写，不影响引擎行为；保留是因为其他模块仍在用。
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
            TrialProductionAccessMixin.project_visibility_q(user, project_prefix)
            | Q(**{f'{project_prefix}isnull': True, creator_field: user})
        )

    @staticmethod
    def check_project_ownership(project, user):
        """验证用户是否属于该项目（负责人或成员），无权时抛出 PermissionDenied。

        供「创建工单」等需要校验项目归属的场景作为**业务校验**调用
        （不走 mixin 的 check_object_permission，避免与 owner 模式冲突）。
        """
        if user.is_superuser:
            return
        if project.manager_id == user.pk:
            return
        if project.members.filter(user=user).exists():
            return
        raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")


class TrialOrderListAccessMixin(UnifiedAccessMixin):
    """排产总览 + 只读日历（列表）— 纯声明，无覆写。

    Admin 配 L4/L5/所有者隔离全关 → 列表全量，研发看到全部工单。
    """

    module_code = 'trial_production.list'
    module_name = '排产总览'
    module_description = (
        '排产总览。控制排产总览面板、只读排产日历页与日历事件接口。'
        '列表全量，研发可见全部工单。'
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

【覆写方法】无 —— 纯声明，权限全部在 Admin 配置

【当前 DB 配置】快照，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组（不含挤出组 —— 挤出不能看总览）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 列表全量：研发看到全部工单（含项目名称 / 客户交期 / 创建人），
    但点详情/打印归 detail_view、编辑/删除归 detail_write
  · 总览统计卡（Dashboard.py:41 的 apply_isolation）跟着列表走全量
  · 日历页的基地下拉是 Subsidiary.objects.all() 全量下发，未做隔离
  · app_user/checks.py 的 MUST_STAY_OPEN 监控本 code：任一隔离开关被打开即报 W002
"""
    user_link_fields = ['creator']


class TrialOrderViewAccessMixin(UnifiedAccessMixin):
    """工单详情 + 打印（只读）— 纯声明，无覆写。

    Admin 配 L4/L5/所有者隔离全关 + role_groups 含挤出组 →
    研发与挤出都能打开任意工单的详情与打印页（车间需要看工艺参数）。
    """

    module_code = 'trial_production.detail_view'
    module_name = '工单详情'
    module_description = (
        '工单详情与打印（只读）。控制排产工单详情页与 A4 打印页。'
        '研发与挤出工程师均可查看全部工单。'
    )
    module_notes = """
【视图】2 个（app_trial_production/views/ProductionOrder.py）
  · 排产工单详情（:339 ProductionOrderDetailView）
  · 工单 A4 HTML 打印页（:898 ProductionOrderPrintView）
  · 两个视图都走 get_object_or_deny（内部用未过滤 queryset + check_object_permission）
  · 详情页复用 ExtrusionTaskAccessMixin 算「开始挤出」按钮（:448）

【非视图消费点】无（无附件 / 无自动补全 / 无菜单直接挂载）

【覆写方法】无 —— 纯声明，权限全部在 Admin 配置

【当前 DB 配置】快照，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组 + 挤出工程师组
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 role_groups 含挤出组是**需求**：挤出流程 5 处 redirect 到工单详情页
    （ExtrusionTask.py:66,71,84,92,100,103），工艺参数在详情页展示
  · 只读：详情页的「编辑 / 发起审批 / 删除」入口归 detail_write（owner 隔离），
    「开始挤出 / 产量登记」归 extrusion_task（车间共享）
  · 详情页展示了配方与工艺参数 —— 挤出工程师可见
  · app_user/checks.py 的 MUST_STAY_OPEN 监控本 code
"""
    user_link_fields = ['creator']


class TrialOrderWriteAccessMixin(UnifiedAccessMixin):
    """工单创建 / 编辑 / 发起审批 / 删除（写操作）— 纯声明，无覆写。

    Admin 配 `enforce_owner_isolation=True` + `user_link_fields=['creator']` →
    仅创建人可编辑/删除/发起审批。`role_groups` 只含研发 + 管理层（挤出不能改工单）。
    """

    module_code = 'trial_production.detail_write'
    module_name = '工单写操作'
    module_description = (
        '工单写操作。控制工单创建/编辑/发起审批/删除草稿、工艺方案参数查询。'
        '仅创建人可改（所有者隔离）。'
    )
    module_notes = """
【视图】6 个（app_trial_production/views/）
  · 排产工单 创建（ProductionOrder.py:486 ProductionOrderCreateView）
  · 编辑（:655 ProductionOrderUpdateView，仅草稿状态可编辑）
  · DRAFT → 发起审批流程（:803 ProductionOrderStartWorkflowView）
  · 从配方过程页点「试验排产」（:834 ProductionOrderInitiateView）
  · 删除草稿工单（:878 ProductionOrderDeleteView，仅创建人/超管）
  · 工艺方案参数查询（process_profile_params.py:21 ProcessProfileParamsView，
    供工单页换方案时覆盖输入框）

【非视图消费点】无

【覆写方法】无 —— 纯声明，权限全部在 Admin 配置

【当前 DB 配置】快照，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组（🔴 不含挤出组）
  L4=关  L5=关  所有者隔离=开  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 所有者隔离必须开启：`sync_rbac_modules` 创建记录时写死
    enforce_dept_isolation=True、owner=False，不回填就是全量可编辑。
    由 apply_isolation_presets 的 OWNER_ISOLATION_PRESETS 保证
  · 🔴 role_groups 绝不能含挤出组：挤出工程师的 Django 权限码含
    add/change/delete_productionorder（与研发完全相同），L3 不区分，
    配了挤出组 = 挤出能编辑/删除工单
  · 创建工单时校验的是**项目归属**（check_project_ownership 静态方法），
    不是工单 owner（工单还没保存，owner 是自己）
  · ProductionOrderDeleteView 另有手写 creator_id 校验（:885），
    与引擎 owner 模式重复但更严格，保留
"""
    user_link_fields = ['creator']


class ExtrusionTaskAccessMixin(UnifiedAccessMixin):
    """挤出排产工作台（车间共享）— 纯声明，无覆写。

    Admin 配 L4/L5/所有者隔离全关 + `edit_mode=open` →
    挤出工程师看全部工单、可排期/取消排期/登记产量。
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

【覆写方法】无 —— 纯声明，权限全部在 Admin 配置

【当前 DB 配置】快照，以 Admin 实际值为准
  role_groups = 挤出工程师组 + 研发管理层组（不含研发工程师组）
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 ExtrusionTask.operator 启动前为 NULL（实测 3/25 为空）→
    edit_mode 配 owner 会让开始挤出全拒，必须用 open
  · 🔴 排期/取消排期/产量登记都是跨人操作（挤出工程师给研发创建的工单排期），
    edit_mode=open 才能保持现状
  · 🔴 研发工程师不在 role_groups → 不能进排产工作台（这是与研发的分权点）
  · app_user/checks.py 的 MUST_STAY_OPEN：任一隔离开关被打开即报 W002
"""
    user_link_fields = ['operator']
