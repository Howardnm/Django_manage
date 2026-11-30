"""sync_permissions / sync_rbac_modules 对失效配置的清理。"""

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.test import TestCase

from app_trial_production.models import ProductionOrder
from app_user.models import ModuleAccessConfig, SidebarModule, SidebarSubItem


class SyncPermissionsTests(TestCase):

    def _order_ct(self):
        return ContentType.objects.get_for_model(ProductionOrder)

    def test_recreates_missing_and_deletes_stale_codename(self):
        ct = self._order_ct()
        Permission.objects.filter(content_type=ct, codename='view_productionorder').delete()
        stale = Permission.objects.create(
            content_type=ct, codename='obsolete_perm', name='obsolete')

        call_command('sync_permissions', verbosity=0)

        self.assertTrue(Permission.objects.filter(
            content_type=ct, codename='view_productionorder').exists())
        self.assertFalse(Permission.objects.filter(pk=stale.pk).exists())

    def test_keeps_model_permission_even_if_no_view_uses_it(self):
        ct = self._order_ct()
        call_command('sync_permissions', verbosity=0)
        self.assertTrue(Permission.objects.filter(
            content_type=ct, codename='delete_productionorder').exists())

    def test_dry_run_does_not_delete(self):
        stale = Permission.objects.create(
            content_type=self._order_ct(), codename='obsolete_perm', name='obsolete')
        call_command('sync_permissions', dry_run=True, verbosity=0)
        self.assertTrue(Permission.objects.filter(pk=stale.pk).exists())

    def test_deletes_permission_for_removed_model(self):
        ct = ContentType.objects.create(
            app_label='app_trial_production', model='goneorder')
        stale = Permission.objects.create(
            content_type=ct, codename='view_goneorder', name='gone')
        call_command('sync_permissions', verbosity=0)
        self.assertFalse(Permission.objects.filter(pk=stale.pk).exists())

    def test_strips_stale_menu_permission(self):
        module = SidebarModule.objects.create(
            code='sync_perm_menu', name='菜单', icon='x', url_name='trial_dashboard')
        sub = SidebarSubItem.objects.create(
            module=module, name='子项', url_name='trial_dashboard',
            permissions=[
                'app_trial_production.view_productionorder',
                'app_trial_production.not_a_perm',
            ],
        )
        call_command('sync_permissions', verbosity=0)
        sub.refresh_from_db()
        self.assertEqual(
            sub.permissions, ['app_trial_production.view_productionorder'])


class SyncRbacOrphanTests(TestCase):

    def test_deletes_orphan_module(self):
        ModuleAccessConfig.objects.create(module_code='gone.module', module_name='失效')
        call_command('sync_rbac_modules', verbosity=0)
        self.assertFalse(
            ModuleAccessConfig.objects.filter(module_code='gone.module').exists())

    def test_dry_run_keeps_orphan(self):
        ModuleAccessConfig.objects.create(module_code='gone.module', module_name='失效')
        call_command('sync_rbac_modules', dry_run=True, verbosity=0)
        self.assertTrue(
            ModuleAccessConfig.objects.filter(module_code='gone.module').exists())
