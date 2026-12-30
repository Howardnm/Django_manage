"""app_project 通知接线测试：ProjectNode 更新 → 项目负责人与成员收到通知。"""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from app_notification.models import Notification
from app_project.forms import ProjectNodeUpdateForm
from app_project.models import Project, ProjectNode, ProjectStage

# 确保类型已注册 + post_save 已绑定（ready() 已导入，此处显式作保障）
import app_project.notifications  # noqa: F401

User = get_user_model()


def _make_user(username):
    return User.objects.create_user(username=username, email=f'{username}@test.local', password='x')


def _complete_progress_nodes(project):
    for node in project.nodes.exclude(stage__in=ProjectStage.non_progress_codes()):
        node.status = 'DONE'
        node.save()
    return Project.objects.get(pk=project.pk)


class ProjectNodeNotificationsTests(TestCase):
    def test_node_update_notifies_manager_and_members(self):
        manager = _make_user('manager')
        member = _make_user('member')
        outsider = _make_user('outsider')
        project = Project.objects.create(name='项目A', manager=manager)
        project.members.create(user=member)
        node = ProjectNode.objects.create(project=project, stage='INIT')

        # 首次创建不通知
        self.assertEqual(Notification.objects.filter(type='project.node_updated').count(), 0)

        # 更新节点触发通知（manager + member，排除 outsider）
        node.remark = '更新备注'
        node.save()
        recipients = set(Notification.objects.filter(
            type='project.node_updated').values_list('recipient_id', flat=True))
        self.assertEqual(recipients, {manager.pk, member.pk})
        self.assertNotIn(outsider.pk, recipients)


