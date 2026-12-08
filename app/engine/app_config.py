"""共享路径与服务配置；导入时不读取密钥、不连接网络。"""
from functools import lru_cache
import os
import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

from product_paths import PRODUCT_ROOT, DATA_ROOT, CONFIG_ROOT
ROOT = DATA_ROOT

SRC_DIR = DATA_ROOT / 'inbox'
ADVANCED_DIR = DATA_ROOT / 'inbox-custom'
SUPPORTED_FORMATS = {".pdf", ".md", ".txt", ".doc", ".docx", ".epub"}
OUT_DIR = DATA_ROOT / 'output/bilingual'
GLOSSARY_FILE = CONFIG_ROOT / 'glossary.tsv'
RECORD_FILE = DATA_ROOT / 'translation/legacy-records.txt'
MODEL = "deepseek-flash"
BASE_URL = "https://api.deepseek.com"
WORKERS = 4
REQUEST_TIMEOUT = 90
MAX_OUTPUT_TOKENS = 8192
FAILURE_DIR = DATA_ROOT / 'translation/legacy-cache/failures'


def load_key():
    if os.environ.get('DEEPSEEK_API_KEY'):
        return
    f = DATA_ROOT / 'settings/api_key.txt'
    if not f.exists():
        raise ValueError("找不到“data/settings/api_key.txt”。")
    for line in f.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise ValueError("api_key.txt 中没有 DEEPSEEK_API_KEY。")


def load_glossary(path=None):
    """读取 UTF-8 制表符分隔术语表，跳过空行与 `#` 注释行并按英文术语去重保序。"""
    target = Path(path) if path is not None else GLOSSARY_FILE
    terms = []
    seen = set()
    if target.exists():
        for raw in target.read_text(encoding="utf-8-sig").splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#") or "\t" not in raw:
                continue
            en, zh = raw.split("\t", 1)
            en_clean, zh_clean = en.strip(), zh.strip()
            if not en_clean or not zh_clean:
                continue
            key = en_clean.casefold()
            if key in seen:
                continue
            seen.add(key)
            terms.append((en_clean, zh_clean))
    return terms


class GlossaryMatcher:
    """预编译 O(N) 联合正则术语匹配器（长词优先，线程安全）。"""

    def __init__(self, terms):
        self._terms = list(terms or ())
        self._lookup = {}
        ordered_keys = []
        for en, zh in sorted(self._terms, key=lambda pair: (-len(pair[0]), pair[0].casefold())):
            en_clean = str(en).strip()
            zh_clean = str(zh).strip()
            if not en_clean or not zh_clean:
                continue
            key = en_clean.casefold()
            if key not in self._lookup:
                self._lookup[key] = (en_clean, zh_clean)
                ordered_keys.append(re.escape(key))
        self._pattern = (
            re.compile(r"\b(?:" + "|".join(ordered_keys) + r")\b") if ordered_keys else None
        )

    def match_block(self, text, cap=80):
        if self._pattern is None or not text:
            return []
        hits = []
        seen = set()
        for m in self._pattern.finditer(text.casefold()):
            key = m.group(0)
            if key in seen:
                continue
            seen.add(key)
            pair = self._lookup.get(key)
            if pair is not None:
                hits.append(pair)
                if len(hits) >= cap:
                    break
        return hits


@lru_cache(maxsize=16)
def _cached_glossary_matcher(terms_tuple):
    return GlossaryMatcher(terms_tuple)


def get_glossary_matcher(terms):
    if isinstance(terms, GlossaryMatcher):
        return terms
    normalized = tuple((str(en), str(zh)) for en, zh in (terms or ()))
    return _cached_glossary_matcher(normalized)
