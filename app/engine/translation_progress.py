"""逐段持久化：仅复用通过校验的译文，失败记录不作为缓存。"""
import hashlib
import json
import threading
import os
import tempfile
from pathlib import Path

from app_config import APP_DIR
from execution_context import service_profile
from model_settings import active_profile

from product_paths import DATA_ROOT
PROGRESS_DIR = DATA_ROOT/'translation/legacy-cache/progress'

def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def publish_text(path, text):
    """Publish without replacing a previous or manually created document."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.translation-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        from execution_context import cache_path
        receipt = cache_path('published.json')
        if receipt:
            atomic_text(receipt, json.dumps({'sha256':hashlib.sha256(Path(name).read_bytes()).hexdigest()}))
        if os.name == 'nt':
            # Windows rename is atomic and refuses to replace an existing target.
            os.rename(name, path)
        else:
            os.link(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class PartialTranslationError(RuntimeError):
    def __init__(self, path, count):
        self.path = path
        super().__init__(f'{count} 项未完成；已保留译文和原文：{path}；重新运行会复用已完成段落。')


class TranslationProgress:
    def __init__(self, source, scope, terms):
        # 文件内容、范围、术语、服务与规则一起决定缓存身份，避免套用旧译文。
        rules = b''.join((APP_DIR / name).read_bytes() for name in (
            'translation_service.py', 'translation_rules.py', 'url_rules.py'))
        identity = json.dumps([str(source.resolve()), scope, terms, service_profile() or active_profile()],
                              ensure_ascii=False).encode() + source.read_bytes() + rules
        key = hashlib.sha256(identity).hexdigest()
        from execution_context import cache_path
        self.path = cache_path('translations.json') or PROGRESS_DIR / (key + '.json')
        self.lock = threading.Lock()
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
            atomic_text(self.path, json.dumps(self.results, ensure_ascii=False, indent=2))
        return result