class ProjectStagePipelineTests(TestCase):
    def test_new_project_creates_pipeline_nodes(self):
        manager = _make_user('stage_mgr')
        project = Project.objects.create(name='阶段项目', manager=manager)
        stages = list(project.nodes.order_by('order').values_list('stage', flat=True))
        self.assertEqual(stages, [
            ProjectStage.INIT, ProjectStage.RND, ProjectStage.PILOT,
            ProjectStage.MID_TEST, ProjectStage.MASS_PROD, ProjectStage.ORDER,
            ProjectStage.MASS_TRACK,
        ])
        self.assertNotIn(ProjectStage.FEEDBACK, stages)
        self.assertNotIn('COLLECT', stages)
        self.assertNotIn('FEASIBILITY', stages)
        self.assertNotIn('PRICING', stages)
        self.assertEqual(project.current_stage, ProjectStage.INIT)
        self.assertEqual(project.progress_percent, 0)

    def test_progress_nodes_done_reaches_100_with_track_active(self):
        manager = _make_user('done_mgr')
        project = Project.objects.create(name='完成项目', manager=manager)
        project = _complete_progress_nodes(project)

        self.assertEqual(project.progress_percent, 100)
        self.assertTrue(project.is_completed)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)
        self.assertEqual(track.status, 'DOING')
        self.assertEqual(project.current_active_node.pk, track.pk)
        self.assertEqual(project.current_stage, ProjectStage.MASS_TRACK)

        self.assertTrue(track.can_update_status)
        self.assertTrue(track.can_report_failure)
        self.assertTrue(track.can_add_feedback)
        self.assertTrue(track.can_add_formula)
        self.assertTrue(track.can_manage_content)
        self.assertTrue(track.can_be_mature)
        self.assertEqual(ProjectNode.MATURE_FORMULA_STAGES, [
            ProjectStage.MID_TEST, ProjectStage.MASS_PROD,
            ProjectStage.ORDER, ProjectStage.MASS_TRACK,
        ])
        self.assertFalse(project.nodes.get(stage=ProjectStage.PILOT).can_be_mature)
        self.assertTrue(project.nodes.get(stage=ProjectStage.MID_TEST).can_be_mature)
        self.assertTrue(project.nodes.get(stage=ProjectStage.ORDER).can_be_mature)

    def test_init_node_cannot_add_formula_even_when_awaiting_approval(self):
        manager = _make_user('init_mgr')
        project = Project.objects.create(name='立项项目', manager=manager)
        init = project.nodes.get(stage=ProjectStage.INIT)
        self.assertEqual(project.current_active_node.pk, init.pk)
        self.assertFalse(init.can_add_formula)

        init.status = 'AWAITING_APPROVAL'
        init.save()
        project = Project.objects.get(pk=project.pk)
        init = project.nodes.get(stage=ProjectStage.INIT)
        self.assertEqual(project.current_active_node.pk, init.pk)
        self.assertFalse(init.can_add_formula)

    def test_current_node_can_add_formula_while_awaiting_approval(self):
        manager = _make_user('appr_mgr')
        project = Project.objects.create(name='审批项目', manager=manager)
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.save()
        rnd = project.nodes.get(stage=ProjectStage.RND)
        rnd.status = 'AWAITING_APPROVAL'
        rnd.save()

        project = Project.objects.get(pk=project.pk)
        rnd = project.nodes.get(stage=ProjectStage.RND)
        self.assertEqual(project.current_active_node.pk, rnd.pk)
        self.assertTrue(rnd.can_add_formula)
        self.assertFalse(rnd.can_update_status)

    def test_order_stage_can_add_formula_when_current(self):
        manager = _make_user('order_mgr')
        project = Project.objects.create(name='周期完成项目', manager=manager)
        for node in project.nodes.filter(stage__in=[
            ProjectStage.INIT, ProjectStage.RND, ProjectStage.PILOT,
            ProjectStage.MID_TEST, ProjectStage.MASS_PROD,
        ]):
            node.status = 'DONE'
            node.save()

        project = Project.objects.get(pk=project.pk)
        order = project.nodes.get(stage=ProjectStage.ORDER)
        self.assertEqual(project.current_active_node.pk, order.pk)
        self.assertTrue(order.can_add_formula)

    def test_mass_track_rejects_done_status(self):
        manager = _make_user('form_mgr')
        project = Project.objects.create(name='表单项目', manager=manager)
        project = _complete_progress_nodes(project)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)

        form = ProjectNodeUpdateForm({'status': 'DONE', 'remark': '完成'}, instance=track)
        self.assertFalse(form.is_valid())
        self.assertIn('status', form.errors)

        form = ProjectNodeUpdateForm({'status': 'PAUSED', 'remark': '暂停跟进'}, instance=track)
        self.assertTrue(form.is_valid())

    def test_mass_track_failure_starts_next_round(self):
        manager = _make_user('fail_mgr')
        project = Project.objects.create(name='异常项目', manager=manager)
        project = _complete_progress_nodes(project)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)

        track.perform_failure_logic('量产过程异常')
        project = Project.objects.get(pk=project.pk)

        failed = project.nodes.filter(stage=ProjectStage.MASS_TRACK, status='FAILED')
        active = project.nodes.filter(stage=ProjectStage.MASS_TRACK).exclude(status='FAILED')
        self.assertEqual(failed.count(), 1)
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.get().round, 2)
        self.assertEqual(project.progress_percent, 100)
        self.assertEqual(project.current_active_node.pk, active.get().pk)

    def test_mass_track_feedback_inserts_after_current(self):
        manager = _make_user('fb_mgr')
        project = Project.objects.create(name='意见项目', manager=manager)
        project = _complete_progress_nodes(project)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)

        project.handle_customer_feedback(track, 'CHANGE', '客户要求调整')
        project = Project.objects.get(pk=project.pk)
        track.refresh_from_db()

        feedback = project.nodes.filter(stage=ProjectStage.FEEDBACK).first()
        self.assertIsNotNone(feedback)
        self.assertGreater(feedback.order, track.order)
        self.assertEqual(project.current_active_node.pk, track.pk)
        self.assertEqual(project.progress_percent, 100)

    def test_terminate_from_current_node_drops_later_pending(self):
        manager = _make_user('term_mgr')
        project = Project.objects.create(name='终止项目', manager=manager)
        for stage in (ProjectStage.INIT, ProjectStage.RND):
            node = project.nodes.get(stage=stage)
            node.status = 'DONE'
            node.save()
        pilot = project.nodes.get(stage=ProjectStage.PILOT)

        project.terminate_from(pilot, '客户取消')
        project.refresh_from_db()
        pilot.refresh_from_db()

        self.assertEqual(pilot.status, 'TERMINATED')
        self.assertEqual(pilot.remark, '客户取消')
        self.assertTrue(project.nodes.filter(stage=ProjectStage.INIT, status='DONE').exists())
        self.assertFalse(project.nodes.filter(order__gt=pilot.order, status='PENDING').exists())
        self.assertFalse(project.nodes.filter(stage=ProjectStage.MASS_TRACK).exists())
        self.assertFalse(project.nodes.filter(stage=ProjectStage.FEEDBACK).exists())
        self.assertTrue(project.is_terminated)
        self.assertEqual(project.current_stage, ProjectStage.PILOT)

    def test_mass_track_cannot_terminate(self):
        manager = _make_user('track_term_mgr')
        project = Project.objects.create(name='跟踪终止', manager=manager)
        project = _complete_progress_nodes(project)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)
        before = project.nodes.count()

        with self.assertRaises(ValidationError):
            project.terminate_from(track, '不想跟踪了')
        track.refresh_from_db()
        project.refresh_from_db()
        self.assertEqual(track.status, 'DOING')
        self.assertEqual(project.nodes.count(), before)
        self.assertFalse(project.is_terminated)

    def test_customer_feedback_stop_does_not_terminate(self):
        manager = _make_user('stop_mgr')
        project = Project.objects.create(name='意见不终止', manager=manager)
        pilot = project.nodes.get(stage=ProjectStage.PILOT)
        before = list(project.nodes.order_by('order').values_list('pk', 'status'))

        with self.assertRaises(ValueError):
            project.handle_customer_feedback(pilot, 'STOP', '不想做了')

        pilot.refresh_from_db()
        self.assertNotEqual(pilot.status, 'TERMINATED')
        after = list(project.nodes.order_by('order').values_list('pk', 'status'))
        self.assertEqual(before, after)

    def test_update_form_terminated_requires_remark_and_blocks_mass_track(self):
        manager = _make_user('form_term_mgr')
        project = Project.objects.create(name='表单终止', manager=manager)
        rnd = project.nodes.get(stage=ProjectStage.RND)

        form = ProjectNodeUpdateForm({'status': 'TERMINATED', 'remark': '客户取消'}, instance=rnd)
        self.assertTrue(form.is_valid())

        form = ProjectNodeUpdateForm({'status': 'TERMINATED', 'remark': '   '}, instance=rnd)
        self.assertFalse(form.is_valid())
        self.assertIn('remark', form.errors)

        for status in ('DONE', 'PAUSED'):
            form = ProjectNodeUpdateForm({'status': status, 'remark': '  '}, instance=rnd)
            self.assertFalse(form.is_valid(), status)
            self.assertIn('remark', form.errors)

        project = _complete_progress_nodes(project)
        track = project.nodes.get(stage=ProjectStage.MASS_TRACK)
        form = ProjectNodeUpdateForm({'status': 'TERMINATED', 'remark': '停'}, instance=track)
        self.assertFalse(form.is_valid())
        self.assertIn('status', form.errors)

        form = ProjectNodeUpdateForm({'status': 'PAUSED', 'remark': '暂停跟进'}, instance=track)
        self.assertTrue(form.is_valid())


