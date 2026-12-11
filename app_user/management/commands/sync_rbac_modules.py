"""
同步 RBAC 模块配置 — 扫描所有 app 的 mixin 中声明的 module_code，
自动在 ModuleAccessConfig 表中创建缺失的记录。

各字段的同步策略：
    module_code         代码发现（mixin 声明）→ DB 无则新建，DB 有但代码已无则报孤立
    module_name         只在 DB 仍为占位值（== module_code）时回填，不覆盖 Admin 改过的名字
    module_description  **代码覆盖**：mixin 声明的描述是唯一真相，不一致即更新。
                        一句话功能概括（列表页可读，建议 ≤120 字符）。
                        Admin 里改的说明会在下次 sync 时被覆盖 —— 要长期保留的
                        补充说明请写进 mixin 的 module_description。
    module_notes        **代码覆盖**（与 module_description 同机制）：完整技术说明
                        （视图清单 / 非视图消费点 / 覆写方法 / 当前配置快照 / 已知陷阱），
                        详情页展示。其中「当前配置」段是快照，以 Admin 实际值为准。
    min_level / enforce_* / l4|l5_bypass_min_level / edit_mode / is_active
                        **完全不碰**（仅新建时取模型默认值），由 Admin 维护
    role_groups / edit_role_groups / bypass_role_groups
                        **完全不碰**，由 Admin 或 apply_isolation_presets 维护

用法:
    python manage.py sync_rbac_modules          # 扫描并创建缺失的 ModuleAccessConfig
    python manage.py sync_rbac_modules --dry-run # 仅预览变更
"""

import inspect
from importlib import import_module

