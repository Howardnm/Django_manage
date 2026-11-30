"""
同步 Django 权限码。

补齐现有模型的默认权限和 Meta.permissions，删除已经失去作用的权限行：
内容类型对应的模型没了，或者 codename 不在该模型当前的权限集合里。
模型还在、只是没有视图引用的权限留下。

同时清掉菜单子项 permissions JSON 里不在有效集合中的字符串。

用法:
    python manage.py sync_permissions
    python manage.py sync_permissions --dry-run
"""

from django.apps import apps
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand

from app_user.models import SidebarSubItem


def iter_model_permissions():
    """与 Django create_permissions 同一范围：非 proxy、有 models 模块的 app。"""
    for app_config in apps.get_app_configs():
        if not app_config.models_module:
            continue
        for model in app_config.get_models():
            opts = model._meta
            if opts.proxy:
                continue
            for action in opts.default_permissions:
                yield opts.app_label, opts.model_name, f'{action}_{opts.model_name}'
            for codename, _name in opts.permissions:
                yield opts.app_label, opts.model_name, codename


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='仅预览，不写入数据库')

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        if dry_run:
            self.stdout.write(self.style.WARNING(
                '\n=== DRY RUN 模式 — 以下为预览，未实际写入 ===\n'))

        live = set(iter_model_permissions())
        live_strings = {f'{app_label}.{codename}' for app_label, _model, codename in live}

        existing = {
            (perm.content_type.app_label, perm.content_type.model, perm.codename): perm
            for perm in Permission.objects.select_related('content_type')
        }

        missing = sorted(live - set(existing))
        stale = []
        for key, perm in existing.items():
            if perm.content_type.model_class() is None or key not in live:
                stale.append(perm)

        if missing:
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'\n[新增] {len(missing)} 个权限码:'))
            for app_label, model_name, codename in missing:
                self.stdout.write(f'  + {app_label}.{codename} ({model_name})')
            if not dry_run:
                for app_config in apps.get_app_configs():
                    create_permissions(app_config, verbosity=0)

        if stale:
            self.stdout.write(self.style.WARNING(
                f'\n[删除] {len(stale)} 个失效权限码:'))
            for perm in sorted(stale, key=lambda p: (p.content_type.app_label, p.codename)):
                self.stdout.write(
                    f'  - {perm.content_type.app_label}.{perm.codename}')
            if not dry_run:
                Permission.objects.filter(pk__in=[p.pk for p in stale]).delete()

        stripped = 0
        for sub in SidebarSubItem.objects.all():
            perms = list(sub.permissions or [])
            cleaned = [code for code in perms if code in live_strings]
            if cleaned == perms:
                continue
            stripped += 1
            gone = [code for code in perms if code not in live_strings]
            self.stdout.write(self.style.WARNING(
                f'  - 菜单 "{sub.name}" 去掉失效权限码: {", ".join(gone)}'))
            if not dry_run:
                sub.permissions = cleaned
                sub.save(update_fields=['permissions'])

        if not missing and not stale and not stripped:
            self.stdout.write(self.style.SUCCESS('权限码已与模型一致，无需变更。'))
            return

        self.stdout.write(self.style.SUCCESS(
            f'\n完成: 新增 {len(missing)} 个，删除 {len(stale)} 个，'
            f'菜单清理 {stripped} 条。'
        ))
