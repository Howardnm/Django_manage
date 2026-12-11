from django.core.exceptions import PermissionDenied
from django.db.models import Q
from app_user.mixins import UnifiedAccessMixin


class ProjectAccessMixin(UnifiedAccessMixin):
    """项目模块权限管控。

    支持协同成员、销售成员，以及组/部门/子公司组织负责人穿透查看。
    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    组织负责人只放行查看，编辑仍走 check_edit_permission。
    """

    module_code = 'project'
    module_name = '项目管理中心'
    module_description = (
        '项目管理中心。控制项目增删改查、配方过程、成员管理、节点操作、报告导出、全景看板。'
        '按负责人隔离。'
    )
    module_notes = """
【视图】21 个，跨 app_project / app_panel / app_formula / app_form_management
  · 项目列表/创建/编辑/详情/变更记录（app_project/views/Project.py）
  · 项目配方过程页、客户竞品工单创建、工单均值回写、测试任务退回
    （app_project/views/ProjectFormulaProcess.py）
  · 协同成员增删、销售成员增删（ProjectMember.py / ProjectSalesMember.py）
  · 节点常规更新/失败/客户反馈（ProjectNode.py）
  · 项目报告导出（ProjectReport.py）
  · 项目全景看板（app_panel/views/ProjectOverviewView.py，继承本 mixin 而非 PanelAccessMixin）
  · 配方创建中转（app_formula/views/LabFormula.py 的 FormulaPrepareView）
  · 项目关联表单总览（app_form_management/views.py 的 ProjectFormListView）

【非视图消费点】
  · 自动补全：commercial_project（app_project/apps.py:24）
  · 附件：ProjectRepository（app_repository/apps.py:38，permission_parent_chain='project'，
    write_requires_edit_permission=True → 上传/删除仅项目负责人）
  · MCP 工具：search_projects、get_project_details
    （app_mcp_server/tools/projects.py:74,116,124，权限码 app_project.view_project）
  · 菜单：顶级「项目管理中心」+ 6 个子项
  · app_user/checks.py 标注本模块不适用 owner 隔离

【覆写方法】
  · _org_leader_project_q(user)：按 OrgRoleAssignment.role.scope 构造
    workgroup / department / subsidiary 三段 Q（只认指派、不看 User.subsidiary、含副职）
  · _leads_project_org(user, project)：对象级单查询判组织负责人只读可见
  · get_queryset()：基类隔离结果 ∪ members__user ∪ sales_members__user
    ∪（仅 Project 模型）组织负责人穿透 —— 是「并集」，会绕过 owner 隔离
  · check_object_permission()：基类抛 PermissionDenied 后依次试
    协同成员 / 销售成员 / 组织负责人，全部失败才 raise

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=开  L5=开  所有者隔离=关  edit_mode=owner
  l4_bypass_min_level=14  l5_bypass_min_level=14（全库唯一配置等级跳过的模块）

【注意】
  · 🔴 绝不能配 enforce_owner_isolation：get_queryset 的并集穿透会绕过它，
    开了也只是「仅 owner + 成员穿透」，与「最严格」承诺不符
  · 🔴 edit_mode 不要配 dept/group：l4/l5_bypass_min_level=14 会让等级≥14 的用户
    跨部门编辑；且 test_edit_permissions.py / test_behaviors.py 断言 owner-only
  · 编辑权限只认项目负责人（manager），协同成员/销售成员/组织负责人仅可查看
  · ProjectRepositoryFileAccessMixin（app_repository/mixins.py:92）继承本类但
    不声明 module_code —— sync_rbac_modules 按类名字母序会把它当作 project 的
    归属类，改描述请改本类，不要在子类上写
"""
    user_link_fields = ['manager']

    def _org_leader_project_q(self, user):
        """组织角色指派对应的项目可见范围。

        只认 OrgRoleAssignment 的 role.scope，不看 User.subsidiary，也不跨级升级：
        组长只看负责人属于该工作组的项目，部门负责人只看本部门，子公司负责人只看本公司。
        含副职（不筛 is_primary）。空指派是空子查询，匹配不到行。
        """
        from app_user.models import OrgRoleAssignment

        assigned = OrgRoleAssignment.objects.filter(user=user)
        return (
            Q(manager__work_groups__in=assigned.filter(
                role__scope='workgroup',
                workgroup__is_active=True,
            ).values('workgroup_id'))
            | Q(manager__department_id__in=assigned.filter(
                role__scope='department',
                department__isnull=False,
            ).values('department_id'))
            | Q(manager__subsidiary_id__in=assigned.filter(
                role__scope='subsidiary',
                subsidiary__isnull=False,
            ).values('subsidiary_id'))
        )

    def _leads_project_org(self, user, project):
        """对象级：一条查询判断用户是否因组织指派只读可见该项目。"""
        from app_user.models import OrgRoleAssignment

        manager = getattr(project, 'manager', None)
        if manager is None:
            return False
        scope_q = Q(
            role__scope='workgroup',
            workgroup__is_active=True,
            workgroup__members=manager,
        )
        if manager.department_id:
            scope_q |= Q(role__scope='department', department_id=manager.department_id)
        if manager.subsidiary_id:
            scope_q |= Q(role__scope='subsidiary', subsidiary_id=manager.subsidiary_id)
        return OrgRoleAssignment.objects.filter(user=user).filter(scope_q).exists()

    def get_queryset(self):
        """L4/L5 隔离结果 ∪ 协同成员/销售成员 ∪ 组织负责人穿透。"""
        from app_project.models import Project

        user = self.request.user
        qs = super().get_queryset()

        if qs is None:
            return None

        if hasattr(qs.model, 'members'):
            member_q = Q(members__user=user)
            # 销售成员同样可穿透查看（了解自己的销售项目）
            if hasattr(qs.model, 'sales_members'):
                member_q |= Q(sales_members__user=user)
            # 组织负责人穿透只加在 Project 上，避免绩效规则/全局配置表被误放行
            if qs.model is Project:
                member_q |= self._org_leader_project_q(user)
            # `super().get_queryset()` 的 distinct 状态不确定：
            #   - 超管路径直接返回 qs（非 distinct）
            #   - L5 隔离开启时返回 .distinct()
            # Django 的 `|` 合并要求两侧 distinct 状态一致，故两侧都显式 .distinct()，
            # 再整体去重（对已 distinct 的查询，.distinct() 幂等）。
            return (qs.distinct() | qs.model.objects.filter(member_q).distinct()).distinct()

        return qs

    def check_object_permission(self, obj):
        """对象级检查：(负责人/同部门/同组) OR 协同成员/销售成员 OR 组织负责人。"""
        from app_project.models import Project

        user = self.request.user
        if user.is_superuser:
            return True

        try:
            return super().check_object_permission(obj)
        except PermissionDenied:
            # 协同成员穿透查看
            if hasattr(obj, 'members') and obj.members.filter(user=user).exists():
                return True
            # 销售成员穿透查看（了解自己的销售项目）
            if hasattr(obj, 'sales_members') and obj.sales_members.filter(user=user).exists():
                return True
            if isinstance(obj, Project) and self._leads_project_org(user, obj):
                return True
            raise


