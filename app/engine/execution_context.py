"""One worker process owns one job; UI processes never execute document work."""
import threading
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path


class TaskPaused(RuntimeError):
    pass


class ServiceBlocked(RuntimeError):
    pass


CONTROL_ERRORS = (TaskPaused, ServiceBlocked)
_active = None


class JobContext:
    def __init__(self, directory, should_pause, report, review_identity=None, content_identity=None, service_profile=None,ocr_language='auto'):
        self.directory = Path(directory)
        self.should_pause = should_pause
        self.report = report
        self.blocked = None
        self.lock = threading.Lock()
        self.review_identity = review_identity
        self.content_identity = content_identity
        self.service_profile = service_profile
        self.ocr_language=ocr_language

    def check(self):
        if self.blocked:
            raise ServiceBlocked(self.blocked)
        if self.should_pause():
            raise TaskPaused('已在保存点暂停；已完成结果保留。')


def activate(context):
    global _active
    _active = context


def check():
    if _active:
        _active.check()


def block_service(message):
    if _active:
        _active.blocked = message
        raise ServiceBlocked(message)


def report(stage, **details):
    if _active:
        with _active.lock:
            _active.report(stage, details)


def cache_path(name):
    return _active.directory / name if _active else None


def source_review_identity():
    return _active.review_identity if _active else None


def source_content_identity():
    return _active.content_identity if _active else None


def service_profile():
    return _active.service_profile if _active else None


def ocr_language():
    return _active.ocr_language if _active else 'auto'


def run_tasks(tasks, function, workers):
    """Bound queued work; drain in-flight successes before propagating a stop."""
    remaining = iter(tasks)
    pending = {}
    stopped = None
    exhausted = False
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while pending or not exhausted:
            while not stopped and not exhausted and len(pending) < workers:
                try:
                    check()
                    key, value = next(remaining)
                except StopIteration:
                    exhausted = True
                    break
                except CONTROL_ERRORS as error:
                    stopped = error
                    break
                pending[executor.submit(function, value)] = key
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                key = pending.pop(future)
                try:
                    value = future.result()
                except CONTROL_ERRORS as error:
                    stopped = error
                except Exception as error:
                    yield key, None, error
                else:
                    yield key, value, None
            if stopped:
                exhausted = True
    if stopped:
        raise stopped
    check()
