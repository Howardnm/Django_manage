from app_user.mixins import UnifiedAccessMixin

class RawMaterialAccessMixin(UnifiedAccessMixin):
    """原材料模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。

    原材料/供应商/类型为 SAP 同步的共享参考数据。RawMaterial.created_by 只记录
    手工录入人，不是所有者：不要把它加进 user_link_fields，也不要改名为 creator
    （基类名单里有 creator，改名后会被当成 owner）。
    编辑权只走 ModuleAccessConfig(raw_material).edit_role_groups，
    命中即豁免「仅所有者可编辑」。留空 = 仅所有者可编辑（fail-closed）。
    """

    module_code = 'raw_material'
    module_name = '原材料/供应商'
    module_description = (
        '原材料/供应商库（SAP 同步共享数据）。控制原材料、供应商、原材料类型三类对象的增删改查。'
        'created_by 仅审计，不是 owner。'
    )
    module_notes = """
【视图】13 个（app_raw_material/views/）
  · 原材料 列表/详情/创建/复制/编辑（RawMaterial.py）
  · 供应商名称 TomSelect 远程搜索（RawMaterial.py:365 RawMaterialAutocompleteView）
  · 原材料类型 列表/新增/编辑（RawMaterialType.py）
  · 供应商 列表/详情/新增/编辑（Supplier.py）
  · 三处 check_edit_permission（RawMaterial.py:347、RawMaterialType.py:69、Supplier.py:103）

【非视图消费点】
  · 附件：RawMaterial（apps.py:123，分类 TDS/MSDS/RoHS/OTHER）
  · 菜单：顶级「原材料/供应商」+ 3 个子项
  · ⚠️ 自动补全的「原材料」搜索项走的是 raw_material_picker 这个独立 code，
    不是本 code

【覆写方法】无。

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  edit_role_groups = 研发工程师组 + 研发管理层组（= role_groups，由
    apply_isolation_presets 的 C 步回填）
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 RawMaterial.created_by 是可空审计字段，不是 owner。
    user_link_fields 保持基类默认（不含 created_by）。禁止改名为 creator，
    否则 edit_mode=owner 会把创建人当成所有者。
    Supplier / RawMaterialType 仍无 owner 字段。edit_mode=owner 靠
    edit_role_groups 豁免（基类 check_edit_permission 优先判 edit_role_codes）
  · 改成 edit_mode=open 会让 edit_role_groups 变成死配置
  · RawMaterialAutocompleteView 用本 mixin，而 registry 里的 'raw_material'
    补全用 RawMaterialPickerAccessMixin —— 是两套独立门控
"""


class RawMaterialPickerAccessMixin(UnifiedAccessMixin):
    """原材料搜索选择器权限管控。

    独立于 RawMaterialAccessMixin：允许在不授予「原材料」模块完整权限的情况下，
    单独授予搜索选择器的使用权限。L1 角色白名单从
    ModuleAccessConfig(module_code='raw_material_picker') 动态读取。
    """

    module_code = 'raw_material_picker'
    module_name = '原材料搜索选择器'
    module_description = (
        '原材料搜索选择器身份标识（不被视图继承）。'
        '仅门控通用自动补全里的「原材料」搜索项。'
    )
    module_notes = """
【视图】无（0 个视图继承）—— 纯身份标识 mixin

【非视图消费点】
  · 唯一消费点：app_raw_material/apps.py:113
    register_autocomplete('raw_material', ..., access_filter=
    make_autocomplete_access_filter(RawMaterialPickerAccessMixin))
  · 入口视图是 common_utils/views.py:25 MaterialAutocompleteView（仅 LoginRequiredMixin）
    + common_utils/urls.py:13 的 common_autocomplete
  · 本 code 是该共享选择器的唯一 L1 闸门

【覆写方法】无（仅 user_link_fields=[]）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 配色工程师组 + 研发工程师组 + 研发管理层组
    （比 raw_material 多配色组 —— 是「读能力」门控，宽于父模块）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 user_link_fields=[] 是刻意的：RawMaterial.created_by 只是审计字段，
    不是 owner。列入名单或改名为 creator 会让补全按创建人过滤；
    空列表也避免回退默认 'manager' 触发 FieldError。
    本 code 绝不能配 enforce_owner_isolation（会 fail-closed 返回空）
  · 与 raw_material 的区别：本 code 只管「搜索选择器」的准入，
    权限范围比原材料模块更宽（多配色组），用于在不给完整原材料模块权限时
    单独授予搜索能力
"""
    user_link_fields = []  # created_by 是审计字段，不是所有者；保持空列表，避免回退默认 'manager'
