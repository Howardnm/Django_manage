from app_user.mixins import UnifiedAccessMixin


class WorkflowAccessMixin(UnifiedAccessMixin):
    """审批流程模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'workflow'
    module_name = '流程审批中心'
    module_description = (
        '流程审批中心。控制流程定义编辑、我的待办/已办/发起、任务签收转交退回、审批与取消流程。'
    )
    module_notes = """
【视图】13 个（app_workflow/views.py，路由 app_workflow/urls.py:18-35）
  · 流程定义 列表/BPMN 编辑器/保存/删除/启停
  · 我的待办任务、我的已办任务、我发起的流程
  · 任务 签收/转交/退回（退回必填原因）
  · 流程实例详情（GET + POST，POST 处理 APPROVE/REJECT 与步骤表单数据）
  · 取消流程实例（视图内自行校验 instance.started_by == request.user）

【非视图消费点】
  · 个人工作台「我已发的流程 / 待办 / 已办」卡片显隐
    （app_panel/mixins.py:58 的 WorkspaceWorkflowCardMixin.user_has_workflow_access
    → PersonalWorkspaceView.py:28）
  · 菜单：顶级「流程审批中心」+ 4 个子项

【覆写方法】无。

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 本 mixin 完全没有 L4/L5 隔离：所有视图在 get() 里手写
    filter(assigned_to=user) / filter(started_by=user) / candidate_users / candidate_groups
    —— 改 DB 开关对这些视图无效
  · 审批人解析走 app_workflow/resolver.py 的 OrgRoleAssignment 三级回退链
    （workgroup → department → subsidiary），与本 module_code 无关
  · 任务候选判定在 services.py:371-379（candidate_groups ∩ user.review_groups）
  · WorkflowDefinition / Task / Instance 均无 user_link_fields 对应字段，
    edit_mode 配 owner 会因探测不到 owner 而 fail-closed（本轮无 check_edit_permission 调用，影响有限）
"""
