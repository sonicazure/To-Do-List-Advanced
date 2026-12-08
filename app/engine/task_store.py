"""Persistent task records and version-safe output reservations (SQLite WAL + 事务外源快照)."""
import hashlib
import json
import os
import sqlite3
import shutil
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from atomic_io import sha256_file
from app_config import APP_DIR, ROOT, SUPPORTED_FORMATS, MODEL, BASE_URL
from output_files import make_output_path, document_metadata
from selection import parse_selection, compact_selection
from model_settings import active_profile, active_profile_optional
from document_policy import final_format

RUNTIME = ROOT / 'translation'
TERMINAL = {'complete', 'partial', 'failed', 'paused', 'blocked'}


def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def desktop_directory():
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                return Path(os.path.expandvars(winreg.QueryValueEx(key, 'Desktop')[0]))
        except OSError:
            pass
    return Path.home() / 'Desktop'


def rules_fingerprint():
    digest = hashlib.sha256()
    for path in sorted(APP_DIR.glob('*.py')):
        if not path.name.startswith('test_'):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    digest.update(json.dumps([MODEL, BASE_URL]).encode())
    return digest.hexdigest()


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junc = getattr(path, 'is_junction', None)
    return bool(is_junc()) if callable(is_junc) else False


class Tasks:
    def __init__(self, directory=None):
        self.root = Path(directory or RUNTIME).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / 'tasks.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('''CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, identity TEXT NOT NULL, status TEXT NOT NULL,
                source TEXT NOT NULL, output TEXT NOT NULL UNIQUE, spec TEXT NOT NULL,
                stage TEXT NOT NULL, details TEXT NOT NULL, error TEXT NOT NULL,
                pause INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS task_identity ON tasks(identity)')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=5000')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def decode(row):
        if row is None:
            return None
        result = dict(row)
        for field in ('spec', 'details'):
            try:
                result[field] = json.loads(result[field])
            except (TypeError, ValueError):
                result[field] = {}
        return result

    def get(self, task_id):
        with self.connect() as db:
            return self.decode(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())

    def is_paused(self, task_id):
        with self.connect() as db:
            row = db.execute('SELECT pause FROM tasks WHERE id=?', (task_id,)).fetchone()
            return bool(row['pause']) if row is not None else True

    def list(self):
        with self.connect() as db:
            return [self.decode(row) for row in db.execute('SELECT * FROM tasks ORDER BY created DESC, rowid DESC')]

    def directory(self, task_id):
        return self.root / 'tasks' / task_id

    def submit(self, source, *, mode='translate', selection='all', output_dir=None,
               language='auto', repair=False, terms=None, force=False, ocr_repair=True,
               cleanup_success=True, output_format=None):
        source = Path(source).expanduser().resolve()
        output_format = final_format(output_format, mode)
        if mode == 'archive' and output_format != 'original':
            raise ValueError('原文提取模式不能同时生成中文定稿。')
        if output_format == 'original' and source.suffix.lower() == '.pdf':
            mode = 'archive'
        if source.suffix.lower() not in SUPPORTED_FORMATS or not source.is_file():
            raise ValueError('不支持的文件格式。支持 PDF、MD、TXT、DOC、DOCX、EPUB。')
        if mode not in ('translate', 'archive') or language not in ('auto', 'zh', 'en', 'other'):
            raise ValueError('无效的处理模式或语言。')
        if mode == 'archive' and source.suffix.lower() != '.pdf':
            raise ValueError('原文归档仅支持 PDF。')
        if repair and (mode != 'archive' or language not in ('en', 'other')):
            raise ValueError('归档 AI 修复可在英文或其他外文模式开启。')
        output_dir = Path(output_dir or desktop_directory()).expanduser().resolve()
        if not output_dir.is_dir():
            raise ValueError('保存文件夹不存在，请选择现有文件夹。')

        selection_str = (selection or 'all').strip()
        # Checking existence is cheap; a write probe is performed by the worker.
        before = source.stat()
        selected, label, description = None, '', ''
        suffix = source.suffix.lower()
        metadata = None
        if suffix == '.pdf':
            import pymupdf
            with pymupdf.open(source) as document:
                if document.needs_pass:
                    raise ValueError('PDF 已加密，请先解密。')
                if not len(document):
                    raise ValueError('PDF 没有页面。')
                total = len(document)
                if output_format != 'original':
                    try:
                        metadata = document_metadata(source, pdf_doc=document)
                    except TypeError:
                        metadata = document_metadata(source)
            if selection_str.lower() not in ('all', '全部', '') or mode == 'archive':
                selected = parse_selection(selection_str or 'all', total)
                scope = compact_selection(selected)
                label, description = 'pages-' + scope.replace(',', '_'), 'PDF 文件页序 ' + scope
                if mode == 'translate' and len(selected) == total:
                    label = ''
        elif suffix == '.epub' and selection_str.lower() not in ('all', '全部', ''):
            from document_readers import read_epub_chapters
            chapters = read_epub_chapters(source)
            selected = parse_selection(selection_str, len(chapters))
            scope = compact_selection(selected)
            label = 'chapters-' + scope.replace(',', '_')
            description = 'EPUB 章节编号 ' + scope + '（' + '；'.join(chapters[i].title for i in selected) + '）'
            if len(selected) == len(chapters):
                label = ''
            if output_format != 'original':
                metadata = document_metadata(source)
        elif selection_str.lower() not in ('all', '全部', ''):
            raise ValueError('指定范围仅支持 PDF 页码和 EPUB 章节。')
        else:
            if output_format != 'original':
                metadata = document_metadata(source)

        source_hash = sha256_file(source)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('原文件在读取时发生变化，请等待保存完成后重试。')

        needs_online_model = (mode == 'translate' and output_format != 'original') or bool(repair)
        profile = active_profile() if needs_online_model else active_profile_optional()
        spec = dict(
            mode=mode,
            final_format=output_format,
            selected=selected,
            label=label,
            description=description,
            language=language,
            repair=bool(repair),
            terms=terms or [],
            source_hash=source_hash,
            rules=rules_fingerprint(),
            model=profile['model'],
            service=profile,
            ocr_repair=bool(ocr_repair) if mode == 'translate' and output_format != 'original' else False,
            cleanup_success=bool(cleanup_success),
        )
        identity = hashlib.sha256(json.dumps(
            [str(source), str(output_dir), spec], sort_keys=True, ensure_ascii=False
        ).encode()).hexdigest()

        # 先无锁快速去重，避免对重复提交的大文件做无用磁盘拷贝
        with self.connect() as db:
            existing = db.execute('SELECT * FROM tasks WHERE identity=? ORDER BY rowid DESC LIMIT 1', (identity,)).fetchone()
            if existing and (not force or existing['status'] in ('queued', 'running')):
                return self.decode(existing), False

        # 在事务外流式拷贝源文件快照，不持 SQLite 写锁做大 I/O；异常时自动清理孤儿目录
        task_id = uuid.uuid4().hex
        directory = self.directory(task_id)
        snap_dir = directory / 'source'
        snap_name = source.name
        if len((str(snap_dir / snap_name)).encode('utf-16-le')) // 2 > 240:
            from output_files import _short, _utf16_units
            max_stem = max(16, 240 - _utf16_units(str(snap_dir)) - 1 - _utf16_units(source.suffix))
            snap_name = _short(source.stem, max_stem) + source.suffix
        snapshot = snap_dir / snap_name
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        created_dir = True
        try:
            shutil.copy2(source, snapshot)
            spec['snapshot'] = str(snapshot)
            spec['review_identity'] = hashlib.sha256(
                f'{source}:{before.st_size}:{before.st_mtime_ns}'.encode()
            ).hexdigest()

            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                previous = db.execute('SELECT * FROM tasks WHERE identity=? ORDER BY rowid DESC LIMIT 1', (identity,)).fetchone()
                if previous and (not force or previous['status'] in ('queued', 'running')):
                    shutil.rmtree(directory, ignore_errors=True)
                    created_dir = False
                    return self.decode(previous), False
                target = make_output_path(source, output_dir, label,
                                          kind=output_format, metadata=metadata)
                base, version = target, 1
                while (target.exists() or target.with_name(target.stem + '-未完成.md').exists()
                       or db.execute('SELECT 1 FROM tasks WHERE output=?', (str(target),)).fetchone()):
                    version += 1
                    target = base.with_name(f'{base.stem}-v{version}{base.suffix}')
                now = stamp()
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,0,?,?)',
                           (task_id, identity, 'queued', str(source), str(target),
                            json.dumps(spec, ensure_ascii=False), 'queued', '{}', '', now, now))
            created_dir = False
        finally:
            if created_dir and directory.exists():
                shutil.rmtree(directory, ignore_errors=True)
        return self.get(task_id), True

    def update(self, task_id, *, status=None, stage=None, details=None, error=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self.decode(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())
            if row is None:
                raise ValueError('任务不存在。')
            payload = row['details']
            payload.update(details or {})
            if details and details.get('warning'):
                payload['warnings'] = list(dict.fromkeys(payload.get('warnings', []) + [details['warning']]))
            db.execute('UPDATE tasks SET status=?,stage=?,details=?,error=?,updated=? WHERE id=?',
                       (status or row['status'], stage or row['stage'], json.dumps(payload, ensure_ascii=False),
                        row['error'] if error is None else error, stamp(), task_id))

    def pause(self, task_id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET pause=1,status=CASE WHEN status='queued' THEN 'paused' ELSE status END,updated=? WHERE id=? AND status IN ('queued','running')", (stamp(), task_id))

    def resume(self, task_id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET pause=0,status='queued',error='',updated=? WHERE id=? AND status IN ('partial','failed','paused','blocked')", (stamp(), task_id))

    def delete_record(self, task_id):
        # Keep every source snapshot, progress file and published document.
        # Only idle records can leave the list; a worker may still own a running one.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM tasks WHERE id=?', (task_id,)).fetchone()
            if row is None:
                raise ValueError('任务记录不存在。')
            if row['status'] in ('queued', 'running'):
                raise ValueError('请先暂停任务，等待保存完成后再删除记录。')
            db.execute('DELETE FROM tasks WHERE id=?', (task_id,))

    def cleanup_completed(self, task_id):
        row = self.get(task_id)
        if not row or row['status'] != 'complete' or not row['spec'].get('cleanup_success', False):
            return False
        # Never touch the output or a spec-provided path. Only a validated,
        # generated UUID directory directly below this runtime's tasks folder.
        if len(task_id) != 32 or any(c not in '0123456789abcdef' for c in task_id):
            self.update(task_id, details={'cleanup': 'retained', 'cleanup_note': '任务目录标识异常，已保留数据。'})
            return False
        task_root = self.root / 'tasks'
        base = task_root.resolve()
        directory = self.directory(task_id)
        if (_is_link_or_junction(task_root) or _is_link_or_junction(directory)
                or base.parent != self.root.resolve() or directory.resolve().parent != base):
            self.update(task_id, details={'cleanup': 'retained', 'cleanup_note': '任务目录超出数据范围，已保留数据。'})
            return False
        output = Path(row['output'])
        if not output.is_file() or output.resolve().is_relative_to(directory.resolve()):
            self.update(task_id, details={'cleanup': 'retained', 'cleanup_note': '输出文件缺失或位于任务目录，已保留任务数据。'})
            return False
        try:
            if directory.exists():
                shutil.rmtree(directory)
        except OSError:
            self.update(task_id, details={'cleanup': 'pending', 'cleanup_note': '任务已完成；文件仍被占用，稍后重试清理。'})
            return False
        self.update(task_id, details={'cleanup': 'done', 'cleanup_note': '成功任务的源快照、缓存和日志已清理。'})
        return True

    def next(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM tasks WHERE status='queued' AND pause=0 ORDER BY rowid LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE tasks SET status='running',updated=? WHERE id=?", (stamp(), row['id']))
            return self.decode(row)

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE tasks SET status='paused',pause=1,error='上次运行中断，已保留进度；点击继续。',updated=? WHERE status='running'", (stamp(),))

    def block_queue(self, message, profile=None):
        with self.connect() as db:
            query = "UPDATE tasks SET status='blocked',error=?,updated=? WHERE status='queued' AND ((json_extract(spec,'$.mode')='translate' AND COALESCE(json_extract(spec,'$.final_format'),'bilingual')!='original') OR json_extract(spec,'$.repair')=1)"
            parameters = [message, stamp()]
            if profile:
                query += " AND ((json_extract(spec,'$.service.provider')=? AND json_extract(spec,'$.service.base_url')=? AND json_extract(spec,'$.service.model')=?) OR (json_extract(spec,'$.service') IS NULL AND ?='deepseek' AND json_extract(spec,'$.model')=?))"
                parameters += [profile['provider'], profile['base_url'], profile['model'], profile['provider'], profile['model']]
            db.execute(query, parameters)
