"""
附件 CRUD 视图

提供统一的附件上传、列表、下载、删除功能。
所有视图通过 PermissionAdapter 自动适配各业务模块的权限策略。
"""
import logging
import uuid as _uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from .forms import AttachmentUploadForm
from .models import Attachment
from .validators import MAX_UPLOAD_MB
from .registry import get_attachment_config_for_ct
from .utils import PermissionAdapter

logger = logging.getLogger(__name__)

# HTMX 弹窗里的失败文案。普通表单提交也用同一句，避免两套说法。
_UPLOAD_FORM_ERROR = '上传失败，请检查文件格式和大小（最大50MB）。'
_UPLOAD_SAVE_ERROR = '上传失败，文件未能保存，请稍后重试。'


# ==========================================
# 基础 Mixin：解析父对象 + 权限检查
# ==========================================
class AttachmentBaseMixin:
    """
    所有附件视图的基础 Mixin。

    负责：
    1. 根据 content_type_id + object_id 解析父对象
    2. 查找附件配置
    3. 构建 PermissionAdapter 并执行权限检查
    """

    def resolve_parent(self, content_type_id, object_id):
        """
        解析父对象。

        Returns:
            (content_type, parent_obj, config)
        """
        ct = get_object_or_404(ContentType, id=content_type_id)
        model_class = ct.model_class()
        if model_class is None:
            raise Http404('模型不存在')
        parent = get_object_or_404(model_class, pk=object_id)
        try:
            config = get_attachment_config_for_ct(ct)
        except ValueError:
            raise Http404('该资源不支持附件功能')
        return ct, parent, config

    def check_permission(self, config, parent_obj, action='view'):
        """调用 PermissionAdapter 执行完整权限校验。"""
        adapter = PermissionAdapter(config)
        adapter.check(self.request, parent_obj, action)


# ==========================================
# 附件列表视图
# ==========================================
class AttachmentListView(AttachmentBaseMixin, View):
    """
    附件列表（HTMX 局部刷新）。

    GET /attachment/<content_type_id>/<object_id>/
    返回文件列表 HTML 片段，支持 HTMX 和普通请求。
    """

    def get(self, request, content_type_id, object_id):
        ct, parent, config = self.resolve_parent(content_type_id, object_id)
        self.check_permission(config, parent, action='view')

        attachments = Attachment.objects.filter(
            content_type=ct,
            object_id=object_id,
            is_deleted=False,
        ).select_related('uploader').order_by('-uploaded_at')

        context = {
            'attachments': attachments,
            'parent': parent,
            'config': config,
            'content_type_id': content_type_id,
            'object_id': object_id,
        }

        # HTMX 请求返回纯内容，普通请求返回完整页面片段
        if request.headers.get('HX-Request'):
            return render(request, 'apps/app_attachment/_file_list.html', context)

        return render(request, 'apps/app_attachment/_attachment_panel.html', context)


# ==========================================
# 附件上传视图
# ==========================================
class AttachmentUploadView(AttachmentBaseMixin, View):
    """
    附件上传（支持 HTMX 弹窗 + 传统表单）。

    GET  /attachment/<ct_id>/<obj_id>/upload/
         → 返回上传表单（HTMX 弹窗内容）

    POST /attachment/<ct_id>/<obj_id>/upload/
         → 处理文件上传
    """

    def get(self, request, content_type_id, object_id):
        ct, parent, config = self.resolve_parent(content_type_id, object_id)
        self.check_permission(config, parent, action='add')

        # 支持 URL query param 预填 group_key
        initial_group_key = request.GET.get('group_key', '')
        form = AttachmentUploadForm(
            config=config,
            initial={'group_key': initial_group_key},
        )
        return self._render_upload_modal(
            request, parent, config, content_type_id, object_id, form,
            group_label=self._group_label_for(parent, config, initial_group_key),
        )

    def _get_group_choices(self, parent, config):
        """通过 config.group_choices_resolver 获取分组选项"""
        choices = [('', '通用资料（不关联节点）')]
        if config.group_choices_resolver:
            try:
                extra = config.group_choices_resolver(parent)
                if extra:
                    choices.extend(extra)
            except Exception:
                pass
        return choices

    def _group_label_for(self, parent, config, group_key):
        if not group_key or not config.group_field:
            return ''
        for key, label in self._get_group_choices(parent, config):
            if key == group_key:
                return label
        return ''

    def _render_upload_modal(
        self, request, parent, config, content_type_id, object_id, form,
        group_label='', upload_error='',
    ):
        return render(request, 'apps/app_attachment/_upload_modal.html', {
            'form': form,
            'parent': parent,
            'config': config,
            'content_type_id': content_type_id,
            'object_id': object_id,
            'group_label': group_label,
            'upload_error': upload_error,
            'max_upload_mb': MAX_UPLOAD_MB,
        })

    def _reject_upload(
        self, request, parent, config, content_type_id, object_id, form, upload_error,
    ):
        """HTMX 把错误画回弹窗（200，否则 htmx 2 不替换 4xx）。普通提交仍走 message。"""
        if request.headers.get('HX-Request'):
            return self._render_upload_modal(
                request, parent, config, content_type_id, object_id, form,
                group_label=self._group_label_for(
                    parent, config, request.POST.get('group_key', ''),
                ),
                upload_error=upload_error,
            )
        messages.error(request, upload_error)
        return redirect(request.META.get('HTTP_REFERER', '/'))

    def post(self, request, content_type_id, object_id):
        ct, parent, config = self.resolve_parent(content_type_id, object_id)
        self.check_permission(config, parent, action='add')

        # 检查附件数量限制
        if config.max_attachments is not None:
            current_count = Attachment.objects.filter(
                content_type=ct,
                object_id=object_id,
                is_deleted=False,
            ).count()
            if current_count >= config.max_attachments:
                form = AttachmentUploadForm(request.POST, request.FILES, config=config)
                return self._reject_upload(
                    request, parent, config, content_type_id, object_id, form,
                    f'附件数量已达上限（{config.max_attachments}个），请删除旧文件后再上传。',
                )

        form = AttachmentUploadForm(request.POST, request.FILES, config=config)

        if form.is_valid():
            attachment = form.save(commit=False)
            attachment.content_type = ct
            attachment.object_id = object_id
            attachment.uploader = request.user
            try:
                attachment.save()
            except Exception:
                logger.exception(
                    '附件上传写入失败 content_type=%s object_id=%s',
                    content_type_id, object_id,
                )
                return self._reject_upload(
                    request, parent, config, content_type_id, object_id, form,
                    _UPLOAD_SAVE_ERROR,
                )

            messages.success(request, f'文件 "{attachment.display_name}" 上传成功')
            if request.headers.get('HX-Request'):
                return HttpResponse(status=204, headers={'HX-Refresh': 'true'})
            return redirect(request.META.get('HTTP_REFERER', '/'))

        return self._reject_upload(
            request, parent, config, content_type_id, object_id, form,
            _UPLOAD_FORM_ERROR,
        )


