"""把填好的物性表 docx 转成 PDF。

LibreOffice 只能读写文件，所以转换放在函数内部的临时目录里。
字节读进内存之后目录一定删除，调用方拿不到路径。
"""
import logging
import os
import signal
import subprocess
import tempfile
import uuid
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


class TdsPdfError(Exception):
    """转换没有产出合格的 PDF。调用方据此返回 503，Word 导出不受影响。"""


def build_tds_pdf(material, value_mode='range'):
    """先按模板填好 docx，再转换成 PDF。两步用的是同一份字节。"""
    from app_material.views.MaterialTds import build_tds_docx

    return docx_to_pdf(build_tds_docx(material, value_mode))


def docx_to_pdf(docx_bytes):
    """docx 字节进，PDF 字节出。临时目录在返回或抛错前删除。"""
    if not docx_bytes:
        raise TdsPdfError('没有可转换的物性表')
    work = tempfile.TemporaryDirectory(prefix='tds-pdf-')
    proc = None
    try:
        root = Path(work.name)
        docx_path = root / f'{uuid.uuid4().hex}.docx'
        profile = root / 'profile'
        docx_path.write_bytes(docx_bytes)
        command = [
            _soffice_path(),
            '--headless',
            '--nologo',
            '--nofirststartwizard',
            '--norestore',
            f'-env:UserInstallation={profile.resolve().as_uri()}',
            '--convert-to', 'pdf',
            '--outdir', str(root),
            str(docx_path),
        ]
        try:
            proc = subprocess.Popen(command, **_popen_kwargs(root))
        except OSError as exc:
            raise TdsPdfError('未找到 LibreOffice，无法导出 PDF') from exc
        try:
            proc.communicate(timeout=_timeout())
        except subprocess.TimeoutExpired:
            _stop(proc)
            raise TdsPdfError('物性表 PDF 转换超时')
        pdf_path = docx_path.with_suffix('.pdf')
        if proc.returncode != 0 or not pdf_path.is_file():
            raise TdsPdfError('物性表 PDF 转换失败')
        payload = pdf_path.read_bytes()
        if not payload.startswith(b'%PDF-'):
            raise TdsPdfError('物性表 PDF 转换失败')
        return payload
    finally:
        if proc is not None and proc.poll() is None:
            _stop(proc)
        _remove(work)


def _soffice_path():
    return getattr(settings, 'TDS_SOFFICE_PATH', None) or 'soffice'


def _timeout():
    try:
        return int(getattr(settings, 'TDS_SOFFICE_TIMEOUT', 60))
    except (TypeError, ValueError):
        return 60


def _popen_kwargs(root):
    kwargs = {
        'stdout': subprocess.DEVNULL,
        'stderr': subprocess.DEVNULL,
        'cwd': str(root),
    }
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs['start_new_session'] = True
    return kwargs


def _stop(proc):
    """结束 soffice 以及它拉起的子进程，否则临时文件删不掉。"""
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(
            ['taskkill', '/F', '/T', '/PID', str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _remove(work):
    """多试几次。Windows 上进程刚退出时目录可能仍被占用。"""
    import time
    for attempt in range(5):
        try:
            work.cleanup()
            return
        except Exception:
            if attempt == 4:
                logger.warning('物性表 PDF 临时目录未能删除: %s', work.name, exc_info=True)
                return
            time.sleep(0.2)
