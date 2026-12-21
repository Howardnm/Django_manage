"""Office 只读预览：后缀归类 + viewer 路由。"""
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from app_attachment.models import Attachment
from app_form_management.models import FormSubmission, FormTemplate

User = get_user_model()


class OfficePreviewKindTests(SimpleTestCase):
    def _att(self, name):
        att = Attachment()
        att.file.name = name
        return att

    def test_formats_map_to_editor_kinds(self):
        cases = {
            'a.docx': ('DOCX', 'ti ti-file-text'),
            'a.doc': ('DOCX', 'ti ti-file-text'),
            'a.docm': ('DOCX', 'ti ti-file-text'),
            'a.odt': ('DOCX', 'ti ti-file-text'),
            'a.rtf': ('DOCX', 'ti ti-file-text'),
            'a.txt': ('DOCX', 'ti ti-file-text'),
            'a.TXT': ('DOCX', 'ti ti-file-text'),
            'b.xlsx': ('XLSX', 'ti ti-table'),
            'b.xls': ('XLSX', 'ti ti-table'),
            'b.ods': ('XLSX', 'ti ti-table'),
            'b.csv': ('XLSX', 'ti ti-table'),
            'c.pptx': ('PPTX', 'ti ti-presentation'),
            'c.ppt': ('PPTX', 'ti ti-presentation'),
            'c.odp': ('PPTX', 'ti ti-presentation'),
        }
        for name, (file_type, icon) in cases.items():
            att = self._att(name)
            self.assertEqual(att.preview_kind, 'office', name)
            self.assertEqual(att.office_file_type, file_type, name)
            self.assertEqual(att.file_icon_class, icon, name)
            self.assertFalse(att.can_preview_3d, name)

    def test_pdf_and_cad_stay_unchanged(self):
        pdf = self._att('spec.pdf')
        self.assertEqual(pdf.preview_kind, '')
        self.assertEqual(pdf.office_file_type, '')
        self.assertEqual(pdf.file_icon_class, 'ti ti-file')

        step = self._att('part.step')
        self.assertEqual(step.preview_kind, 'cad3d')
        self.assertEqual(step.office_file_type, '')
        self.assertEqual(step.file_icon_class, 'ti ti-box')


class OfficeViewerTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='office-admin', email='office-admin@test.dev', password='x')
        self.template = FormTemplate.objects.create(
            name='办公预览表单',
            form_config=[],
            form_option={},
        )
        self.submission = FormSubmission.objects.create(
            template=self.template,
            submitted_by=self.admin,
            form_data={},
            status='DRAFT',
        )
        self.ct = ContentType.objects.get_for_model(FormSubmission)

    def _create(self, filename):
        return Attachment.objects.create(
            content_type=self.ct,
            object_id=self.submission.pk,
            file=SimpleUploadedFile(filename, b'office-bytes', content_type='application/octet-stream'),
            uploader=self.admin,
            category='OTHER',
        )

    def test_docx_viewer_is_readonly_page(self):
        att = self._create('报告.docx')
        self.client.force_login(self.admin)
        url = reverse('attachment:viewer', kwargs={'token': att.download_token})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'onlyoffice-container')
        self.assertContains(response, 'iframe-office-id')
        self.assertContains(response, 'onlyoffice-manager.js')
        self.assertContains(response, 'onlyoffice-web-comp/public/packages')
        self.assertContains(response, '报告.docx')
        self.assertContains(response, '"fileType": "DOCX"')
        self.assertContains(response, 'readOnly = true')
        self.assertContains(response, '上传')
        self.assertContains(response, '新建文档')
        self.assertContains(response, '下载原文件')
        self.assertContains(
            response,
            reverse('attachment:download', kwargs={'token': att.download_token}),
        )
        self.assertContains(response, '导出')
        self.assertContains(response, '打印日志')
        self.assertContains(response, '只读')
        self.assertContains(response, '更多')
        self.assertContains(response, 'data-office-action="export" data-office-needs-ready disabled')
        self.assertContains(response, '已输出到浏览器控制台')
        self.assertContains(response, '<title>报告.docx</title>')
        self.assertNotContains(response, 'office-preview-title')
        self.assertNotContains(response, 'page-wrapper')
        self.assertNotContains(response, 'cdn.jsdelivr.net')
        self.assertNotContains(response, '附件预览')

    def test_sheet_and_slide_file_types(self):
        self.client.force_login(self.admin)
        expected = {
            '表.csv': 'XLSX',
            '幻灯.odp': 'PPTX',
            '文.odt': 'DOCX',
        }
        for filename, file_type in expected.items():
            att = self._create(filename)
            url = reverse('attachment:viewer', kwargs={'token': att.download_token})
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, filename)
            self.assertContains(response, f'"fileType": "{file_type}"')

    def test_anonymous_office_is_403(self):
        att = self._create('笔记.txt')
        url = reverse('attachment:viewer', kwargs={'token': att.download_token})
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_file_list_name_opens_preview_when_available(self):
        """能预览：文件名进 viewer，下载按钮强制下载。不能预览：两者都是原来的打开地址。"""
        docx = self._create('报告.docx')
        pdf = self._create('说明.pdf')
        html = render_to_string('apps/app_attachment/_file_list.html', {
            'attachments': [docx, pdf],
            'config': None,
            'content_type_id': self.ct.id,
            'object_id': self.submission.pk,
        })
        docx_viewer = reverse('attachment:viewer', kwargs={'token': docx.download_token})
        docx_download = reverse('attachment:download', kwargs={'token': docx.download_token})
        pdf_download = reverse('attachment:download', kwargs={'token': pdf.download_token})

        # 文件名和预览按钮进预览页；下载按钮带 dl=1
        self.assertEqual(html.count(f'href="{docx_viewer}"'), 2)
        self.assertEqual(html.count(docx_download + '?dl=1'), 1)
        self.assertNotIn(f'href="{docx_download}"', html)
        # 不能预览：文件名和下载按钮都是原来的下载地址
        self.assertEqual(html.count(f'href="{pdf_download}"'), 2)
        self.assertNotIn(pdf_download + '?dl=1', html)
        self.assertNotIn(
            reverse('attachment:viewer', kwargs={'token': pdf.download_token}),
            html,
        )
        self.assertEqual(html.count('ti-eye'), 1)
        self.assertEqual(html.count('ti-download'), 2)
        self.assertIn('btn-sm', html)
        self.assertNotIn('btn-icon', html)