# ==========================================
# Token 解析（下载 / 预览共用）
# ==========================================
class AttachmentTokenMixin(AttachmentBaseMixin):
    """
    通过 download_token 解析附件并完成查看权限校验。

    无效 token / 无权限 / 文件缺失 一律 403，不区分「不存在」。
    """

    def resolve_by_token(self, token):
        try:
            _uuid.UUID(str(token))
        except (ValueError, AttributeError, TypeError):
            raise PermissionDenied

        attachment = (
            Attachment.objects
            .select_related('content_type')
            .filter(download_token=token, is_deleted=False)
            .first()
        )
        if attachment is None:
            raise PermissionDenied

        ct = attachment.content_type
        try:
            config = get_attachment_config_for_ct(ct)
        except ValueError:
            raise PermissionDenied

        model_class = ct.model_class()
        if model_class is None:
            raise PermissionDenied
        parent = model_class.objects.filter(pk=attachment.object_id).first()
        if parent is None:
            raise PermissionDenied
        self.check_permission(config, parent, action='view')

        if not attachment.file:
            raise PermissionDenied
        return attachment, parent, config


# ==========================================
# 附件下载视图
# ==========================================
class AttachmentDownloadView(AttachmentTokenMixin, View):
    """
    安全文件下载。

    GET /attachment/download/<token>/
    UUID token 防枚举：无效 token 统一返回 403。
    默认内联打开；?dl=1 才作为附件下载（能预览的文件，操作列下载按钮用这个）。
    """

    def get(self, request, token):
        attachment, _parent, _config = self.resolve_by_token(token)
        try:
            filename = attachment.display_name or attachment.filename
            return FileResponse(
                attachment.file.open('rb'),
                as_attachment=request.GET.get('dl') == '1',
                filename=filename,
            )
        except FileNotFoundError:
            raise PermissionDenied


# ==========================================
# 通用在线预览分发
# ==========================================
VIEWER_TEMPLATES = {
    'cad3d': 'apps/app_attachment/cad_preview.html',
    'office': 'apps/app_attachment/office_preview.html',
}


class AttachmentViewerView(AttachmentTokenMixin, View):
    """
    通用在线预览页。

    GET /attachment/viewer/<token>/
    按 attachment.preview_kind 选择模板（cad3d / office）。
    不支持预览的类型返回 404（与无权限 403 区分，避免对 PDF 打开空画布）。
    """

    def get(self, request, token):
        attachment, parent, config = self.resolve_by_token(token)
        kind = attachment.preview_kind
        template_name = VIEWER_TEMPLATES.get(kind)
        if not template_name:
            raise Http404('该文件不支持在线预览')

        download_url = reverse(
            'attachment:download',
            kwargs={'token': attachment.download_token},
        )
        context = {
            'attachment': attachment,
            'parent': parent,
            'config': config,
            'download_url': download_url,
        }
        if kind == 'office':
            static_url = settings.STATIC_URL
            if not static_url.endswith('/'):
                static_url += '/'
            context['office_boot'] = {
                'downloadUrl': download_url,
                'fileName': attachment.display_name or attachment.filename,
                'fileType': attachment.office_file_type,
                'packagesPath': static_url + 'onlyoffice-web-comp/public/packages',
            }
        return render(request, template_name, context)


# ==========================================
# 附件删除视图
# ==========================================
class AttachmentDeleteView(AttachmentBaseMixin, View):
    """
    附件删除（软删除）。

    POST /attachment/delete/<pk>/
    """

    def post(self, request, pk):
        attachment = get_object_or_404(
            Attachment.objects.select_related('content_type'),
            pk=pk,
            is_deleted=False,
        )

        ct = attachment.content_type
        config = get_attachment_config_for_ct(ct)

        # 解析父对象用于权限检查
        model_class = ct.model_class()
        if model_class is None:
            raise Http404('模型不存在')
        parent = get_object_or_404(model_class, pk=attachment.object_id)
        self.check_permission(config, parent, action='delete')

        # 软删除
        attachment.is_deleted = True
        attachment.save(update_fields=['is_deleted'])

        messages.success(request, f'文件 "{attachment.display_name}" 已删除')

        if request.headers.get('HX-Request'):
            return HttpResponse(status=204, headers={'HX-Refresh': 'true'})

        return redirect(request.META.get('HTTP_REFERER', '/'))
