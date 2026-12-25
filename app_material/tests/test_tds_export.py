"""物性表导出：Word 仍走模板，PDF 转换的是这份 Word。"""
import io
import os
import sys
import textwrap
import zipfile
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from app_material.models.material import (
    MaterialCharacteristic,
    MaterialDataPoint,
    MaterialLibrary,
    MaterialProcessingCondition,
    MaterialType,
    MetricCategory,
    TestConfig,
)
from app_material.services.tds_pdf import TdsPdfError, build_tds_pdf, docx_to_pdf
from app_material.views.MaterialTds import build_tds_docx, typical_value_text

User = get_user_model()


class TypicalValueTextTests(TestCase):
    def test_number_modes_and_text(self):
        item = {
            'data_type': 'NUMBER',
            'value': Decimal('80'),
            'min_value': Decimal('70'),
            'max_value': Decimal('90'),
        }
        self.assertEqual(typical_value_text(item), '70 ~ 90')
        self.assertEqual(typical_value_text(item, 'single'), '80')
        self.assertEqual(typical_value_text({**item, 'min_value': Decimal('5'), 'max_value': Decimal('5')}), '5')
        self.assertEqual(typical_value_text({**item, 'max_value': None}), '≥ 70')
        self.assertEqual(
            typical_value_text({**item, 'min_value': None, 'max_value': Decimal('3.5')}),
            '≤ 3.5',
        )
        self.assertEqual(typical_value_text({**item, 'min_value': None, 'max_value': None}), '80')
        self.assertEqual(typical_value_text({'data_type': 'TEXT', 'value': '通过'}), '通过')
        self.assertEqual(typical_value_text({'data_type': 'TEXT', 'value': ''}), '')


class TdsExportViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('tds-admin', 'tds@test.dev', 'x')
        cls.category = MaterialType.objects.create(name='PA66')
        cls.material = MaterialLibrary.objects.create(
            grade_name='耐热尼龙',
            manufacturer='华东基地',
            sap_material_code='SAP-TDS-1',
            category=cls.category,
        )
        MaterialCharacteristic.objects.create(name='耐热')
        cls.material.characteristics.add(MaterialCharacteristic.objects.get(name='耐热'))
        metric = MetricCategory.objects.create(name='机械', order=1)
        config = TestConfig.objects.create(
            category=metric, name='拉伸强度', standard='ISO 527', unit='MPa',
        )
        MaterialDataPoint.objects.create(
            material=cls.material, test_config=config, value=Decimal('80'),
            min_value=Decimal('70'),
        )
        MaterialProcessingCondition.objects.create(
            material=cls.material, melt_temp_value='220℃', pre_dry_value='80℃ 3h',
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_default_export_is_still_docx(self):
        url = reverse('material_export_tds', kwargs={'pk': self.material.pk})
        docx = self.client.get(url)
        self.assertEqual(docx.status_code, 200)
        self.assertTrue(docx.content.startswith(b'PK'))
        self.assertEqual(self.client.get(url, {'format': 'other'}).status_code, 404)

    def test_pdf_export_converts_the_filled_docx(self):
        url = reverse('material_export_tds', kwargs={'pk': self.material.pk})
        expected = build_tds_docx(self.material, 'single')
        with patch('app_material.services.tds_pdf.docx_to_pdf', return_value=b'%PDF-from-docx') as convert:
            pdf = self.client.get(url, {'format': 'pdf', 'value_mode': 'single'})
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertEqual(pdf.content, b'%PDF-from-docx')
        self.assertEqual(_document_xml(convert.call_args.args[0]), _document_xml(expected))

        with patch('app_material.services.tds_pdf.docx_to_pdf', side_effect=TdsPdfError('转换失败')):
            failed = self.client.get(url, {'format': 'pdf'})
        self.assertEqual(failed.status_code, 503)

    def test_pdf_builder_converts_chinese_grade_docx(self):
        expected = build_tds_docx(self.material, 'range')
        self.assertTrue(expected.startswith(b'PK'))
        with patch('app_material.services.tds_pdf.docx_to_pdf', side_effect=lambda raw: b'%PDF-' + raw[:2]) as convert:
            payload = build_tds_pdf(self.material, 'range')
        self.assertEqual(_document_xml(convert.call_args.args[0]), _document_xml(expected))
        self.assertTrue(payload.startswith(b'%PDF-'))


def _document_xml(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as package:
        return package.read('word/document.xml')


_FAKE_SOFFICE = textwrap.dedent('''\
    import os, sys, time
    from pathlib import Path
    args = sys.argv[1:]
    mode = os.environ.get("TDS_FAKE_SOFFICE", "ok")
    docx = next(item for item in args if item.lower().endswith(".docx"))
    outdir = args[args.index("--outdir") + 1]
    src = Path(docx)
    note = Path(os.environ["TDS_FAKE_SOFFICE_NOTE"])
    note.write_text(str(src.resolve().parent), encoding="utf-8")
    note.with_suffix(".docx").write_bytes(src.read_bytes())
    if mode == "sleep":
        time.sleep(30)
    if mode == "fail":
        sys.exit(1)
    payload = b"%PDF-1.4\\n" if mode == "ok" else b"not-pdf"
    Path(outdir, src.stem + ".pdf").write_bytes(payload)
''')


def _fake_soffice(directory):
    script = directory / 'fake_soffice.py'
    script.write_text(_FAKE_SOFFICE, encoding='utf-8')
    if os.name == 'nt':
        launcher = directory / 'soffice.cmd'
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding='utf-8',
        )
        return str(launcher)
    launcher = directory / 'soffice'
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding='utf-8')
    launcher.chmod(0o755)
    return str(launcher)


