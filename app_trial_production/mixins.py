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
    module_description = '试验排产中心基础（子模块继承的默认隔离，creator/操作员等所有者维度）。'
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
        '排产发起/审批。仅研发工程师，按项目负责人/成员隔离。'
        'L4 与 L5 都关闭时对准入成员完全开放；任一开启即恢复项目视野。'
    )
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
    module_description = '排产总览。仅研发工程师，按项目负责人/成员隔离。L4 与 L5 都关闭时完全开放。'


class ExtrusionTaskAccessMixin(TrialProductionAccessMixin):
    """挤出任务 — 车间共享。

    L1–L3 通过后看全部工单，不按部门或项目收窄（ModuleAccessConfig 里
    trial_production.extrusion_task 的 L4/L5 保持关闭，即 ISOLATION_OPEN）。
    操作员不预先指定，完成挤出时写成提交人。
    """

    module_code = 'trial_production.extrusion_task'
    module_name = '挤出任务'
    module_description = '挤出任务。挤出工程师共享全部工单。操作员在完成挤出时写入，不预先指定。'


class OrderManageAccessMixin(RndAccessMixin):
    """工单管理 — 详情/打印。

    研发走父类的项目视野；挤出工程师与研发管理层通过
    ModuleAccessConfig(trial_production.order_manage) 的 role_groups 准入、
    bypass_role_groups 看全部工单。
    """

    module_code = 'trial_production.order_manage'
    module_name = '工单管理'
    module_description = (
        '工单管理详情/打印。研发按项目负责人/成员隔离；挤出工程师看全部。'
        '角色组需与 trial_production.extrusion_task 保持同步（apply_isolation_presets 负责复制），'
        '否则新角色会丢掉工单详情权限。'
    )
