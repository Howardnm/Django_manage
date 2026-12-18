"""套用「隔离预设」到 ModuleAccessConfig —— 行为保持类回填（不是 data migration）。

为什么不是 data migration：仓库不跟踪迁移文件，生产机启动时自己跑
`makemigrations --noinput` + `migrate`。手写 RunPython 迁移不会随代码到达生产机，
且会与自动生成的迁移撞名/撞 leaf 节点。

必须在**部署新代码之前**执行：项目视野现在受 L4/L5 门控，L4/L5 都关闭时
详情与写操作对准入成员完全开放；不回填就等于把项目隔离整体撤掉。

用法:
    python manage.py apply_isolation_presets --dry-run   # 只预览
    python manage.py apply_isolation_presets             # 执行（幂等，可重复跑）
    python manage.py apply_isolation_presets --only trial_production

幂等性：同一份预设重复执行结果一致；已处于目标值的字段计入「无需变更」。
不触碰 role_groups 的已有成员（只做并集追加）、不触碰 min_level / l4|l5_bypass_min_level。
"""

from django.core.management.base import BaseCommand
from django.db import transaction

# ── A. 门控回填：这三个开关全关时，项目视野会整体消失 ──
# 仅当 enforce_dept_isolation / enforce_group_isolation / enforce_owner_isolation
# 三者皆为 False 时才置 L4=True，避免覆盖超管刻意的「完全开放」配置。
#
# 注：trial_production 的 5 个 code 不在此列 —— 其中 4 个要保持全关
#     （见 FORCE_OPEN_PRESETS），只有 detail_write 要所有者隔离
#     （见 OWNER_ISOLATION_PRESETS），都不需要「置 L4=True」。
GATE_PRESETS = [
    'material_testing',          # material_testing.task 已合并进来
]

# ── A2. 显式关闭 L4/L5/所有者隔离（sync_rbac_modules 创建记录时写死
#        enforce_dept_isolation=True，必须纠正）──
# 与 GATE_PRESETS 方向相反：这三个开关必须全为 False。
FORCE_OPEN_PRESETS = [
    'trial_production',                  # 搜索全量
    'trial_production.list',             # 列表全量（研发看到全部工单）
    'trial_production.detail_view',      # 详情/打印全量（研发与挤出都能看）
    'trial_production.extrusion_task',   # 车间共享
]

# ── A3. 只关 L4/L5，保留所有者隔离开关 ──
# detail_write 需要 owner=True（仅创建人可改），但 L4/L5 必须是关的
# （sync_rbac_modules 创建时写死 L4=True）。不能放进 FORCE_OPEN_PRESETS
# —— 那会把 owner 也一起关掉。
FORCE_CLOSE_L4_L5_PRESETS = [
    'trial_production.detail_write',
]

# ── B. 身份标识 mixin 的角色组 → 父模块的 bypass_role_groups ──
# color_center.team / material_testing.team 两个纯身份 mixin 已删除，
# 「团队共享」改由 bypass_role_groups 表达。
#
# 源必须是 **.team** 的角色组，不是父模块自己的：
#   color_center.role_groups       = [配色组, 研发工程师组, 研发管理组]
#   color_center.team.role_groups  = [配色组]          ← 只有这个该被豁免
# 从父模块读会把研发组一起豁免掉，等于撤掉研发的项目视野。
#
# ⚠️ 这两条 .team 记录在 sync_rbac_modules 后会被当孤立记录删除。
#    本命令必须在 sync 之前跑（历史回填）；记录已删除时只报 missing、不报错。
BYPASS_FROM_IDENTITY = {
    'color_center.team': ['color_center'],
    'material_testing.team': ['material_testing'],
}

# ── C. edit_role_groups = role_groups（替代 check_edit_permission 全放行覆写）──
EDIT_ROLE_FROM_ROLE_GROUPS = ['raw_material']

# ── D. 跨模块角色组复制 ──
# trial_production.order_manage 已删除（详情/打印归入 detail_view，
# 其角色组需独立配置含挤出组，不能从 extrusion_task 复制），故无条目。
COPY_ROLE_GROUPS_FROM = {}

# ── E. 所有者隔离 ──
# trial_production.detail_write 是唯一需要 owner=True 的新 code：
# 写操作（创建/编辑/发起审批/删除）仅创建人可做。
OWNER_ISOLATION_PRESETS = [
    'notification',
    'trial_production.detail_write',
]

# ── F0. 协同成员共享开关 ──
# 新字段默认关。不回填的话，项目成员穿透、配色/测试的项目视野会消失。
# 每次运行都写成这个值：share_read 开、share_edit 关。
# 超管若在 Admin 改过这两项，再跑本命令会被覆盖。
SHARE_PRESETS = {
    'project': (True, False),
    'color_center': (True, False),
    'material_testing': (True, False),
}

