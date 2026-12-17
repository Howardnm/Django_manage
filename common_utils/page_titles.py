"""浏览器标签标题。

子模板的 ``{% block title %}`` 优先，其次是视图放进上下文的 ``page_title``，
都没有时按 ``request.resolver_match.view_name`` 查这里。
有命名空间时键是 ``color_center:task_list`` 这种 ``view_name``。

只登记前两级覆盖不到的整页。文案跟该页现有的 ``<h2 class="page-title">``，
不另起名字。``{对象.字段}`` 从当前模板上下文取值，不再查库；
取不到或结果为空，回退「系统」。
"""

import re
from string import Formatter

DEFAULT_TITLE = '系统'

# 固定标题：列表、看板。动态标题：详情页对象名称，不加页头前缀。
PAGE_TITLES = {
    # 项目
    'project_list': '项目进度管理',
    'project_detail': '{project.name}',
    'project_edit': '编辑项目: {form.instance.name}',
    'project_create': '新建项目',
    'project_formula_process': '{project.name}',
    'project_form_list': '{project.name}',
    'business_segment_list': '业务板块管理',
    'business_segment_edit': '编辑业务板块',
    'business_segment_create': '新增业务板块',
    'failure_reason_list': '不合格原因管理',
    'failure_reason_edit': '编辑不合格原因',
    'failure_reason_create': '新增不合格原因',
    'feedback_type_list': '客户意见类型管理',
    'feedback_type_edit': '编辑客户意见类型',
    'feedback_type_create': '新增客户意见类型',
    'project_score_rule_list': '绩效评分规则配置',
    'project_score_rule_edit': '编辑评分规则',
    'project_score_rule_create': '新增评分规则',

    # 配方
    'formula_list': '配方数据库',
    'formula_detail': '{formula.code} {formula.name}',

    # 材料
    'material_list': '公共材料库',
    'material_detail': '{material.grade_name}',

    # 质量标准
    'quality_standard_list': '成品质量标准',
    'quality_standard_add': '新建质量标准',
    'quality_standard_detail': '{standard}',
    'quality_standard_edit': '编辑标准: {standard}',
    'quality_standard_compare': '版本对比: {standard}',
    'quality_field_list': '标准补充字段',
    'quality_field_add': '新增补充字段',
    'quality_field_edit': '编辑字段: {object.name}',

    # 原材料
    'raw_material_list': '原材料库管理',
    'raw_material_detail': '{material.name} {material.model_name}',
    'raw_supplier_list': '供应商管理',

    # 工艺
    'process_machine_list': '机台型号管理',
    'process_screw_list': '螺杆组合管理',
    'process_screw_detail': '{screw.name}',
    'process_profile_list': '工艺方案管理',
    'process_profile_detail': '{profile.name}',

    # 仓储
    'repo_customer_list': '客户名录库',
    'repo_oem_list': '主机厂(OEM) 名录',
    'repo_grade_factor_list': '项目等级因子设置',
    'repo_grade_factor_edit': '编辑等级因子',
    'repo_grade_factor_create': '新增等级因子',
    'repo_project_edit': '{project.name}',
    'repo_project_file_detail': '{project.name}',

    # 基础研究
    'basic_research_list': '基础研究项目管理',
    'basic_research_detail': '{project.name}',
    'basic_research_form_list': '{project.name}',
    'basic_research_file_list': '{project.name}',
    'basic_research_edit': '编辑基础研究项目: {form.instance.name}',
    'basic_research_create': '新建基础研究项目',
    'basic_research_formula_process': '{project.name}',

    # 工作流
    'workflow_definition_list': '流程定义管理',
    'workflow_editor_create': '流程编辑',
    'workflow_editor_edit': '{definition.name}',
    'workflow_my_tasks': '我的待办任务',
    'workflow_completed_tasks': '我的已办任务',
    'workflow_initiated_list': '我发起的流程',
    'workflow_instance_detail': '{instance.definition.name}',

    # 表单、通知
    'form_template_list': '表单模板管理',
    'form_create_wizard': '创建表单',
    'my_drafts': '我的草稿',
    'my_submissions': '我的提交记录',
    'notification_list': '我的消息通知',
}


class _AttrFormatter(Formatter):
    """``{project.name}`` 走属性，缺失字段留空而不是抛错。"""

    def get_field(self, field_name, args, kwargs):
        obj, used = super().get_field(field_name, args, kwargs)
        return obj, used

    def get_value(self, key, args, kwargs):
        if isinstance(key, int):
            return args[key]
        return kwargs[key]

    def format_field(self, value, format_spec):
        if value is None:
            return ''
        return super().format_field(value, format_spec)


def resolve_title(view_name, context):
    """返回标签文字。``page_title`` 优先于注册表，都没有则返回「系统」。"""
    page_title = context.get('page_title')
    if page_title:
        text = str(page_title).strip()
        if text:
            return text

    pattern = PAGE_TITLES.get(view_name or '')
    if not pattern:
        return DEFAULT_TITLE
    if '{' not in pattern:
        return pattern

    try:
        text = _AttrFormatter().vformat(pattern, (), context)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return DEFAULT_TITLE
    # 可选字段为空时会留下多余空格，例如没有型号的原材料
    text = re.sub(r'\s+', ' ', text).strip()
    return text or DEFAULT_TITLE
