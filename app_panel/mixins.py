from app_user.mixins import UnifiedAccessMixin


class PanelAccessMixin(UnifiedAccessMixin):
    """工作台看板模块基础权限 — L1/L2/L4/L5 通过 module_code 从 DB 动态读取。"""

    module_code = 'panel'
    module_name = '看板工作台'
    module_description = (
        '看板工作台。控制个人工作台、系统总览、项目统计、成员绩效、外部客户行为全览。'
        '不做数据隔离。'
    )
    module_notes = """
【视图】6 个（app_panel/views/）
  · 个人工作台（PersonalWorkspaceView，permission_required=[]）
  · 系统总览（SystemOverviewView，全系统资源统计 + 30 天新增）
  · 项目统计看板（ProjectStatisticsView，节点状态/轮次/异常 10 维度分桶）
  · 成员协同绩效列表与明细（PerformanceView，路由在 app_project/urls.py）
  · 外部客户行为全览（CustomerActivityView，读 ExternalMemberActivity）

【非视图消费点】
  · 首页「进入个人工作台」按钮显隐（HomeView.py:19 的 PanelAccessMixin.user_has_access
    → templates/apps/app_panel/home.html:30 的 has_panel_access）
  · 菜单：顶级「看板工作台」+ 5 个子菜单
  · ⚠️ 绩效看板子菜单挂在 project 模块下，但实际视图由本 code 准入

【覆写方法】PanelAccessMixin 本身无覆写。
  两个 CardMixin（WorkspaceFormCardMixin / WorkspaceWorkflowCardMixin）继承本类但
  不声明 module_code，只提供类方法 user_has_form_access / user_has_workflow_access，
  分别委托 FormManagementAccessMixin / WorkflowAccessMixin 的 user_has_access。
  唯一调用点：PersonalWorkspaceView.py:27-28

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 sync_rbac_modules 按类名字母序遍历，同名 code 后者覆盖前者 ——
    本 code 实际归属 WorkspaceWorkflowCardMixin（app_panel），
    它没有自己的描述属性，继承本类，所以改描述请改本类、不要在 CardMixin 上写
  · 个人工作台内的表单/流程卡片另由 form_management / workflow 各自门控
    （Auth-Before-Query：未过鉴权则不查库）
  · 统计类页面需 app_project.view_project，客户行为需 app_repository.view_customer
"""


class HomeAccessMixin(UnifiedAccessMixin):
    """系统首页基础权限 — 独立 module_code='home'，与看板工作台（panel）权限解耦。

    L1/L2: HomeAccessMixin (module_code='home') 从 DB 读取。
    L3: 显式声明 [] — 本页为零数据库查询的纯静态页面，无适用 L3 权限码。

    注意：module_code='home' 的 ModuleAccessConfig 需通过
    python manage.py sync_rbac_modules 创建，并在 Admin 中配置 role_groups；
    未配置时 fail-closed（仅超管可访问首页）。
    """

    module_code = 'home'
    module_name = '系统首页'
    module_description = (
        '系统首页与个人入口。控制系统首页、个人资料页、MCP API Key 生成、修改密码。'
        '无 L3 权限码。'
    )
    module_notes = """
【视图】4 个，跨 app_panel + app_user
  · 系统首页（app_panel/views/HomeView.py，纯静态介绍页，登录后安全兜底）
  · 个人资料只读页（app_user/views.py:263 ProfileView）
  · 个人 MCP API Key 生成/刷新（app_user/views.py:281 GenerateMcpApiKeyView）
  · 修改密码（app_user/views.py:355 ChangePasswordView）
  · 四个视图的 permission_required 都是 []

【非视图消费点】无（不注册自动补全 / 附件；菜单里 panel_home 挂在 panel 下，不是 home）

【覆写方法】无（仅 permission_required=[]）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 全部 6 个角色组（配色/注塑/挤出/研发工程师/研发管理层/测试）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 与 panel 解耦：panel 管工作台，home 管首页与个人入口。
    菜单「看板工作台」绑的是 panel，不是 home
  · 未配置角色组时 fail-closed（仅超管可访问首页）
"""
    permission_required = []  # 纯静态页面，零数据查询


# ══════════════════════════════════════════════════════════
#  个人工作台卡片权限 Mixin（组合对应模块权限，统一管理）
# ══════════════════════════════════════════════════════════

class WorkspaceFormCardMixin(PanelAccessMixin):
    """个人工作台 - 表单卡片权限。

    门控链：PanelAccessMixin (L1/L2) → FormManagementAccessMixin (L1 module_code='form_management')
    用于「我提交的表单」卡片的可见性判断和数据查询的门控。
    """

    @classmethod
    def user_has_form_access(cls, user) -> bool:
        """检查用户是否有表单模块访问权限。"""
        from app_form_management.mixins import FormManagementAccessMixin
        return FormManagementAccessMixin.user_has_access(user)


class WorkspaceWorkflowCardMixin(PanelAccessMixin):
    """个人工作台 - 流程卡片权限。

    门控链：PanelAccessMixin (L1/L2) → WorkflowAccessMixin (L1 module_code='workflow')
    用于「我已发的流程」「待办任务」「已办任务」卡片的可见性判断和数据查询的门控。
    """

    @classmethod
    def user_has_workflow_access(cls, user) -> bool:
        """检查用户是否有流程模块访问权限。"""
        from app_workflow.mixins import WorkflowAccessMixin
        return WorkflowAccessMixin.user_has_access(user)
