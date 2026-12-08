"""逐段持久化：仅复用通过校验的译文，失败记录不作为缓存；支持节流批量落盘与先落盘后写收据。"""
import hashlib
import json
import threading
import time
from pathlib import Path

from atomic_io import atomic_write_text, publish_exclusive, sha256_file
from app_config import APP_DIR
from execution_context import service_profile
from model_settings import active_profile
from product_paths import DATA_ROOT

PROGRESS_DIR = DATA_ROOT / 'translation/legacy-cache/progress'


def atomic_text(path, text, *, fsync=True):
    atomic_write_text(path, text, backup=False, fsync=fsync)


def publish_text(path, text):
    """Publish without replacing a previous or manually created document.

    严格先独占落盘，目标文件确认就位后再写入 published.json 收据。
    """
    from execution_context import cache_path
    receipt = cache_path('published.json')
    return publish_exclusive(path, text, receipt_path=receipt)


class PartialTranslationError(RuntimeError):
    def __init__(self, path, count):
        self.path = path
        super().__init__(f'{count} 项未完成；已保留译文和原文：{path}；重新运行会复用已完成段落。')


class TranslationProgress:
    def __init__(self, source, scope, terms, *, flush_every=8, flush_interval=2.5):
        # 文件内容、范围、术语、服务与规则一起决定缓存身份，避免套用旧译文。
        rules = b''.join((APP_DIR / name).read_bytes() for name in (
            'translation_service.py', 'translation_rules.py', 'url_rules.py'))
        source_path = Path(source)
        source_digest = sha256_file(source_path) if source_path.is_file() else str(source_path)
        identity = json.dumps(
            [str(source_path.resolve()), scope, terms, service_profile() or active_profile(), source_digest],
            ensure_ascii=False,
        ).encode() + rules
        key = hashlib.sha256(identity).hexdigest()
        from execution_context import cache_path
        self.path = cache_path('translations.json') or PROGRESS_DIR / (key + '.json')
        self.lock = threading.RLock()
        self._flush_every = max(1, int(flush_every))
        self._flush_interval = max(0.2, float(flush_interval))
        self._dirty = 0
        self._last_flush = time.monotonic()
        self.results = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    self.results = {k: v for k, v in data.items() if isinstance(v, str) and v.strip()}
            except (ValueError, OSError):
                pass
        self.reused = 0

    def translate(self, client, source, terms, translator):
        from execution_context import check
        check()
        key = hashlib.sha256(source.encode()).hexdigest()
        with self.lock:
            if key in self.results:
                self.reused += 1
                return self.results[key]
        result = translator(client, source, terms)
        with self.lock:
            self.results[key] = result
            self._dirty += 1
            if self._dirty >= self._flush_every or (time.monotonic() - self._last_flush) >= self._flush_interval:
                self._write_locked(fsync=False)
        return result

    def flush(self, *, force=True):
        with self.lock:
            if self._dirty > 0 or (force and self.results and not self.path.exists()):
                self._write_locked(fsync=force)

    def _write_locked(self, *, fsync):
        atomic_text(self.path, json.dumps(self.results, ensure_ascii=False, indent=2), fsync=fsync)
        self._dirty = 0
        self._last_flush = time.monotonic()
