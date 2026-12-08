"""One worker process owns one job; UI processes never execute document work.

升级特性：
1. 使用 ContextVar + RLock 替代裸全局变量，支持多上下文测试隔离并在线程池子线程中显式传播；
2. 内置暂停轮询节流（默认 300ms 缓存），避免高频查询 SQLite；
3. 内置跨线程连续失败自动熔断器；
4. run_tasks 支持 250ms 超时响应暂停/熔断，同时保留原版 drain 正在飞行中已完成结果的语义。
"""
import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from pathlib import Path


class TaskPaused(RuntimeError):
    pass


class ServiceBlocked(RuntimeError):
    pass


CONTROL_ERRORS = (TaskPaused, ServiceBlocked)
_ACTIVE_CTX: contextvars.ContextVar = contextvars.ContextVar('todo_translator_active_context', default=None)


class JobContext:
    def __init__(
        self,
        directory,
        should_pause,
        report,
        review_identity=None,
        content_identity=None,
        service_profile=None,
        ocr_language='auto',
        *,
        pause_check_interval=0.30,
        circuit_breaker_threshold=8,
    ):
        self.directory = Path(directory) if directory is not None else None
        self.should_pause = should_pause
        self.report = report
        self.blocked = None
        self.lock = threading.RLock()
        self.review_identity = review_identity
        self.content_identity = content_identity
        self.service_profile = service_profile
        self.ocr_language = ocr_language
        self.pause_check_interval = max(0.0, float(pause_check_interval))
        self.circuit_breaker_threshold = max(1, int(circuit_breaker_threshold))
        self._consecutive_failures = 0
        self._last_pause_poll = 0.0
        self._cached_paused = False

    def check(self, *, force_pause_poll=False):
        with self.lock:
            if self.blocked:
                raise ServiceBlocked(self.blocked)
            now = time.monotonic()
            need_poll = (
                self.should_pause is not None
                and (
                    force_pause_poll
                    or not self._last_pause_poll
                    or (now - self._last_pause_poll) >= self.pause_check_interval
                )
            )
        if need_poll and self.should_pause is not None:
            paused = bool(self.should_pause())
            with self.lock:
                self._cached_paused = paused
                self._last_pause_poll = time.monotonic()
        with self.lock:
            if self.blocked:
                raise ServiceBlocked(self.blocked)
            if self._cached_paused:
                raise TaskPaused('已在保存点暂停；已完成结果保留。')

    def block_service(self, message):
        with self.lock:
            if not self.blocked:
                self.blocked = message or '翻译服务暂时不可用。'

    def record_success(self):
        with self.lock:
            self._consecutive_failures = 0

    def record_transient_failure(self, reason=''):
        with self.lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.circuit_breaker_threshold and not self.blocked:
                detail = f'：{reason}' if reason else ''
                self.blocked = f'翻译服务连续失败 {self._consecutive_failures} 次，已自动熔断保护{detail}'


def activate(context):
    _ACTIVE_CTX.set(context)


@contextmanager
def activate_context(context):
    token = _ACTIVE_CTX.set(context)
    try:
        yield context
    finally:
        _ACTIVE_CTX.reset(token)


def current_context():
    return _ACTIVE_CTX.get()


def check(*, force=False):
    active = _ACTIVE_CTX.get()
    if active is not None:
        active.check(force_pause_poll=force)


def block_service(message):
    active = _ACTIVE_CTX.get()
    if active is not None:
        active.block_service(message)
        raise ServiceBlocked(active.blocked)


def record_success():
    active = _ACTIVE_CTX.get()
    if active is not None:
        active.record_success()


def record_transient_failure(reason=''):
    active = _ACTIVE_CTX.get()
    if active is not None:
        active.record_transient_failure(reason)


def report(stage, **details):
    active = _ACTIVE_CTX.get()
    if active is not None and active.report is not None:
        with active.lock:
            active.report(stage, details)


def cache_path(name):
    active = _ACTIVE_CTX.get()
    return active.directory / name if (active is not None and active.directory is not None) else None


def source_review_identity():
    active = _ACTIVE_CTX.get()
    return active.review_identity if active is not None else None


def source_content_identity():
    active = _ACTIVE_CTX.get()
    return active.content_identity if active is not None else None


def service_profile():
    active = _ACTIVE_CTX.get()
    return active.service_profile if active is not None else None


def ocr_language():
    active = _ACTIVE_CTX.get()
    return active.ocr_language if active is not None else 'auto'


def run_tasks(tasks, function, workers):
    """Bound queued work; respond swiftly to stop signals while draining in-flight successes."""
    active = _ACTIVE_CTX.get()
    remaining = iter(tasks)
    pending = {}
    stopped = None
    exhausted = False

    def _run_with_context(value):
        with activate_context(active):
            check()
            return function(value)

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as executor:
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
                pending[executor.submit(_run_with_context, value)] = key
            if not pending:
                break
            done, _ = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
            if not done:
                if not stopped:
                    try:
                        check()
                    except CONTROL_ERRORS as error:
                        stopped = error
                        exhausted = True
                continue
            for future in done:
                key = pending.pop(future)
                try:
                    value = future.result()
                except CONTROL_ERRORS as error:
                    if stopped is None:
                        stopped = error
                except Exception as error:
                    yield key, None, error
                else:
                    yield key, value, None
            if stopped:
                exhausted = True
    if stopped:
        raise stopped
    check(force=True)
