"""权限配置的一致性检查 —— 在 `manage.py check` / 启动时暴露误配。

四类断言：
1. 应隔离但未隔离：门控全关会让 trial_production / TestingAccessMixin 的
   项目视野整体消失（详情与写操作失去隔离，非超管能改别人项目的数据）。
2. 应全放行但被误开：车间共享模块一旦开了隔离开关，排产工作台会被打断。
3. owner 隔离不适用：覆写了 get_queryset / check_object_permission 做并集穿透的模块
   开了 owner 隔离也只是「仅 owner + 穿透」，与「最严格」的承诺不符。
4. edit_mode 配了 owner/dept/group 但模型探测不到 owner 字段 → 整个模块不可编辑。

全部只发 Warning（不阻断启动），且必须吞掉 DB 不可用的情况 ——
makemigrations / migrate 阶段也会跑 checks，那时表可能还不存在。
"""

from django.core.checks import Warning, register

# 依赖项目视野的模块：三个开关全关 = 详情/写操作的隔离撤掉
# （material_testing.task 已合并进 material_testing）
#
# 注：trial_production 的 5 个 code 不在此列 —— 其中 4 个**有意全关**
#     （搜索/列表/详情只读/车间共享，见 MUST_STAY_OPEN），
#     只有 detail_write 要所有者隔离（由 apply_isolation_presets 的
#     OWNER_ISOLATION_PRESETS 保证，不是「门控回填」）。
REQUIRES_GATE = [
    'material_testing',
]

# 有意全放行的模块：任一开关被打开都会打断设计
# trial_production 的 4 个 code 都应保持全关（全量可见）
MUST_STAY_OPEN = [
    'trial_production',                  # 自动补全全量搜索
    'trial_production.list',             # 列表全量（研发看到全部工单）
    'trial_production.detail_view',      # 详情/打印全量（研发与挤出都能看）
    'trial_production.extrusion_task',   # 车间共享
    'mold_injection.task',
]

# owner 隔离不适用：并集穿透会绕过它，或模型探测不到 owner 字段
OWNER_ISOLATION_UNSAFE = {
    'project': 'ProjectAccessMixin.get_queryset 做并集穿透（协同/销售成员、组织负责人），'
               'owner 隔离会被绕过',
    'repository': 'RepositoryAccessMixin.check_object_permission 做备选穿透，'
                  '且 user_link_fields 含 project__manager（基类精确匹配探测不到）',
    'mold_injection.mold': 'MoldType 无任何 owner 字段，owner 隔离会 fail-closed 返回空',
    'raw_material_picker': 'user_link_fields 为空，owner 隔离会 fail-closed 返回空',
}

# edit_mode 不适用 owner：模型探测不到 owner 字段，owner/dept/group 一律 fail-closed
EDIT_MODE_NEEDS_OWNER = {
    'project.shared_config': 'BusinessSegment / FailureReason / FeedbackType 无任何关系字段',
    'project.performance_management': 'NodeScoreRule / GradeFactor 无任何关系字段',
    'project.performance_read': 'NodeScoreRule 无任何关系字段',
    'color_center': 'user_link_fields=["operator"] 对 Project 探测不到',
}

W001 = 'app_user.W001'
W002 = 'app_user.W002'
W003 = 'app_user.W003'
W004 = 'app_user.W004'


@register()
def check_isolation_config(app_configs, **kwargs):
    """校验 ModuleAccessConfig 的隔离开关是否符合模块的设计意图。"""
    from app_user.models import ModuleAccessConfig

    try:
        configs = {c.module_code: c for c in ModuleAccessConfig.objects.all()}
    except Exception:
        # 表不存在 / DB 不可用（makemigrations、migrate 早期阶段）：跳过
        return []

    warnings = []

    for code in REQUIRES_GATE:
        cfg = configs.get(code)
        if cfg is None or not cfg.is_active:
            continue
        if (not cfg.enforce_dept_isolation and not cfg.enforce_group_isolation
                and not cfg.enforce_owner_isolation):
            warnings.append(Warning(
                f'模块 {code} 的 L4/L5/所有者隔离三项开关全关，'
                f'项目视野不会生效 —— 详情与写操作将失去隔离，'
                f'通过 L1-L3 准入的成员能查看/修改别人项目的记录。',
                hint='运行 python manage.py apply_isolation_presets 回填，'
                     '或在 Admin 中开启 L4 部门隔离。'
                     '（注：trial_production 的列表口径本就全量，不受此影响）',
                id=W001,
            ))

    for code in MUST_STAY_OPEN:
        cfg = configs.get(code)
        if cfg is None or not cfg.is_active:
            continue
        if (cfg.enforce_dept_isolation or cfg.enforce_group_isolation
                or cfg.enforce_owner_isolation):
            warnings.append(Warning(
                f'车间共享模块 {code} 被开启了数据隔离开关，'
                f'本应全放行的车间共享视野会被收窄。',
                hint='若非有意收紧，请在 Admin 中关闭 L4/L5/所有者隔离。',
                id=W002,
            ))

    for code, reason in OWNER_ISOLATION_UNSAFE.items():
        cfg = configs.get(code)
        if cfg is None or not cfg.is_active or not cfg.enforce_owner_isolation:
            continue
        warnings.append(Warning(
            f'模块 {code} 开启了所有者隔离，但该模块不适用：{reason}。',
            hint='在 Admin 中关闭 enforce_owner_isolation。',
            id=W003,
        ))

    # edit_mode 配了 owner/dept/group 但模型探测不到 owner 字段 → 整个模块不可编辑
    for code, reason in EDIT_MODE_NEEDS_OWNER.items():
        cfg = configs.get(code)
        if cfg is None or not cfg.is_active:
            continue
        if cfg.edit_mode in ('owner', 'dept', 'group'):
            warnings.append(Warning(
                f'模块 {code} 的编辑隔离模式是「{cfg.edit_mode}」，'
                f'但该模块探测不到 owner 字段（{reason}）—— 整个模块将不可编辑。',
                hint='在 Admin 中把 edit_mode 改为「准入即可编辑」或「无所有者时放行」，'
                     '或运行 python manage.py apply_isolation_presets。',
                id=W004,
            ))

    return warnings
