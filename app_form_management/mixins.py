from django.core.exceptions import PermissionDenied
from app_user.mixins import UnifiedAccessMixin


class FormManagementAccessMixin(UnifiedAccessMixin):
    """表单管理模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'form_management'
    module_name = '表单管理中心'
    module_description = (
        '表单管理中心。控制表单模板与提交的增删改查、创建向导、我的草稿与提交。'
        '对象级限提交者或审批人。'
    )
    module_notes = """
【视图】14 个（app_form_management/views.py）
  · 表单模板 列表/新建/编辑/基本信息更新/删除/详情
  · 表单提交 创建/详情/删除、创建向导、我的草稿、我的提交
  · 表单内 fcUpload 附件上传 API 与软删除 API（FormUploadView / FormUploadDeleteView，
    permission_required 未声明 → []，权限由 _check_attachment_modify_permission 把关）
  · FormSubmissionDeleteView.post 有 check_edit_permission（views.py:980），
    放在同一个 try 内以保持 JsonResponse(403) 而非重定向

【非视图消费点】
  · 模板管理按钮显隐（views.py:43-45 的 user_can ×3 → template_list.html:17,81,97
    的 can_create/change/delete_template；views.py:158 → template_detail.html:32）
  · 个人工作台「我提交的表单」卡片显隐（app_panel/mixins.py:44 的
    WorkspaceFormCardMixin.user_has_form_access）
  · 附件：FormSubmission（apps.py:28，分类 OTHER 表单附件）
  · 菜单：顶级「表单管理中心」+ 3 个子项

【覆写方法】
  · check_object_permission()（:16-35）：完全不复用基类隔离。
    放行 = 超管 OR obj.submitted_by_id == user.pk OR
    WorkflowTask.objects.filter(instance_id=obj.workflow_instance_id, assigned_to=user).exists()
    否则 PermissionDenied("您无权查看该表单的附件")

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 check_object_permission 不调 super() → L4/L5/owner/bypass 等所有配置维度
    对表单对象级一律失效，只有 is_superuser 短路生效
  · FormSubmission.submitted_by 38/38 全部有值 → edit_mode 配 owner 语义更贴切，
    但会收紧「审批人删他人草稿」这条罕见路径，故本轮回填 open
  · 该 mixin 没有覆写 check_edit_permission → 补调用后走基类
  · 视图内还有多处手写归属判断（views.py:186/236/344/354/731-773），
    不经过 mixin 体系
"""
    user_link_fields = ['submitted_by', 'manager', 'creator', 'user', 'owner', 'uploader', 'salesperson']

    def check_object_permission(self, obj):
        """表单附件查看权限：仅提交者 + 审批流程参与人。"""
        user = self.request.user
        if user.is_superuser:
            return True

        # 提交者本人
        if hasattr(obj, 'submitted_by') and obj.submitted_by_id == user.pk:
            return True

        # 审批流程中的审批人（已分配过任务）
        if hasattr(obj, 'workflow_instance_id') and obj.workflow_instance_id:
            from app_workflow.models import WorkflowTask
            if WorkflowTask.objects.filter(
                instance_id=obj.workflow_instance_id,
                assigned_to=user,
            ).exists():
                return True

        raise PermissionDenied("您无权查看该表单的附件")
