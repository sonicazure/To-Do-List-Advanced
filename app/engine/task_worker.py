"""Detached worker with OS locks. Closing a frontend does not kill a task."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from atomic_io import sha256_file
from execution_context import JobContext, activate_context, TaskPaused, ServiceBlocked
from task_store import Tasks, rules_fingerprint
from translation_progress import PartialTranslationError, atomic_text
from model_settings import default_profile

from product_paths import CONFIG_ROOT
COMPATIBILITY = CONFIG_ROOT / 'rule-compatibility.json'


def compatible_rules(spec, current):
    if spec['rules'] == current:
        return True
    # Only a documented, exact source revision may reuse a previous task.
    # Older jobs keep DeepSeek and their existing OCR choice when resumed.
    try:
        ledger = json.loads(COMPATIBILITY.read_text(encoding='utf-8'))
        return isinstance(ledger, dict) and ledger.get(spec['rules']) == current
    except (OSError, ValueError):
        return False


class _LockedStream:
    """线程安全的文件流包装器，避免多线程 print 写入 worker.log 时交错。"""

    def __init__(self, stream):
        self._stream = stream
        self._lock = threading.Lock()

    def write(self, data):
        with self._lock:
            return self._stream.write(data)

    def flush(self):
        with self._lock:
            return self._stream.flush()

    def isatty(self):
        return False


class ProcessLock:
    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def acquire(self, timeout=0):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open('a+b')
        if not stream.tell():
            stream.write(b'0')
            stream.flush()
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.stream = stream
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    try:
                        stream.close()
                    except OSError:
                        pass
                    return False
                time.sleep(.05)

    def release(self):
        stream = self.stream
        if not stream:
            return
        self.stream = None
        try:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def __enter__(self):
        if not self.acquire(10):
            raise RuntimeError('任务管理器繁忙，请稍后再试。')
        return self

    def __exit__(self, *_):
        self.release()


def worker_running(tasks):
    lock = ProcessLock(tasks.root / 'worker.lock')
    if lock.acquire():
        lock.release()
        return False
    return True


def start_worker(tasks):
    with ProcessLock(tasks.root / 'dispatch.lock'):
        if worker_running(tasks):
            return
        args = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--runtime', str(tasks.root)]
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
        options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, close_fds=True, env=environment)
        if os.name == 'nt':
            background = Path(sys.executable).with_name('pythonw.exe')
            if background.is_file():
                args[0] = str(background)
            options['creationflags'] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            options['startupinfo'] = startup
        else:
            options['start_new_session'] = True
        subprocess.Popen(args, **options)


def _already_published(receipt, target):
    if not receipt.exists() or not target.is_file():
        return False
    try:
        record = json.loads(receipt.read_text(encoding='utf-8'))
        return isinstance(record, dict) and sha256_file(target) == record.get('sha256')
    except (OSError, ValueError):
        return False


def _close_client(client):
    if client is None:
        return
    closer = getattr(client, 'close', None)
    if callable(closer):
        try:
            closer()
        except Exception:
            pass


def execute(tasks, row, *, cleanup=True):
    task_id, spec = row['id'], row['spec']
    directory = tasks.directory(task_id)
    target = Path(row['output'])
    receipt = directory / 'published.json'
    context = JobContext(
        directory,
        lambda: tasks.is_paused(task_id),
        lambda stage, details: tasks.update(task_id, stage=stage, details=details),
        review_identity=spec.get('review_identity'),
        content_identity=spec['source_hash'],
        service_profile=spec.get('service') or dict(default_profile(), model=spec.get('model', 'deepseek-flash')),
        ocr_language='latin' if spec.get('language') == 'other' else 'auto',
    )
    client = None
    with activate_context(context):
        try:
            if _already_published(receipt, target):
                tasks.update(task_id, status='complete', stage='complete', error='')
                return
            if not compatible_rules(spec, rules_fingerprint()):
                raise ValueError('程序规则已更新。此任务保留原进度，请选择“新版本重做”以应用新规则。')
            snapshot = Path(spec['snapshot'])
            if not snapshot.is_file() or sha256_file(snapshot) != spec['source_hash']:
                raise ValueError('任务源文件快照校验失败，请重新添加原文件。')
            if target.exists():
                raise FileExistsError('预定输出位置已有文件，已保护该文件；请使用“新版本重做”。')
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(prefix='.translation-check-', dir=target.parent)
            os.close(fd)
            Path(probe).unlink(missing_ok=True)
            tasks.update(task_id, stage='prepare', error='')
            if spec['mode'] == 'archive':
                from ocr_archive import archive_pdf
                result = archive_pdf(
                    snapshot, spec['selected'], language=spec['language'],
                    repair_english=spec['repair'], target_path=target,
                )
            else:
                from translate import process_document
                from translation_service import make_client
                chapters = None
                if snapshot.suffix.lower() == '.epub' and spec['selected'] is not None:
                    from document_readers import read_epub_chapters
                    all_chapters = read_epub_chapters(snapshot)
                    chapters = [all_chapters[i] for i in spec['selected']]
                output_format = spec.get('final_format', 'bilingual')
                client = make_client() if output_format != 'original' else None
                result = process_document(
                    snapshot, client, spec['terms'],
                    page_indices=spec['selected'] if snapshot.suffix.lower() == '.pdf' else None,
                    chapters=chapters, range_label=spec['label'], range_description=spec['description'],
                    target_path=target, ocr_repair=spec.get('ocr_repair', True), output_format=output_format,
                )
            if not _already_published(receipt, Path(result)):
                atomic_text(receipt, json.dumps({'sha256': sha256_file(result)}, ensure_ascii=False))
            tasks.update(task_id, status='complete', stage='complete', details={'result': str(result)}, error='')
        except TaskPaused as error:
            tasks.update(task_id, status='paused', error=str(error))
        except ServiceBlocked as error:
            tasks.update(task_id, status='blocked', error=str(error))
            tasks.block_queue(str(error), profile=context.service_profile)
        except PartialTranslationError as error:
            tasks.update(task_id, status='partial', details={'result': str(error.path)}, error=str(error))
        except Exception as error:
            # Do not persist SDK exception bodies or credentials in process logs.
            message = str(error) if isinstance(error, (ValueError, OSError, RuntimeError)) else type(error).__name__
            tasks.update(task_id, status='failed', error=message)
        finally:
            _close_client(client)
    if cleanup:
        tasks.cleanup_completed(task_id)


def run(tasks, idle_seconds=10):
    lock = ProcessLock(tasks.root / 'worker.lock')
    if not lock.acquire():
        return
    try:
        tasks.recover()
        idle_since = time.monotonic()
        while True:
            row = tasks.next()
            if row:
                log_path = tasks.directory(row['id']) / 'worker.log'
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open('a', encoding='utf-8') as log:
                    locked = _LockedStream(log)
                    with contextlib.redirect_stdout(locked), contextlib.redirect_stderr(locked):
                        execute(tasks, row, cleanup=False)
                tasks.cleanup_completed(row['id'])
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since >= idle_seconds:
                # Submit/start and shutdown share this gate: no queued job is stranded.
                with ProcessLock(tasks.root / 'dispatch.lock'):
                    if any(r['status'] == 'queued' for r in tasks.list()):
                        continue
                    lock.release()
                    return
            else:
                for completed in tasks.list():
                    if completed['status'] == 'complete' and completed['details'].get('cleanup') == 'pending':
                        tasks.cleanup_completed(completed['id'])
                time.sleep(.3)
    finally:
        lock.release()


if __name__ == '__main__':
    from windows_background import install
    install()
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', required=True)
    options = parser.parse_args()
    run(Tasks(options.runtime))
