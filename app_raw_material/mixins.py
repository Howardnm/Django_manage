from app_user.mixins import UnifiedAccessMixin

class RawMaterialAccessMixin(UnifiedAccessMixin):
    """原材料模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。

    原材料/供应商/类型为 SAP 同步的共享参考数据，无创建人归属概念：
    把允许编辑的角色组配到 ModuleAccessConfig(raw_material).edit_role_groups，
    命中即豁免「仅所有者可编辑」校验（基类 check_edit_permission 优先判 edit_role_codes，
    因此无 owner 字段不会导致整模块不可编辑）。留空 = 仅所有者可编辑（fail-closed）。
    """

    module_code = 'raw_material'
    module_name = '原材料/供应商'
    module_description = (
        '原材料/供应商库（SAP 同步共享数据，无创建人归属）。'
        '编辑权限由 L1 角色组 + L3 change_* 权限码 + edit_role_groups 控制，无对象级所有者校验。'
    )


class RawMaterialPickerAccessMixin(UnifiedAccessMixin):
    """原材料搜索选择器权限管控。

    独立于 RawMaterialAccessMixin：允许在不授予「原材料」模块完整权限的情况下，
    单独授予搜索选择器的使用权限。L1 角色白名单从
    ModuleAccessConfig(module_code='raw_material_picker') 动态读取。
    """

    module_code = 'raw_material_picker'
    module_name = '原材料搜索选择器'
    module_description = '原材料搜索选择器。独立于原材料模块，可单独授权搜索能力。'
    user_link_fields = []  # RawMaterial 无所有者字段，避免 access_filter 回退默认 'manager' 触发 FieldError