class LatestRemarkFallbackTests(TestCase):
    def _project(self, username, name):
        manager = _make_user(username)
        return Project.objects.create(name=name, manager=manager)

    def test_done_with_remark_keeps_previous_node_text(self):
        project = self._project('remark_done', '完成带回备注')
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.remark = '立项说明'
        init.save()

        project.refresh_from_db()
        rnd = project.nodes.get(stage=ProjectStage.RND)
        self.assertFalse((rnd.remark or '').strip())
        self.assertEqual(project.current_stage, ProjectStage.RND)
        self.assertEqual(project.latest_remark, '立项说明')

    def test_current_remark_wins_over_previous(self):
        project = self._project('remark_current', '当前备注优先')
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.remark = '立项说明'
        init.save()
        rnd = project.nodes.get(stage=ProjectStage.RND)
        rnd.remark = '研发进展'
        rnd.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '研发进展')

    def test_blank_current_remark_uses_previous(self):
        project = self._project('remark_blank', '空白回退')
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.remark = '立项说明'
        init.save()
        rnd = project.nodes.get(stage=ProjectStage.RND)
        rnd.remark = '   '
        rnd.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '立项说明')

    def test_both_empty_keeps_existing_latest_remark(self):
        project = self._project('remark_keep', '空则保留')
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.remark = ''
        init.save()
        Project.objects.filter(pk=project.pk).update(latest_remark='旧进展')
        rnd = project.nodes.get(stage=ProjectStage.RND)
        rnd.save()

        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '旧进展')

    def test_backfill_command_writes_previous_and_dry_run_does_not(self):
        project = self._project('remark_cmd', '命令回填')
        init = project.nodes.get(stage=ProjectStage.INIT)
        init.status = 'DONE'
        init.remark = '立项说明'
        init.save()
        Project.objects.filter(pk=project.pk).update(latest_remark='')

        call_command('backfill_latest_remark', '--dry-run')
        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '')

        call_command('backfill_latest_remark')
        project.refresh_from_db()
        self.assertEqual(project.latest_remark, '立项说明')


# ── 测试数据回写页（FormulaMeanWritebackView）──
from datetime import date
from decimal import Decimal

from django.urls import reverse

from app_formula.models import FormulaTestResult, LabFormula
from app_material.models import MaterialType, MetricCategory, TestConfig
from app_material_testing.models import TestingTask
from app_trial_production.models import (
    ProductionOrder, ProductionOrderFormulaDetail)

class MeanWritebackTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(
            username='wb_user', email='wb@test.local', password='x')
        self.project = Project.objects.create(name='项目W', manager=self.user)
        self.mt = MaterialType.objects.create(name='PA66')
        self.formula = LabFormula.objects.create(
            code='T-6000', name='配方', material_type=self.mt,
            project=self.project, creator=self.user, version=1)

        category = MetricCategory.objects.create(name='力学', order=1)
        self.tc_order = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        self.tc_manual = TestConfig.objects.create(
            category=category, name='人工评定', standard='内部',
            data_type='TEXT', unit='', order=2)
        self.tc_new = TestConfig.objects.create(
            category=category, name='冲击强度', standard='ISO 179',
            data_type='NUMBER', unit='kJ/m²', order=3)

        # 工单回写值（拉伸）
        order = ProductionOrder.objects.create(
            code='TP-6000', trial_code=self.formula.code, creator=self.user)
        ProductionOrderFormulaDetail.objects.create(
            production_order=order, formula=self.formula, planned_quantity=10)
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc_order,
            production_order=order, value=Decimal('50.000'))
        # 纯手动录入值（人工评定），没有工单对应值
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc_manual,
            production_order=None, value_text='合格')

        self.client.force_login(self.user)

    def _url(self):
        return reverse('project_formula_mean_writeback',
                       kwargs={'pk': self.project.pk, 'formula_code': self.formula.code})

    def _post(self, data):
        """带上表单标记字段 —— 视图靠它区分"用户删光了行"与"请求被裁剪"。"""
        payload = dict(data)
        payload['writeback_form'] = '1'
        return self.client.post(self._url(), payload)

    def _manual_value(self, test_config):
        obj = FormulaTestResult.objects.filter(
            formula=self.formula, test_config=test_config,
            production_order__isnull=True).first()
        return obj.value_text if obj else None

    def test_page_lists_manual_only_rows(self):
        """纯手动录入的测试项也要出现在表里，否则用户根本看不到它。"""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '人工评定')
        self.assertContains(resp, '拉伸强度')

    def test_submitting_unrelated_row_keeps_manual_only_value(self):
        """提交不涉及的行时，纯手动录入的测试项必须原样保留。"""
        resp = self._post({
            f'num_{self.formula.pk}_{self.tc_order.pk}': '55.5',
        })
        self.assertEqual(resp.status_code, 302)

        self.assertEqual(self._manual_value(self.tc_manual), '合格',
                         '未出现在表单里的手动录入项不得被删除')
        agg = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_order, production_order__isnull=True)
        self.assertEqual(agg.value, Decimal('55.5'))

    def test_clearing_value_removes_manual_entry(self):
        """清空某一项的值 = 移除该测试项的手动录入记录。"""
        resp = self._post({
            f'txt_{self.formula.pk}_{self.tc_manual.pk}': '',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(self._manual_value(self.tc_manual))

    def test_can_add_new_test_item(self):
        """新增行：提交一个此前不存在的测试项目。"""
        resp = self._post({
            f'num_{self.formula.pk}_{self.tc_new.pk}': '12.3',
        })
        self.assertEqual(resp.status_code, 302)
        created = FormulaTestResult.objects.filter(
            formula=self.formula, test_config=self.tc_new,
            production_order__isnull=True).first()
        self.assertIsNotNone(created, '新测试项目应被创建')
        self.assertEqual(created.value, Decimal('12.3'))

    def test_writeback_does_not_touch_order_results(self):
        """工单回写的结果不属于本页管辖范围，不得被改动。"""
        self._post({f'num_{self.formula.pk}_{self.tc_order.pk}': '1.0'})
        order_result = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_order, production_order__isnull=False)
        self.assertEqual(order_result.value, Decimal('50.000'))

    def test_template_comments_do_not_leak_into_html(self):
        """Django 的 {# #} 不支持跨行：写成多行会原样输出到浏览器。

        这条纯粹是防回归 —— 其它测试都发现不了注释漏渲染。
        """
        html = self.client.get(self._url()).content.decode('utf-8')
        self.assertNotIn('{#', html)
        self.assertNotIn('#}', html)
        for fragment in ('data-persisted：', '与实验单编辑页的', '标记字段：', '记住本行原本'):
            self.assertNotIn(fragment, html, msg=f'模板注释泄漏到页面: {fragment}')

    def test_card_replicates_material_property_card(self):
        """卡片一比一复刻成品材料「物性指标」卡片的结构与样式约束。

        记录两个踩过的坑：
        - 套了 table-responsive（overflow-x:auto）会把 TomSelect 下拉面板裁掉；
        - 只调 .form-control/.form-select 管不到 TomSelect 另渲染的 .ts-control，
          结果选框尺寸/字号与普通输入框不一致。
        """
        html = self.client.get(self._url()).content.decode('utf-8')
        self.assertNotIn('table-responsive', html, '会裁掉下拉面板')
        self.assertIn('css/apps/app_project/test_result_writeback.css', html)
        self.assertIn('id="data-table"', html)
        self.assertIn('card-header bg-purple-lt', html)
        # 尺寸统一交给 #data-table 的 CSS 压紧，不混用 -sm
        self.assertNotIn('form-control-sm', html)
        self.assertNotIn('form-select-sm', html)

    def test_page_columns_match_formula_edit_card(self):
        """填写卡与实验单编辑页对齐；工单原始值在上面的对照卡里，按版本分列。"""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        for header in ('测试项目', '数值 / 结果', '测试日期', '备注', '删除', '工单测试结果', '均值'):
            self.assertContains(resp, header)
        self.assertNotContains(resp, '各工单原始值')
        # 对齐编辑页后的表格样式（原回写页用的是另一套 card-table table-sm small）
        self.assertContains(resp, 'table-bordered card-table text-nowrap table-sm text-center')

    def test_saves_test_date_and_remark(self):
        """测试日期与备注是编辑页有的字段，回写页必须一并保存。"""
        resp = self._post({
            f'num_{self.formula.pk}_{self.tc_order.pk}': '55.5',
            f'date_{self.tc_order.pk}': '2026-09-16',
            f'rem_{self.tc_order.pk}': '复测',
        })
        self.assertEqual(resp.status_code, 302)

        agg = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_order, production_order__isnull=True)
        self.assertEqual(agg.test_date, date(2026, 9, 16))
        self.assertEqual(agg.remark, '复测')

    def test_select_type_gets_a_dropdown(self):
        """SELECT 型测试项要渲染成下拉（编辑页是三态，回写页原先只有两态）。"""
        select_config = TestConfig.objects.create(
            category=self.tc_order.category, name='阻燃等级', standard='UL94',
            data_type='SELECT', options_config='V-0,V-1,V-2', order=5)
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=select_config,
            production_order=None, value_text='V-0')

        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'name="txt_{self.formula.pk}_{select_config.pk}"')
        self.assertContains(resp, '<option value="V-0" selected>')

    def test_select_type_value_is_saved(self):
        select_config = TestConfig.objects.create(
            category=self.tc_order.category, name='阻燃等级', standard='UL94',
            data_type='SELECT', options_config='V-0,V-1,V-2', order=6)
        resp = self._post({
            f'txt_{self.formula.pk}_{select_config.pk}': 'V-1',
        })
        self.assertEqual(resp.status_code, 302)
        saved = FormulaTestResult.objects.get(
            formula=self.formula, test_config=select_config, production_order__isnull=True)
        self.assertEqual(saved.value_text, 'V-1')

    def test_test_item_dropdown_matches_edit_page(self):
        """测试项目下拉要与实验单编辑页同款：form-select-search + 全部配置项。"""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'form-select form-select-search writeback-config')
        # 选项文案用 TestConfig.__str__（编辑页也是这个），而不是光秃秃的 name
        self.assertContains(
            resp, f'<option value="{self.tc_order.pk}" selected>{self.tc_order}</option>')

    def test_changing_test_item_removes_old_record(self):
        """把某行的测试项目改成另一个 → 原测试项的手动录入记录必须一起移除。

        否则改完刷新，旧的测试项会因为"有手动录入值"又冒出一行。
        前端改下拉时会补上 orig_{新pk}={原pk} 隐藏域，这里照此构造。
        """
        resp = self._post({
            f'num_{self.formula.pk}_{self.tc_new.pk}': '12.3',
            f'orig_{self.tc_new.pk}': str(self.tc_manual.pk),
        })
        self.assertEqual(resp.status_code, 302)

        self.assertIsNone(self._manual_value(self.tc_manual),
                          '原测试项(人工评定)的记录应被移除')
        created = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_new, production_order__isnull=True)
        self.assertEqual(created.value, Decimal('12.3'))

    def test_renaming_one_row_does_not_touch_other_unposted_rows(self):
        """改一行不得殃及本次没提交的行（并发下别人新增的项会在这里被误删）。"""
        other = TestConfig.objects.create(
            category=self.tc_order.category, name='色差', standard='内部',
            data_type='TEXT', order=7)
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=other, production_order=None, value_text='合格')

        self._post({
            f'num_{self.formula.pk}_{self.tc_new.pk}': '12.3',
            f'orig_{self.tc_new.pk}': str(self.tc_manual.pk),
        })

        self.assertIsNone(self._manual_value(self.tc_manual), '被改的那行应移除原记录')
        self.assertEqual(self._manual_value(other), '合格', '未提交的行不得被牵连')

    def test_post_without_form_marker_is_rejected(self):
        """缺少表单标记的请求不得清空手动录入数据。"""
        resp = self.client.post(self._url(), {})  # 无 writeback_form
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._manual_value(self.tc_manual), '合格',
                         '被拒时不得删除任何记录')

    def test_legacy_pk_url_redirects_to_code(self):
        """旧的版本主键地址跳到实验单号，同一张单的各版本按钮才是同一个地址。"""
        url = reverse('project_formula_mean_writeback_legacy',
                      kwargs={'pk': self.project.pk, 'formula_pk': self.formula.pk})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, self._url())

    def _add_version(self):
        return LabFormula.objects.create(
            code=self.formula.code, name='配方', material_type=self.mt,
            project=self.project, creator=self.user, version=2)

    def test_existing_manual_value_is_not_replaced_by_mean(self):
        """已有手动值时，输入框保持原值；均值只出现在只读对照卡。"""
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc_order,
            production_order=None, value=Decimal('40.000'))

        html = self.client.get(self._url()).content.decode('utf-8')
        self.assertIn(
            f'name="num_{self.formula.pk}_{self.tc_order.pk}"', html)
        self.assertIn('value="40.0000"', html)
        self.assertNotIn('value="50.0000"', html)
        self.assertIn('>50.0000<', html)

    def test_empty_manual_prefills_that_versions_mean(self):
        """该版本没有手动值时，用这一版自己的工单均值预填，不影响已有值的版本。"""
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc_order,
            production_order=None, value=Decimal('40.000'))
        other = self._add_version()
        order = ProductionOrder.objects.create(
            code='TP-6001', trial_code=other.code, creator=self.user)
        ProductionOrderFormulaDetail.objects.create(
            production_order=order, formula=other, planned_quantity=10)
        FormulaTestResult.objects.create(
            formula=other, test_config=self.tc_order,
            production_order=order, value=Decimal('48.000'))

        html = self.client.get(self._url()).content.decode('utf-8')
        self.assertIn('>v2<', html)
        self.assertIn('value="40.0000"', html)
        self.assertIn(
            f'name="num_{other.pk}_{self.tc_order.pk}"', html)
        self.assertIn('value="48.0000"', html)

    def test_saving_one_version_does_not_change_another(self):
        """只提交一个版本的格子，不改其它版本的手动值，也不改工单结果。"""
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc_order,
            production_order=None, value=Decimal('40.000'))
        other = self._add_version()
        FormulaTestResult.objects.create(
            formula=other, test_config=self.tc_manual,
            production_order=None, value_text='良好')

        resp = self._post({
            f'txt_{other.pk}_{self.tc_manual.pk}': '改过',
            f'date_{self.tc_manual.pk}': '2026-09-16',
            f'rem_{self.tc_manual.pk}': '仅v2',
        })
        self.assertEqual(resp.status_code, 302)

        kept = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_order,
            production_order__isnull=True)
        self.assertEqual(kept.value, Decimal('40.000'))
        updated = FormulaTestResult.objects.get(
            formula=other, test_config=self.tc_manual,
            production_order__isnull=True)
        self.assertEqual(updated.value_text, '改过')
        self.assertEqual(updated.test_date, date(2026, 9, 16))
        self.assertEqual(updated.remark, '仅v2')
        self.assertEqual(self._manual_value(self.tc_manual), '合格')
        order_result = FormulaTestResult.objects.get(
            formula=self.formula, test_config=self.tc_order,
            production_order__isnull=False)
        self.assertEqual(order_result.value, Decimal('50.000'))

    def test_shared_date_is_written_to_each_filled_version(self):
        """日期和备注是整行一份，写进这一行每个有值的版本。"""
        other = self._add_version()
        resp = self._post({
            f'num_{self.formula.pk}_{self.tc_new.pk}': '1.5',
            f'num_{other.pk}_{self.tc_new.pk}': '2.5',
            f'date_{self.tc_new.pk}': '2026-10-01',
            f'rem_{self.tc_new.pk}': '同行',
        })
        self.assertEqual(resp.status_code, 302)
        for formula, expected in ((self.formula, '1.5'), (other, '2.5')):
            saved = FormulaTestResult.objects.get(
                formula=formula, test_config=self.tc_new,
                production_order__isnull=True)
            self.assertEqual(saved.value, Decimal(expected))
            self.assertEqual(saved.test_date, date(2026, 10, 1))
            self.assertEqual(saved.remark, '同行')

    def test_renaming_removes_the_old_item_on_every_version(self):
        """改测试项目会清掉该实验单全部版本上的原手动记录。"""
        other = self._add_version()
        FormulaTestResult.objects.create(
            formula=other, test_config=self.tc_manual,
            production_order=None, value_text='良好')

        self._post({
            f'num_{self.formula.pk}_{self.tc_new.pk}': '12.3',
            f'orig_{self.tc_new.pk}': str(self.tc_manual.pk),
        })

        self.assertFalse(FormulaTestResult.objects.filter(
            formula=other, test_config=self.tc_manual,
            production_order__isnull=True).exists())
        self.assertIsNone(self._manual_value(self.tc_manual))


