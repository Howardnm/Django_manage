from app_user.mixins import UnifiedAccessMixin

class FormulaAccessMixin(UnifiedAccessMixin):
    """实验配方模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'formula'
    module_name = '实验配方库'
    module_description = (
        '实验配方库。控制配方列表/新增/编辑/详情、对比与购物车、图表对比、导入合并。'
        '按部门+工作组分层隔离。'
    )
    module_notes = """
【视图】14 个（app_formula/views/）
  · 配方 列表/新增/编辑/详情（LabFormula.py）
  · 配方对比页 + 对比购物车（FormulaCompare.py）
  · 图表对比页 + 数据 API（FormulaChartCompare.py）
  · 配方搜索 API、实验单搜索 API（FormulaSearchAPI.py）
  · 从实验单导入预填 / 导入合并所有版本（LabFormula.py）
  · BOM 粘贴识别（BomPaste.py，只读）
  · 清理 session 后跳新增（FormulaStartFreshView）

【非视图消费点】
  · 🔴 全站顶部「配方对比购物车」入口（app_formula/context_processors.py:17
    → templates/includes/header.html:37 的 can_use_compare_cart）—— 不只配方页面
  · 附件：LabFormula（apps.py:15）、FormulaTestResult（apps.py:29，
    permission_parent_chain='formula'）
  · MCP 工具：search_formulas、get_formula_detail，
    以及 get_material_and_formulas 的第二道门（app_mcp_server/tools/materials.py:117）
  · 菜单：顶级「实验配方库」
  · 跨模块：新增页用 ProjectAccessMixin.check_object_permission 复核 session 里的项目，
    与 FormulaPrepareView 同一套可见性（同组/成员/组织负责人），不是工单的负责人校验

【覆写方法】Mixin 本身无覆写。
  子视图 BomPasteRecognizeView.has_permission（BomPaste.py:20-29）在父类之上
  追加「add_labformula 或 change_labformula」的 L3 检查（多权限码 OR）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=开  L5=开  所有者隔离=关  edit_mode=owner
  bypass_role_groups = 研发工程师组
  无 l4/l5_bypass_min_level

【注意】
  · 旧描述写「按创建人(creator)隔离」与实际不符：L4+L5 都开，实际是部门+工作组
    分层 + 研发工程师组 bypass 看全部；owner 语义只在编辑路径（edit_mode=owner）生效
  · 已有 4 处 check_edit_permission 调用（LabFormula.py:1166/1343/1425/1512），
    edit_mode=owner 保持现状
"""
    user_link_fields = ['creator']