# ── F. 编辑隔离模式回填（补 check_edit_permission 后保持行为不变）──
# 只在「当前值仍是默认 owner」时才写入，避免覆盖超管刻意的收紧配置。
#
# 为什么不回填 material / raw_material / project / formula / quality：
#   material     — 页面写路径已有 2 处 check_edit_permission 依赖 owner 语义
#   raw_material — edit_role_groups 已配（= role_groups），改成 open 会让它变成死配置
#   project      — test_edit_permissions.py / test_behaviors.py 断言 owner-only，
#                  且 l4_bypass_min_level=14（dept/group 会放宽到高职级用户）
#   formula / quality — 已有 check_edit_permission 调用，owner = 现状
EDIT_MODE_PRESETS = {
    # 唯一能用 dept 精确等价的模块：L4-only，基类 check_object_permission
    # 的放行集合 = {owner} ∪ {同部门}，dept 模式集合完全相同
    'basic_research': 'dept',
    # 以下全部回填 open：要么 owner 字段大面积为空，要么探测不到，要么是跨人操作
    'color_center': 'open',                      # user_link_fields=['operator'] 对 Project 探测不到
    'form_management': 'open',                   # 保守：owner 会收紧「审批人删他人草稿」
    'material_testing': 'open',                  # 92% assigned_to 为空
    'mold_injection.task': 'open',               # operator 完成前为 NULL
    'process': 'open',                           # ScrewCombination / MachineModel 无 owner
    'repository': 'open',                        # OEM 无 owner；project__manager 探测不到
    'project.shared_config': 'open',             # 4 个模型无任何关系字段
    'project.performance_management': 'open',    # NodeScoreRule / GradeFactor 无 owner
    'project.performance_read': 'open',          # 同上（只有 List 视图）
    'trial_production.extrusion_task': 'open',   # 排期/开始挤出/产量登记全是跨人操作
    'trial_production.detail_write': 'owner',    # owner 隔离下 clean() 强制 edit_mode=owner，显式写
}

# ── G. mixin 合并前的角色组并集（子 code → 父 code）──
# 必须在 sync_rbac_modules 删孤立记录之前跑。
# 两个子 code（ColorCenterWriteMixin / TestingTaskAccessMixin）已删除，
# 记录被 sync 清理后本步骤只报 missing、不报错 —— 合并已完成时重跑是安全的。
MERGE_ROLE_GROUPS_INTO = {
    'color_center.write': 'color_center',
    'material_testing.task': 'material_testing',
}