class FormulaProcessMeanWritebackButtonTests(TestCase):
    """配方过程页的均值回写按钮：关联了工单即可显示，不要求已有测试任务。"""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='wb_btn', email='wb_btn@test.local', password='x')
        self.project = Project.objects.create(name='项目按钮', manager=self.user)
        self.node = self.project.nodes.get(stage=ProjectStage.RND, round=1)
        self.mt = MaterialType.objects.create(name='PA6')
        self.formula = LabFormula.objects.create(
            code='T-7000', name='配方', material_type=self.mt,
            project=self.project, project_node=self.node,
            creator=self.user, version=1)
        self.client.force_login(self.user)

    def _page(self):
        return self.client.get(reverse(
            'project_formula_process', kwargs={'pk': self.project.pk},
        ))

    def _writeback_url(self):
        return reverse('project_formula_mean_writeback', kwargs={
            'pk': self.project.pk, 'formula_code': self.formula.code,
        })

    def test_button_shows_when_linked_order_has_no_testing_task(self):
        """关联排产工单但没有测试任务、也没有测试结果时，仍显示均值回写。"""
        order = ProductionOrder.objects.create(
            code='TP-7000', trial_code=self.formula.code, creator=self.user)
        ProductionOrderFormulaDetail.objects.create(
            production_order=order, formula=self.formula, planned_quantity=10)

        resp = self._page()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '均值回写')
        self.assertContains(resp, self._writeback_url())
        self.assertNotContains(resp, '测试退回')
        self.assertFalse(TestingTask.objects.filter(production_order=order).exists())

    def test_button_hidden_without_linked_order_or_results(self):
        resp = self._page()
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, '均值回写')

    def test_button_still_shows_when_order_results_exist(self):
        """已有工单回写结果时按钮保持显示，测试退回也仍在。"""
        category = MetricCategory.objects.create(name='力学', order=1)
        config = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        order = ProductionOrder.objects.create(
            code='TP-7001', trial_code=self.formula.code, creator=self.user)
        ProductionOrderFormulaDetail.objects.create(
            production_order=order, formula=self.formula, planned_quantity=10)
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=config,
            production_order=order, value=Decimal('50.000'))

        resp = self._page()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '均值回写')
        self.assertContains(resp, self._writeback_url())
        self.assertContains(resp, '测试退回')


