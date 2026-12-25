from app_user.mixins import UnifiedAccessMixin


class InjectionTaskAccessMixin(UnifiedAccessMixin):
    """注塑任务权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    车间共享：ModuleAccessConfig(mold_injection.task) 的 L4/L5/所有者隔离
    全部保持关闭，引擎判定为 ISOLATION_OPEN，无需在 mixin 里覆写放行。
    """

    module_code = 'mold_injection.task'
    module_name = '注塑任务'
    module_description = (
        '注塑任务。控制注塑任务列表、详情、完成注塑。'
        '车间共享，准入成员可见全部任务。'
    )
    module_notes = """
【视图】3 个（app_mold_injection/views/injection.py）
  · 注塑任务列表（InjectionTaskListView）
  · 注塑任务详情（InjectionDetailView）
  · 完成注塑（InjectionCompleteView，POST 有 check_edit_permission:166）

【非视图消费点】
  · 菜单：顶级「模具注塑中心」绑的是本 code（不是 mold_injection.mold）

【覆写方法】无（车间共享靠 DB 开关全关 = ISOLATION_OPEN，无需覆写放行）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 注塑工程师组 + 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 InjectionTask.operator 完成前为 NULL（services.complete_task 才写入，
    实测 8/20 为空）→ edit_mode 配 owner 会让完成注塑 100% 被拒、产线停摆
  · app_user/checks.py 的 MUST_STAY_OPEN 监控本 code：任一隔离开关被打开即报 W002
  · 菜单与 mold_injection.mold 的角色组差异：注塑组在本 code 里但不在 mold 里，
    所以注塑人员看得到「模具注塑中心」菜单但打不开「模具台账」子项
"""
    user_link_fields = ['operator']


class MoldManageAccessMixin(UnifiedAccessMixin):
    """模具台账管理权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    模具台账不做 L4/L5 数据隔离：MoldType 无所有者字段，对象级/数据隔离不适用，
    纯靠模块准入（L1 角色 + L2 等级 + 视图层 L3 权限码）把关。
    """

    module_code = 'mold_injection.mold'
    module_name = '模具台账'
    module_description = (
        '模具台账。控制模具列表/添加/编辑。'
        '模具无 owner 字段，不做数据隔离，纯模块准入。'
    )
    module_notes = """
【视图】7 个（app_mold_injection/views/mold.py、package.py）
  · 模具台账列表（MoldTypeListView）
  · 添加模具（MoldTypeCreateView）
  · 编辑模具（MoldTypeUpdateView）
  · 注塑组合包 列表/新增/编辑/删除（package.py）
  · ⚠️ 三个视图的 get_queryset 都硬写 self.model.objects.all()，绕过引擎隔离

【非视图消费点】无（不注册自动补全 / 附件）
  · 菜单：挂在「模具注塑中心」下的子项「模具台账」，
    父级 module_access_code 是 mold_injection.task（不是本 code）
  · ⚠️ app_trial_production/views/Autocomplete.py:124-129 的 model_name=='mold'
    分支直接查 MoldType，不走本 mixin

【覆写方法】无。

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组（不含注塑工程师组）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 MoldType 无任何关系字段 → edit_mode 配 owner/dept/group 会 fail-closed
    全拒（app_user/checks.py 的 OWNER_ISOLATION_UNSAFE 有标注）
  · 三个视图绕过引擎隔离，即使开启 L4/L5 也不生效
  · 角色组不含注塑组 → 注塑人员能通过父菜单的 L1 但会被本 code 的 L1 拒绝
"""