from django.apps import apps
from django.core.management.base import BaseCommand
from app_user.mixins import UnifiedAccessMixin


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='仅预览将要执行的操作，不写入数据库')

    def _discover_module_codes(self):
        """扫描所有已安装 app 的 mixins 模块，发现所有声明的 module_code。

        Returns: {module_code: {'app_label', 'class_name', 'module_name',
                               'module_description', 'module_notes'}} 字典。

        注意：同名 code 后扫描到的类覆盖先扫描的（inspect.getmembers 按类名字母序）。
        实测 panel 归到 WorkspaceWorkflowCardMixin、project 归到
        ProjectRepositoryFileAccessMixin —— 这两个子类不声明自己的描述属性，
        继承父类，所以改父类即可生效。
        """
        discovered = {}
        for app_config in apps.get_app_configs():
            try:
                mixins_module = import_module(f'{app_config.name}.mixins')
            except ModuleNotFoundError:
                continue

            for name, cls in inspect.getmembers(mixins_module, inspect.isclass):
                # 只收集直接或间接继承 UnifiedAccessMixin 且声明了 module_code 的类
                if not issubclass(cls, UnifiedAccessMixin) or cls is UnifiedAccessMixin:
                    continue
                code = getattr(cls, 'module_code', None)
                if not code:
                    continue
                module_name = getattr(cls, 'module_name', None) or code
                module_description = getattr(cls, 'module_description', None) or ''
                module_notes = getattr(cls, 'module_notes', None) or ''
                discovered[code] = {
                    'app_label': app_config.label,
                    'class_name': name,
                    'module_name': module_name,
                    'module_description': module_description,
                    'module_notes': module_notes,
                }
        return discovered

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        verbosity = options['verbosity']

        from app_user.models import ModuleAccessConfig
        from app_user.services.identity_service import IdentityService

        # 前置检查
        try:
            ModuleAccessConfig.objects.exists()
        except Exception:
            self.stdout.write(self.style.ERROR(
                'ModuleAccessConfig 表不存在。请先运行: python manage.py migrate'
            ))
            return

        discovered = self._discover_module_codes()
        existing_qs = ModuleAccessConfig.objects.all()
        existing_map = {mac.module_code: mac for mac in existing_qs}

        to_create = {k: v for k, v in discovered.items() if k not in existing_map}
        orphaned = set(existing_map) - set(discovered.keys())

        # 回填：已有记录且 module_name 仍为占位值（等于 module_code）时，更新为 mixin 声明的中文名
        to_backfill = {
            k: v for k, v in discovered.items()
            if k in existing_map and existing_map[k].module_name == k
        }
        # 缺失提示：声明了 module_code 但未声明 module_name 的 mixin
        missing_name = {k: v for k, v in discovered.items() if v['module_name'] == k}

        # 同步描述：mixin 声明的描述是唯一真相，不一致即更新（代码覆盖）。
        # 与 module_name 的「只补占位值」不同 —— 描述是纯文档性质的说明，
        # 留在旧版本会误导配置的人（例如 mixin 已改语义、DB 描述还在讲老逻辑）。
        # ⚠️ Admin 里改的说明会被下次 sync 覆盖，要长期保留请写进 mixin。
        to_backfill_desc = {
            k: v for k, v in discovered.items()
            if k in existing_map
            and v['module_description']
            and v['module_description'] != existing_map[k].module_description
        }

        # 同步详注：与 module_description 同机制（代码覆盖）。
        # 不加「非空才写」的条件 —— 允许用空字符串清空过期的详注。
        to_sync_notes = {
            k: v for k, v in discovered.items()
            if k in existing_map
            and v['module_notes'] != existing_map[k].module_notes
        }

        if dry_run:
            self.stdout.write(self.style.WARNING(
                '\n=== DRY RUN 模式 — 以下为预览，未实际写入 ===\n'))

        self.stdout.write(f'发现 {len(discovered)} 个 module_code，'
                          f'DB 已有 {len(existing_map)} 个记录')

        if not any((to_create, to_backfill, to_backfill_desc,
                    to_sync_notes, orphaned)):
            self.stdout.write(self.style.SUCCESS('全部同步，无需变更。'))
            return

        # ── 创建缺失的记录 ──
        if to_create:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n[新增] {len(to_create)} 个 ModuleAccessConfig:'))
            for code, info in sorted(to_create.items()):
                self.stdout.write(
                    f'  + {code} ({info["module_name"]}, '
                    f'app={info["app_label"]}, mixin={info["class_name"]})')
                if not dry_run:
                    ModuleAccessConfig.objects.create(
                        module_code=code,
                        module_name=info['module_name'],
                        module_description=info['module_description'],
                        module_notes=info['module_notes'],
                        min_level=1,
                        enforce_dept_isolation=True,
                        enforce_group_isolation=False,
                    )
            if not dry_run:
                self.stdout.write(self.style.WARNING(
                    f'\n  注意: 以上 {len(to_create)} 个新模块未分配任何角色组（role_groups 留空），'
                    f'当前为 fail-closed：仅超管可访问。'
                    f'请手动在 Admin 中为这些模块配置允许访问的角色组。'))

        # ── 回填已有记录的占位模块名 ──
        if to_backfill:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n[回填] {len(to_backfill)} 个已有记录模块名（原为占位值 module_code）:'))
            for code, info in sorted(to_backfill.items()):
                self.stdout.write(
                    f'  ~ {code} -> {info["module_name"]}')
                if not dry_run:
                    ModuleAccessConfig.objects.filter(module_code=code).update(
                        module_name=info['module_name'])

        # ── 同步描述（代码覆盖）──
        if to_backfill_desc:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n[同步描述] {len(to_backfill_desc)} 个已有记录的配置说明（代码覆盖）:'))
            for code, info in sorted(to_backfill_desc.items()):
                self.stdout.write(
                    f'  ~ {code} -> {info["module_description"]}')
                if not dry_run:
                    ModuleAccessConfig.objects.filter(module_code=code).update(
                        module_description=info['module_description'])

        # ── 同步详注（代码覆盖，与描述同机制）──
        if to_sync_notes:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n[同步详注] {len(to_sync_notes)} 个已有记录的技术详注（代码覆盖）:'))
            for code, info in sorted(to_sync_notes.items()):
                notes = info['module_notes']
                preview = notes.strip().splitlines()[0] if notes.strip() else '（清空）'
                self.stdout.write(f'  ~ {code} -> {preview}')
                if not dry_run:
                    ModuleAccessConfig.objects.filter(module_code=code).update(
                        module_notes=notes)

        # ── 删除代码里已经没有的模块配置 ──
        if orphaned:
            self.stdout.write(self.style.WARNING(
                f'\n[删除] {len(orphaned)} 个 DB 记录无对应 mixin:'))
            for code in sorted(orphaned):
                self.stdout.write(f'  - {code}')
                if not dry_run:
                    existing_map[code].delete()

        # ── 提示未声明中文名的 mixin ──
        if missing_name:
            self.stdout.write(self.style.WARNING(
                f'\n[提示] {len(missing_name)} 个 mixin 声明了 module_code 但未声明 '
                f'module_name（仍以 code 作为名称），建议补全:'))
            for code, info in sorted(missing_name.items()):
                self.stdout.write(
                    f'  ? {code} (app={info["app_label"]}, mixin={info["class_name"]})')

        if not dry_run and (to_create or to_backfill or to_backfill_desc
                            or to_sync_notes or orphaned):
            IdentityService.invalidate_cache()
            self.stdout.write(self.style.SUCCESS(
                f'\n完成: 新增 {len(to_create)} 个，回填名 {len(to_backfill)} 个，'
                f'同步描述 {len(to_backfill_desc)} 个，同步详注 {len(to_sync_notes)} 个，'
                f'删除 {len(orphaned)} 个，'
                f'跳过 {len(discovered) - len(to_create)} 个（已存在）。'
            ))