# ── H. 角色组回填（sync_rbac_modules 新建的记录 role_groups 为空 = fail-closed，
#        仅超管可访问，必须配）──
# 只做并集追加，不删已有成员（超管可能已手工配过）。
# 写 RoleGroup.code 而非 name —— code 是稳定标识符。
ROLE_GROUP_PRESETS = {
    # 搜索 / 列表：研发 + 管理层（挤出不能进 —— 分权靠 L1）
    'trial_production': ['RND_Center_Engineer_Team', 'RND_Center_management_team'],
    'trial_production.list': ['RND_Center_Engineer_Team', 'RND_Center_management_team'],
    # 详情只读：加挤出组（车间需要看工艺参数，挤出流程 5 处 redirect 到详情页）
    'trial_production.detail_view': ['RND_Center_Engineer_Team',
                                     'RND_Center_management_team',
                                     'Plastic_Extrusion_Engineer_Team'],
    # 写操作：🔴 绝不能含挤出组（挤出工程师的 L3 权限码含 productionorder 写权限）
    'trial_production.detail_write': ['RND_Center_Engineer_Team',
                                      'RND_Center_management_team'],
}


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='仅预览，不写入数据库')
        parser.add_argument('--only', action='append', default=None,
                            help='只处理指定 module_code（可重复传）')

    def handle(self, *args, **options):
        from app_user.models import EditMode, ModuleAccessConfig
        from app_user.services.identity_service import IdentityService

        dry_run = options['dry_run']
        only = set(options['only'] or [])

        try:
            ModuleAccessConfig.objects.exists()
        except Exception:
            self.stderr.write(self.style.ERROR(
                'ModuleAccessConfig 表不存在。请先运行: python manage.py migrate'))
            return

        if dry_run:
            self.stdout.write(self.style.WARNING(
                '\n=== DRY RUN 模式 — 以下为预览，未实际写入 ===\n'))

        changed = skipped = 0
        missing = []

        def want(code):
            return not only or code in only

        with transaction.atomic():
            # A. 门控回填
            for code in GATE_PRESETS:
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                if (cfg.enforce_dept_isolation or cfg.enforce_group_isolation
                        or cfg.enforce_owner_isolation):
                    skipped += 1
                    continue
                self.stdout.write(f'  ~ {code}.enforce_dept_isolation: False → True'
                                  f'（门控回填：三项开关全关会撤掉项目视野）')
                if not dry_run:
                    cfg.enforce_dept_isolation = True
                    cfg.save(update_fields=['enforce_dept_isolation', 'updated_at'])
                changed += 1

            # A2. 显式关闭三项开关（sync_rbac_modules 创建时写死 L4=True，必须纠正）
            for code in FORCE_OPEN_PRESETS:
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                dirty = []
                for name in ('enforce_dept_isolation', 'enforce_group_isolation',
                             'enforce_owner_isolation'):
                    if getattr(cfg, name):
                        dirty.append(name)
                if not dirty:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  ~ {code}.{"+".join(dirty)}: True → False'
                    f'（该 code 应保持全量可见：三项开关必须全关）')
                if not dry_run:
                    for name in dirty:
                        setattr(cfg, name, False)
                    cfg.save(update_fields=dirty + ['updated_at'])
                changed += 1

            # A3. 只关 L4/L5，保留所有者隔离开关（detail_write）
            for code in FORCE_CLOSE_L4_L5_PRESETS:
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                dirty = []
                for name in ('enforce_dept_isolation', 'enforce_group_isolation'):
                    if getattr(cfg, name):
                        dirty.append(name)
                if not dirty:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  ~ {code}.{"+".join(dirty)}: True → False'
                    f'（owner 隔离已由 OWNER_ISOLATION_PRESETS 保证，这里只关 L4/L5）')
                if not dry_run:
                    for name in dirty:
                        setattr(cfg, name, False)
                    cfg.save(update_fields=dirty + ['updated_at'])
                changed += 1

            # B. 身份标识 → bypass_role_groups
            for identity_code, targets in BYPASS_FROM_IDENTITY.items():
                src = ModuleAccessConfig.objects.filter(
                    module_code=identity_code).first()
                if src is None:
                    missing.append(identity_code)
                    continue
                groups = list(src.role_groups.all())
                if not groups:
                    self.stdout.write(self.style.WARNING(
                        f'  ! {identity_code} 无角色组，跳过 bypass 迁移'))
                    continue
                for target_code in targets:
                    if not want(target_code):
                        continue
                    cfg = ModuleAccessConfig.objects.filter(
                        module_code=target_code).first()
                    if cfg is None:
                        missing.append(target_code)
                        continue
                    current = set(cfg.bypass_role_groups.values_list('pk', flat=True))
                    add = [g for g in groups if g.pk not in current]
                    if not add:
                        skipped += 1
                        continue
                    self.stdout.write(
                        f'  + {target_code}.bypass_role_groups += '
                        f'{[g.code for g in add]}（来自 {identity_code}）')
                    if not dry_run:
                        cfg.bypass_role_groups.add(*add)
                    changed += 1

            # C. edit_role_groups = role_groups
            for code in EDIT_ROLE_FROM_ROLE_GROUPS:
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                groups = list(cfg.role_groups.all())
                current = set(cfg.edit_role_groups.values_list('pk', flat=True))
                add = [g for g in groups if g.pk not in current]
                if not add:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  + {code}.edit_role_groups += {[g.code for g in add]}'
                    f'（= role_groups，替代 check_edit_permission 全放行覆写）')
                if not dry_run:
                    cfg.edit_role_groups.add(*add)
                changed += 1

            # D. 跨模块角色组复制（准入 + 豁免）
            for target_code, source_code in COPY_ROLE_GROUPS_FROM.items():
                if not want(target_code):
                    continue
                src = ModuleAccessConfig.objects.filter(
                    module_code=source_code).first()
                cfg = ModuleAccessConfig.objects.filter(
                    module_code=target_code).first()
                if src is None or cfg is None:
                    missing.append(source_code if src is None else target_code)
                    continue
                groups = list(src.role_groups.all())
                for field in ('role_groups', 'bypass_role_groups'):
                    mgr = getattr(cfg, field)
                    current = set(mgr.values_list('pk', flat=True))
                    add = [g for g in groups if g.pk not in current]
                    if not add:
                        skipped += 1
                        continue
                    self.stdout.write(
                        f'  + {target_code}.{field} += {[g.code for g in add]}'
                        f'（复制自 {source_code}）')
                    if not dry_run:
                        mgr.add(*add)
                    changed += 1

            # E. 所有者隔离
            for code in OWNER_ISOLATION_PRESETS:
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                if cfg.enforce_owner_isolation:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  ~ {code}.enforce_owner_isolation: False → True'
                    f'（按 recipient 隔离，替代 get_queryset 覆写）')
                if not dry_run:
                    cfg.enforce_owner_isolation = True
                    cfg.save(update_fields=['enforce_owner_isolation', 'updated_at'])
                changed += 1

            # F0. 协同成员：共享只读开、共享编辑关
            for code, (read_on, edit_on) in SHARE_PRESETS.items():
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                dirty = []
                if cfg.share_read != read_on:
                    dirty.append('share_read')
                if cfg.share_edit != edit_on:
                    dirty.append('share_edit')
                if not dirty:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  ~ {code}.{"+".join(dirty)} → '
                    f'share_read={read_on} share_edit={edit_on}'
                    f'（协同成员预设；再跑会覆盖 Admin 里的改动）')
                if not dry_run:
                    cfg.share_read = read_on
                    cfg.share_edit = edit_on
                    cfg.save(update_fields=dirty + ['updated_at'])
                changed += 1

            # F. 编辑隔离模式
            for code, target_mode in EDIT_MODE_PRESETS.items():
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                # 只在仍是默认 owner 时写入，不覆盖超管刻意的收紧配置
                if cfg.edit_mode != EditMode.OWNER:
                    skipped += 1
                    continue
                # 目标值就是当前值（如 owner → owner）→ 无需变更，不计入 changed
                if cfg.edit_mode == target_mode:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  ~ {code}.edit_mode: {cfg.edit_mode} → {target_mode}'
                    f'（补 check_edit_permission 后保持行为不变）')
                if not dry_run:
                    cfg.edit_mode = target_mode
                    cfg.save(update_fields=['edit_mode', 'updated_at'])
                changed += 1

            # G. mixin 合并前的角色组并集（子 code → 父 code）
            for child_code, parent_code in MERGE_ROLE_GROUPS_INTO.items():
                if not want(parent_code):
                    continue
                child = ModuleAccessConfig.objects.filter(
                    module_code=child_code).first()
                parent = ModuleAccessConfig.objects.filter(
                    module_code=parent_code).first()
                if child is None or parent is None:
                    missing.append(child_code if child is None else parent_code)
                    continue
                for field in ('role_groups', 'bypass_role_groups', 'edit_role_groups'):
                    src_mgr = getattr(child, field)
                    dst_mgr = getattr(parent, field)
                    groups = list(src_mgr.all())
                    current = set(dst_mgr.values_list('pk', flat=True))
                    add = [g for g in groups if g.pk not in current]
                    if not add:
                        skipped += 1
                        continue
                    self.stdout.write(
                        f'  + {parent_code}.{field} += {[g.code for g in add]}'
                        f'（合并自 {child_code}）')
                    if not dry_run:
                        dst_mgr.add(*add)
                    changed += 1

            # H. 角色组回填（新建记录 role_groups 为空 = fail-closed，必须配）
            from app_user.models import RoleGroup
            for code, group_codes in ROLE_GROUP_PRESETS.items():
                if not want(code):
                    continue
                cfg = ModuleAccessConfig.objects.filter(module_code=code).first()
                if cfg is None:
                    missing.append(code)
                    continue
                groups = list(RoleGroup.objects.filter(code__in=group_codes))
                found = {g.code for g in groups}
                for gc in group_codes:
                    if gc not in found:
                        self.stderr.write(self.style.WARNING(
                            f'  ! {code}.role_groups: RoleGroup "{gc}" 不存在，已跳过'))
                current = set(cfg.role_groups.values_list('pk', flat=True))
                add = [g for g in groups if g.pk not in current]
                if not add:
                    skipped += 1
                    continue
                self.stdout.write(
                    f'  + {code}.role_groups += {[g.code for g in add]}'
                    f'（新建记录 role_groups 为空 = fail-closed，必须配）')
                if not dry_run:
                    cfg.role_groups.add(*add)
                changed += 1

            if dry_run:
                transaction.set_rollback(True)

        if not dry_run and changed:
            # save() 走 post_save、M2M add() 走 m2m_changed，缓存已失效；
            # 这里再兜一次，保证跨 worker 5 秒内收敛。
            IdentityService.invalidate_cache(trigger='apply_isolation_presets')

        if missing:
            self.stderr.write(self.style.WARNING(
                f'\n以下 module_code 在 DB 中不存在（可能是已被 sync_rbac_modules 清理的孤儿记录，'
                f'合并/回填已完成时重跑是安全的）：'
                f'{", ".join(sorted(set(missing)))}'))

        self.stdout.write(self.style.SUCCESS(
            f'\n完成：变更 {changed} 项，无需变更 {skipped} 项'
            f'{"（DRY RUN，未写入）" if dry_run else ""}'))
