from app_user.mixins import UnifiedAccessMixin

class BasicResearchAccessMixin(UnifiedAccessMixin):
    """预研项目模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'basic_research'
    module_name = '基础研究中心'
    module_description = (
        '基础研究中心。控制基础研究项目列表/新增/编辑/详情、节点进度更新、节点失败申报。'
        '按负责人做部门隔离。'
    )
    module_notes = """
【视图】7 个（app_basic_research/views.py）
  · 预研项目 列表/新增/编辑/详情
  · 节点进度更新（ResearchProjectNodeUpdateView）
  · 节点失败申报（ResearchNodeFailedView）
  · BasicResearchObjectView 是内部基类，只做 check_object_permission(project)
  · 节点两个 POST 是 HTMX（返回 204 + HX-Refresh），编辑权拒绝走
    _edit_denied_refresh() 而非 raise（HTMX 会吞掉 403 JSON）

【非视图消费点】
  · 自动补全：research_project（app_basic_research/apps.py:21）
  · 附件：ResearchProject（apps.py:30，分类 REPORT/DATA/LITERATURE/OTHER）
  · 菜单：顶级「基础预研中心」

【覆写方法】无（纯 user_link_fields=['manager']）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=开  L5=关  所有者隔离=关  edit_mode=dept
  无 l4/l5_bypass_min_level

【注意】
  · L4-only 模块：check_object_permission 的放行集合 = {owner} ∪ {同部门}，
    edit_mode=dept 与之精确等价 —— 这是唯一能用 dept 档做到行为不变的模块
  · ResearchProject.manager 100% 有值，不会触发 LAYERED 的 fail-closed
"""
    user_link_fields = ['manager']


class BasicResearchConfigMixin(BasicResearchAccessMixin):
    """分类与阶段。组织级共享资源，没有负责人。"""

    module_code = 'basic_research.config'
    module_name = '基础研究配置'
    module_description = (
        '基础研究配置。控制基础研究分类及其阶段的列表与增删改。'
        '无 owner，不做隔离。'
    )
    module_notes = """
【视图】4 个（app_basic_research/views_config.py）
  · 分类 列表/新增/编辑/删除，阶段跟分类表单一起保存

【当前 DB 配置】上线后配成与 project.shared_config 相同
  L4=关  L5=关  所有者隔离=关  edit_mode=open

【注意】
  · ResearchCategory 没有负责人字段：edit_mode 配 owner/dept/group 会让整个模块不可编辑
  · 权限码统一用 change_researchproject
"""
    user_link_fields = []