class PerformanceManagementMixin(ProjectAccessMixin):
    """绩效管理写操作权限 — 高职级人员操作评分规则。"""

    module_code = 'project.performance_management'
    module_name = '绩效管理'
    module_description = (
        '绩效规则写操作。控制节点评分规则与项目等级因子规则的增删改查。'
        '两模型无 owner，不做隔离。'
    )
    module_notes = """
【视图】7 个，跨 app_project + app_repository
  · 节点评分规则 新增/编辑/删除（app_project/views/PerformanceRule.py）
  · 项目等级因子 GradeFactor 列表/新增/编辑/删除（app_repository/views/GradeFactor.py）
    —— 跨 app 复用本 mixin，权限码是 app_repository.*_gradefactor

【非视图消费点】
  · 菜单：项目子项「项目评分规则」+ admin 子项「项目等级因子设置」

【覆写方法】无（继承 ProjectAccessMixin 全套穿透；仅换 module_code）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发管理层组（唯一角色组，研发工程师不可写）
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · NodeScoreRule / GradeFactor 均无任何关系字段 → edit_mode 必须 open，
    配 owner/dept/group 会让整个模块不可编辑（app_user/checks.py 的 W004 会告警）
  · NodeScoreRuleDeleteView 的 delete() 是死代码（Django 6 的 BaseDeleteView.post
    不调 self.delete()），删除逻辑实际走 form_valid()
  · 与 project.performance_read 的区别：本 code 只配管理层管写，读走另一个 code
"""


class PerformanceRuleReadMixin(ProjectAccessMixin):
    """绩效规则查看权限 — 研发工程师 + 业务经理查看。"""

    module_code = 'project.performance_read'
    module_name = '绩效规则查看'
    module_description = (
        '绩效规则查看。控制节点评分规则列表（只读）。模型无 owner 字段，不做数据隔离。'
    )
    module_notes = """
【视图】1 个（app_project/views/PerformanceRule.py 的 NodeScoreRuleListView）
  · 只有列表，无详情/编辑 —— 写操作走 project.performance_management

【非视图消费点】
  · 菜单：项目子项「项目评分规则」（写权限码是 change_project，读视图走本 code）

【覆写方法】无

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 与 project.performance_management 是「读 / 写」拆分：本 code 开放给研发工程师，
    写 code 只给管理层
  · NodeScoreRule 无 owner 字段，edit_mode 必须 open
"""


class SharedConfigMixin(ProjectAccessMixin):
    """全局配置表权限 — 组织级共享资源。"""

    module_code = 'project.shared_config'
    module_name = '全局配置表'
    module_description = (
        '全局配置表。控制业务板块、不合格原因、客户意见类型三张表的列表与增删改。'
        '无 owner，不做隔离。'
    )
    module_notes = """
【视图】12 个 = 3 张配置表 × CRUD
  · 业务板块（app_project/views/BusinessSegment.py）
  · 不合格原因（FailureReason.py）
  · 客户意见类型（FeedbackType.py）
  · 每张表 4 个视图：List / Create / Update / Delete
  · Update/Delete 走 get_object_or_deny + check_edit_permission

【非视图消费点】
  · 菜单：项目管理中心下 3 个子项（业务板块类型 / 不合格原因类型 / 客户意见类型）

【覆写方法】无（继承 ProjectAccessMixin 的并集穿透，
  但三个模型均无 members / sales_members 字段，穿透是 no-op）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 三个模型无任何关系字段：edit_mode 配 owner/dept/group 会让整个模块不可编辑
    （app_user/checks.py 的 W004 会告警）
  · 权限码统一用 change_project（连 List 视图也是），没有独立的 view 权限码
"""
