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
        '注塑任务。注塑操作员共享全部任务（L4/L5/所有者隔离全部关闭）；'
        '需 view/change_injectiontask。'
    )
    user_link_fields = ['operator']


class MoldManageAccessMixin(UnifiedAccessMixin):
    """模具台账管理权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    模具台账不做 L4/L5 数据隔离：MoldType 无所有者字段，对象级/数据隔离不适用，
    纯靠模块准入（L1 角色 + L2 等级 + 视图层 L3 权限码）把关。
    """

    module_code = 'mold_injection.mold'
    module_name = '模具台账'
    module_description = '模具台账。不做 L4/L5 隔离，纯模块准入；需 view/add/change_moldtype。'