class OrgLeaderProjectAccessTests(TestCase):
    """组/部门/子公司组织负责人只读穿透，不放开编辑。"""

    @classmethod
    def setUpTestData(cls):
        from app_user.models import (
            Department, ModuleAccessConfig, OrgRole, OrgRoleAssignment,
            Subsidiary, WorkGroup,
        )
        from app_user.services.identity_service import IdentityService

        cls.dept_a = Department.objects.create(name='组织穿透-部门A')
        cls.dept_b = Department.objects.create(name='组织穿透-部门B')
        cls.dept_other = Department.objects.create(name='组织穿透-部门C')
        cls.sub_a = Subsidiary.objects.create(name='组织穿透-公司A')
        cls.sub_b = Subsidiary.objects.create(name='组织穿透-公司B')
        cls.wg_a = WorkGroup.objects.create(name='组A', department=cls.dept_a, is_active=True)
        cls.wg_a2 = WorkGroup.objects.create(name='组A2', department=cls.dept_a, is_active=True)
        cls.wg_b = WorkGroup.objects.create(name='组B', department=cls.dept_b, is_active=True)
        cls.wg_decoy = WorkGroup.objects.create(name='无关组', department=cls.dept_other, is_active=True)
        cls.wg_off = WorkGroup.objects.create(name='停用组', department=cls.dept_a, is_active=False)

        ModuleAccessConfig.objects.create(
            module_code='project',
            module_name='项目',
            enforce_dept_isolation=True,
            enforce_group_isolation=True,
            share_read=True,
        )
        IdentityService.invalidate_cache('org-leader-access-test')

        def make(username, department, subsidiary=None):
            return User.objects.create_user(
                username=username,
                email=f'{username}@org-leader.test',
                password='x',
                department=department,
                subsidiary=subsidiary,
            )

        cls.manager_a = make('ol_mgr_a', cls.dept_a, cls.sub_a)
        cls.manager_a2 = make('ol_mgr_a2', cls.dept_a, cls.sub_a)
        cls.manager_b = make('ol_mgr_b', cls.dept_b, cls.sub_b)
        cls.manager_nosub = make('ol_mgr_nosub', cls.dept_b, None)
        cls.manager_off = make('ol_mgr_off', cls.dept_a, cls.sub_a)
        cls.wg_a.members.add(cls.manager_a)
        cls.wg_a2.members.add(cls.manager_a2)
        cls.wg_b.members.add(cls.manager_b)
        cls.wg_off.members.add(cls.manager_off)

        # 负责人本人不在所辖组里，且人在第三个部门，L4/L5 本来看不见 A/B
        cls.wg_leader = make('ol_wg_leader', cls.dept_other)
        cls.dept_leader = make('ol_dept_leader', cls.dept_other)
        cls.sub_leader = make('ol_sub_leader', cls.dept_other)
        cls.wrong_scope = make('ol_wrong_scope', cls.dept_other)
        for leader in (cls.wg_leader, cls.dept_leader, cls.sub_leader, cls.wrong_scope):
            cls.wg_decoy.members.add(leader)

        role_wg = OrgRole.objects.create(code='ol_group_leader', name='组长', scope='workgroup')
        role_dept = OrgRole.objects.create(code='ol_dept_manager', name='部门经理', scope='department')
        role_sub = OrgRole.objects.create(code='ol_subsidiary_gm', name='子公司负责人', scope='subsidiary')

        OrgRoleAssignment.objects.create(
            role=role_wg, user=cls.wg_leader, workgroup=cls.wg_a, is_primary=False,
        )
        OrgRoleAssignment.objects.create(
            role=role_wg, user=cls.wg_leader, workgroup=cls.wg_off, is_primary=False,
        )
        OrgRoleAssignment.objects.create(
            role=role_dept, user=cls.dept_leader, department=cls.dept_a,
        )
        OrgRoleAssignment.objects.create(
            role=role_sub, user=cls.sub_leader, subsidiary=cls.sub_a,
        )
        # 部门角色即便填了子公司，也不能据此看全公司
        OrgRoleAssignment.objects.create(
            role=role_dept, user=cls.wrong_scope, department=cls.dept_b, subsidiary=cls.sub_a,
        )

        cls.p_a = Project.objects.create(code='OL-A', name='公司A组A项目', manager=cls.manager_a)
        cls.p_a2 = Project.objects.create(code='OL-A2', name='公司A另一组项目', manager=cls.manager_a2)
        cls.p_b = Project.objects.create(code='OL-B', name='公司B项目', manager=cls.manager_b)
        cls.p_nosub = Project.objects.create(code='OL-N', name='无子公司项目', manager=cls.manager_nosub)
        cls.p_off = Project.objects.create(code='OL-OFF', name='停用组项目', manager=cls.manager_off)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        from app_user.services.identity_service import IdentityService
        IdentityService.invalidate_cache('org-leader-access-test-teardown')

    def _view(self, user):
        from django.test import RequestFactory
        from app_project.mixins import ProjectAccessMixin

        view = ProjectAccessMixin()
        view.queryset = Project.objects.all()
        view.request = RequestFactory().get('/')
        view.request.user = user
        return view

    def _visible_ids(self, user):
        return set(self._view(user).get_queryset().values_list('pk', flat=True))

    def test_workgroup_leader_sees_only_that_group(self):
        ids = self._visible_ids(self.wg_leader)
        self.assertIn(self.p_a.pk, ids)
        self.assertNotIn(self.p_a2.pk, ids)
        self.assertNotIn(self.p_b.pk, ids)
        self.assertNotIn(self.p_off.pk, ids)
        self._view(self.wg_leader).check_object_permission(self.p_a)

    def test_department_leader_sees_other_groups_in_department(self):
        ids = self._visible_ids(self.dept_leader)
        self.assertIn(self.p_a.pk, ids)
        self.assertIn(self.p_a2.pk, ids)
        self.assertNotIn(self.p_b.pk, ids)
        self._view(self.dept_leader).check_object_permission(self.p_a2)

    def test_subsidiary_leader_sees_company_projects_only(self):
        from django.core.exceptions import PermissionDenied

        ids = self._visible_ids(self.sub_leader)
        self.assertIn(self.p_a.pk, ids)
        self.assertIn(self.p_a2.pk, ids)
        self.assertNotIn(self.p_b.pk, ids)
        self.assertNotIn(self.p_nosub.pk, ids)
        view = self._view(self.sub_leader)
        view.check_object_permission(self.p_a)
        with self.assertRaises(PermissionDenied):
            view.check_object_permission(self.p_nosub)

    def test_department_role_does_not_inherit_subsidiary_field(self):
        ids = self._visible_ids(self.wrong_scope)
        self.assertNotIn(self.p_a.pk, ids)
        self.assertIn(self.p_b.pk, ids)

    def test_leaders_still_cannot_edit(self):
        from django.core.exceptions import PermissionDenied as Denied

        for user in (self.wg_leader, self.dept_leader, self.sub_leader):
            with self.assertRaises(Denied):
                self._view(user).check_edit_permission(self.p_a)