class DocxToPdfTests(TestCase):
    def _convert(self, mode):
        with TemporaryDirectory() as tools, TemporaryDirectory() as notes:
            note = Path(notes) / 'where.txt'
            env = {
                **os.environ,
                'TDS_FAKE_SOFFICE': mode,
                'TDS_FAKE_SOFFICE_NOTE': str(note),
            }
            with override_settings(TDS_SOFFICE_PATH=_fake_soffice(Path(tools)), TDS_SOFFICE_TIMEOUT=1):
                with patch.dict(os.environ, env):
                    try:
                        payload = docx_to_pdf(b'PK fake-docx')
                    except TdsPdfError:
                        payload = None
            leftover = note.read_text(encoding='utf-8') if note.exists() else ''
            copied = note.with_suffix('.docx').read_bytes() if note.with_suffix('.docx').exists() else b''
        return payload, leftover, copied

    def test_success_returns_pdf_and_deletes_the_temp_dir(self):
        payload, leftover, copied = self._convert('ok')
        self.assertEqual(payload, b'%PDF-1.4\n')
        self.assertEqual(copied, b'PK fake-docx')
        self.assertTrue(leftover)
        self.assertFalse(Path(leftover).exists())

    def test_failure_and_timeout_leave_no_temp_dir(self):
        payload, leftover, _copied = self._convert('fail')
        self.assertIsNone(payload)
        self.assertFalse(Path(leftover).exists())

        payload, leftover, _copied = self._convert('sleep')
        self.assertIsNone(payload)
        self.assertFalse(Path(leftover).exists())

    def test_missing_program_raises_and_leaves_no_temp_dir(self):
        created = []
        real = __import__('tempfile').TemporaryDirectory

        def tracking(*args, **kwargs):
            work = real(*args, **kwargs)
            created.append(work.name)
            return work

        with override_settings(TDS_SOFFICE_PATH=str(Path('missing-soffice-bin'))):
            with patch('app_material.services.tds_pdf.tempfile.TemporaryDirectory', tracking):
                with self.assertRaises(TdsPdfError):
                    docx_to_pdf(b'PK fake-docx')
        self.assertEqual(len(created), 1)
        self.assertFalse(Path(created[0]).exists())
