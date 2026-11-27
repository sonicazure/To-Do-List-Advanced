"""共享路径与服务配置；导入时不读取密钥、不连接网络。"""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


from product_paths import PRODUCT_ROOT,DATA_ROOT,CONFIG_ROOT
ROOT = DATA_ROOT


SRC_DIR = DATA_ROOT/'inbox'


ADVANCED_DIR = DATA_ROOT/'inbox-custom'


SUPPORTED_FORMATS = {".pdf", ".md", ".txt", ".doc", ".docx", ".epub"}


OUT_DIR = DATA_ROOT/'output/bilingual'


GLOSSARY_FILE = CONFIG_ROOT/'glossary.tsv'


RECORD_FILE = DATA_ROOT/'translation/legacy-records.txt'


MODEL = "deepseek-flash"


BASE_URL = "https://api.deepseek.com"


WORKERS = 4


REQUEST_TIMEOUT = 90


MAX_OUTPUT_TOKENS = 8192


FAILURE_DIR = DATA_ROOT/'translation/legacy-cache/failures'


def load_key():
    if os.environ.get('DEEPSEEK_API_KEY'):
        return
    f = DATA_ROOT/'settings/api_key.txt'
    if not f.exists():
        raise ValueError("找不到“data/settings/api_key.txt”。")
    for line in f.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    if not os.environ.get("DEEPSEEK_API_KEY"):
        raise ValueError("api_key.txt 中没有 DEEPSEEK_API_KEY。")


def load_glossary():
    terms = []
    if GLOSSARY_FILE.exists():
        for line in GLOSSARY_FILE.read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                en, zh = line.split("\t", 1)
                if en.strip() and zh.strip():
                    terms.append((en.strip(), zh.strip()))
    return terms