class FormulaTestReturnTests(TestCase):
    """配方过程页「测试退回」：仅项目负责人可把工单最新测试任务退回测试中。"""

    def setUp(self):
        from django.contrib.auth.models import Permission

        from app_user.models import ModuleAccessConfig, RoleGroup, UserRole
        from app_user.services.identity_service import IdentityService

        role = UserRole.objects.create(code='RD_TEST_RETURN', name='研发工程师')
        group = RoleGroup.objects.create(code='RND_TEST_RETURN', name='研发组')
        group.roles.add(role)
        cfg, _ = ModuleAccessConfig.objects.get_or_create(
            module_code='project',
            defaults={'module_name': '项目', 'min_level': 1},
        )
        cfg.role_groups.add(group)
        IdentityService.invalidate_cache('formula-test-return')

        def make(username, *, superuser=False):
            if superuser:
                user = User.objects.create_superuser(
                    username=username, email=f'{username}@test.local', password='x')
            else:
                user = User.objects.create_user(
                    username=username, email=f'{username}@test.local', password='x')
                user.user_type = role
                user.user_level = cfg.min_level
                user.save()
                user.user_permissions.add(Permission.objects.get(
                    codename='view_project', content_type__app_label='app_project'))
            return user

        self.manager = make('return_mgr')
        self.member = make('return_member')
        self.project = Project.objects.create(name='退回项目', manager=self.manager)
        self.project.members.create(user=self.member)
        self.node = self.project.nodes.get(stage='RND')
        self.mt = MaterialType.objects.create(name='PA66-RET')
        self.formula = LabFormula.objects.create(
            code='T-RET', name='配方', material_type=self.mt,
            project=self.project, project_node=self.node,
            creator=self.manager, version=1)
        category = MetricCategory.objects.create(name='力学', order=1)
        self.tc = TestConfig.objects.create(
            category=category, name='拉伸强度', standard='ISO 527',
            data_type='NUMBER', unit='MPa', order=1)
        self.order = ProductionOrder.objects.create(
            code='PO-RET', trial_code=self.formula.code, creator=self.manager,
            project=self.project, status=ProductionOrder.Status.COMPLETED)
        ProductionOrderFormulaDetail.objects.create(
            production_order=self.order, formula=self.formula, planned_quantity=10)
        FormulaTestResult.objects.create(
            formula=self.formula, test_config=self.tc,
            production_order=self.order, value=Decimal('50.000'))
        self.older = TestingTask.objects.create(
            production_order=self.order, status=TestingTask.Status.RESULTS_WRITTEN_BACK)
        self.task = TestingTask.objects.create(
            production_order=self.order, status=TestingTask.Status.RESULTS_WRITTEN_BACK)
        self.other_order = ProductionOrder.objects.create(
            code='PO-OTHER', trial_code=self.formula.code, creator=self.manager,
            project=self.project, status=ProductionOrder.Status.COMPLETED)
        self.other_task = TestingTask.objects.create(
            production_order=self.other_order,
            status=TestingTask.Status.RESULTS_WRITTEN_BACK)

    def tearDown(self):
        from app_user.services.identity_service import IdentityService
        IdentityService.invalidate_cache('formula-test-return-teardown')

    def _url(self, order=None):
        order = order or self.order
        return reverse('project_formula_test_return', kwargs={
            'pk': self.project.pk,
            'formula_pk': self.formula.pk,
            'order_pk': order.pk,
        })

    def _post(self, order=None):
        return self.client.post(
            self._url(order),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_manager_returns_latest_task_only(self):
        self.client.force_login(self.manager)
        resp = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'success')
        self.task.refresh_from_db()
        self.older.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.IN_PROGRESS)
        self.assertEqual(self.older.status, TestingTask.Status.RESULTS_WRITTEN_BACK)
        self.assertTrue(FormulaTestResult.objects.filter(
            formula=self.formula, production_order=self.order, value=Decimal('50.000'),
        ).exists())

    def test_member_cannot_return(self):
        self.client.force_login(self.member)
        resp = self._post()
        self.assertEqual(resp.status_code, 403)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    def test_order_without_written_results_is_rejected(self):
        self.client.force_login(self.manager)
        resp = self._post(self.other_order)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()['status'], 'error')
        self.other_task.refresh_from_db()
        self.assertEqual(self.other_task.status, TestingTask.Status.RESULTS_WRITTEN_BACK)

    def test_process_page_renders_return_button_for_order_tab(self):
        self.client.force_login(self.manager)
        resp = self.client.get(reverse(
            'project_formula_process', kwargs={'pk': self.project.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '测试退回')
        self.assertContains(resp, self._url())
        self.assertContains(resp, 'data-can-return="1"')


class MemberShareRatioSnapshotTests(TestCase):
    """表单填百分数，快照存比例：70 → 0.70。绩效分按质量分 ÷100 的满分 1。"""

    def test_form_percentage_is_stored_as_ratio(self):
        from decimal import Decimal

        from django.utils import timezone

        from app_project.utils.signals import _record_member_snapshot

        manager = _make_user('share_70')
        project = Project.objects.create(name='占比70', manager=manager)
        snap = _record_member_snapshot(
            project, manager.pk, 'RD',
            Decimal('80'), Decimal('70'), Decimal('1.50'),
            timezone.now(),
        )
        self.assertEqual(snap.workload_share, Decimal('0.70'))
        self.assertEqual(snap.quality_score, Decimal('80'))
        self.assertEqual(snap.workload_score, Decimal('0.56'))
        self.assertEqual(snap.effective_score, Decimal('0.84'))


class FormulaProcessStageTests(TestCase):
    """开发周期完成可以挂配方，过程页必须出这个阶段的 Tab。"""

    def test_order_stage_formula_stays_on_its_own_tab(self):
        from django.urls import reverse

        from app_formula.models import LabFormula
        from app_material.models import MaterialType

        manager = User.objects.create_superuser(
            username='order_mgr', email='order_mgr@test.local', password='x')
        project = Project.objects.create(name='周期完成', manager=manager)
        material_type = MaterialType.objects.create(name='PA-ORDER')
        rnd = project.nodes.get(stage=ProjectStage.RND)
        order = project.nodes.get(stage=ProjectStage.ORDER)
        LabFormula.objects.create(
            code='T-RND', name='研发配方', material_type=material_type,
            project=project, project_node=rnd, creator=manager, version=1)
        LabFormula.objects.create(
            code='T-ORDER', name='开发周期配方', material_type=material_type,
            project=project, project_node=order, creator=manager, version=1)

        self.client.force_login(manager)
        url = reverse('project_formula_process', kwargs={'pk': project.pk})
        overview = self.client.get(url)
        self.assertEqual(overview.status_code, 200)
        self.assertContains(overview, '开发周期完成')

        pinned = self.client.get(f'{url}?stage=ORDER&round=1')
        self.assertEqual(pinned.status_code, 200)
        self.assertContains(pinned, 'T-ORDER')
        self.assertEqual(pinned.context['active_stage'], ProjectStage.ORDER)
        self.assertEqual(pinned.context['selected_formula'].code, 'T-ORDER')
