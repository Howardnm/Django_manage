from app_user.mixins import UnifiedAccessMixin

class ProcessAccessMixin(UnifiedAccessMixin):
    """工艺模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'process'
    module_name = '生产工艺库'
    module_description = (
        '生产工艺库。控制工艺方案、机台型号、螺杆组合三类对象的增删改查与导入。'
        '当前不做数据隔离。'
    )
    module_notes = """
【视图】13 个（app_process/views/）
  · 工艺方案 列表/详情/新增/编辑/导入预填（ProcessProfile.py）
  · 机台型号 列表/新增/编辑 + TomSelect 远程搜索（MachineModel.py）
  · 螺杆组合 列表/新增/编辑/详情（ScrewCombination.py）

【非视图消费点】
  · 自动补全：process（apps.py:56）
  · 附件：ScrewCombination（apps.py:66）、ProcessProfile（apps.py:79）
  · 菜单：顶级「生产工艺库」+ 3 个子菜单
  · ⚠️ app_trial_production/views/Autocomplete.py:9-21 的 visible_process_profiles()
    与 process_profile_params.py:31 不走本 mixin，自行按 creator__department 过滤
    （且保留「creator 为 NULL 也可见」，与 L4 语义不同）

【覆写方法】Mixin 无覆写。
  子视图 ScrewCombinationDetailView.check_object_permission（ScrewCombination.py:91-93）
  覆写为恒 True —— 共享配置对象无 owner 字段

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 旧描述写「按创建人(creator)隔离」与实际不符：L4/L5 全关 → 无任何隔离，
    准入成员可见全部工艺方案/机台/螺杆组合
  · 螺杆组合详情不做对象级校验（恒 True），即使开启 L4/L5 也无效
  · ScrewCombination / MachineModel 无 owner 字段 → edit_mode 必须 open
"""
    user_link_fields = ['creator']
