from app_user.mixins import UnifiedAccessMixin


class QualityAccessMixin(UnifiedAccessMixin):
    """成品质量标准模块权限。与材料库的 material 权限互不代替。"""

    module_code = 'quality'
    module_name = '成品质量标准'
    module_description = (
        '成品质量标准。控制质量标准增删改查与版本对比、标准补充字段目录。'
        '按创建人做部门隔离。'
    )
    module_notes = """
【视图】9 个（app_quality/views.py）
  · 质量标准 列表/新建/详情/编辑/删除草稿/版本对比
  · 标准补充字段目录 列表/新增/编辑（QualityFieldDefinition）
  · ⚠️ QualityFieldListView / QualityFieldUpdateView 的 get_queryset 不调 super()，
    直接 QualityFieldDefinition.objects.all()，绕过 mixin 隔离

【非视图消费点】
  · 自动补全 2 个 key（apps.py:24/36）：quality_material、quality_customer
    —— 用自定义 _quality_reader（apps.py:18-22），只校验 user_has_access，
    不做 L4/L5 归属过滤
  · 菜单：顶级「成品质量标准」+ 2 个子项

【覆写方法】Mixin 无覆写。

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 空 → fail-closed，仅超管可访问
  L4=开  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 role_groups 为空 → 非超管一律被拒（含 2 个自动补全）。
    实测 RD_MANAGER 用户 user_has_access 返回 False
  · 🔴 菜单存在且 is_active=True，但因为菜单 L1 过滤复用同一份 role_groups，
    非超管看不到「成品质量标准」入口 —— 配置的人容易困惑
  · QualityStandard.created_by 存在（100% 有值），edit_mode=owner 可用
  · 编辑/删除走 check_edit_permission（views.py:156/176），无可见性前置
    —— 但 check_edit_permission 内部已强制先调 check_object_permission
"""
    user_link_fields = ['created_by']
