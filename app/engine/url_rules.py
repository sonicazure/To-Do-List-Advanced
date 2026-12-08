"""PDF 排版网址：限定域名/路径模式，有界重复杜绝 ReDoS 灾难性回溯，不吞掉相邻正文。"""
import re

TLD = r'(?:com|org|net|edu|gov|ac|co|uk|pe|fr|de|cn|info|io|ar|br|za|au|ca|us|eu)'
HOST = (
    rf'(?:[A-Za-z0-9-]{{1,63}}\s*\.(?!\s+(?:www\b|https?\b))\s*){{1,8}}'
    rf'{TLD}(?:\s*\.\s*{TLD}){{0,2}}(?![A-Za-z0-9_-])'
)
PART = r'[A-Za-z0-9_%~+@=&?#:.-]{1,120}'
PATH = rf'(?:\s*/\s*{PART}){{0,16}}'
URL_RE = re.compile(rf'(?<![\w])(?:https?\s*:\s*/\s*/\s*)?{HOST}{PATH}', re.I)
TAIL_RE = re.compile(rf'^\s*(?:\.\s*{HOST}|{TLD}(?=\s*/)){PATH}[)）\].,。]*\s*$', re.I)
EXPLICIT_URL_RE = re.compile(r'(?:https?://|ftp://|mailto:|www\.)[^\s<>"\x27]+', re.I)
DOI_RE = re.compile(r'(?i)(?:(?:doi)\s*:\s*)*10\.\d{4,9}/[^\s<>]+')
PATH_LINE_RE = re.compile(rf'(?:/{PART}){{1,16}}[)）\].,。]*')

_ZERO_WIDTH_RE = re.compile(r'[\u200b\ufeff]')
_WHITESPACE_RE = re.compile(r'\s+')
_TAIL_PREFIX_RE = re.compile(r'(?:https?\s*:\s*/\s*/|www\s*\.)[^\n]*$', re.I)
_PREFIX_ONLY_RE = re.compile(r'https?://|www\.', re.I)
_HOST_START_RE = re.compile(HOST, re.I)
_HAS_PATH_PREFIX_RE = re.compile(r'(?:https?://|www\.)[^/]+/', re.I)
_SPLIT_EXT_RE = re.compile(r'^[a-z0-9]{2,6}(?=[/?])', re.I)
_DOT_START_RE = re.compile(r'^\s*\.')
_HYPHEN_CONT_RE = re.compile(r'^\s*-\s*[a-z0-9]')


def normalize_urls(text):
    # PDF/EPUB publishers insert zero-width breaks inside otherwise normal URLs.
    text = _ZERO_WIDTH_RE.sub('', text or '')
    return URL_RE.sub(lambda m: _WHITESPACE_RE.sub('', m[0]), text)


def prose_without_urls(text):
    text = normalize_urls(text)
    if TAIL_RE.fullmatch(text):
        return ''
    return DOI_RE.sub('', EXPLICIT_URL_RE.sub('', URL_RE.sub('', text)))


def join_url_rows(pages):
    """输入须已排好阅读顺序；只在同页同栏接续有明确网址前缀的行。"""
    result = []
    for rows in pages:
        out = []
        for source in rows:
            r = dict(source)
            if out:
                prev = out[-1]
                # 网址到行尾，下一行显式为域名或连字符路径续行。
                tail = _TAIL_PREFIX_RE.search(prev['t'])
                url = normalize_urls(tail[0]).strip() if tail else ''
                prefix_only = bool(_PREFIX_ONLY_RE.fullmatch(url))
                split_extension = bool(
                    url.endswith('.')
                    and EXPLICIT_URL_RE.fullmatch(url)
                    and _HAS_PATH_PREFIX_RE.match(url)
                    and _SPLIT_EXT_RE.match(r['t'].lstrip())
                )
                norm_row = normalize_urls(r['t'])
                continuation = bool(
                    (prefix_only and _HOST_START_RE.match(norm_row))
                    or split_extension
                    or _DOT_START_RE.match(r['t'])
                    or TAIL_RE.fullmatch(r['t'])
                    or _HYPHEN_CONT_RE.match(r['t'])
                    or PATH_LINE_RE.fullmatch(norm_row.strip())
                )
                close = 0 <= r['y'] - prev.get('url_end_y', prev['y']) <= max(35, prev['s'] * 3)
                same_flow = prev.get('p') == r.get('p') and prev.get('column') == r.get('column')
                if tail and continuation and close and same_flow:
                    prev['t'] = normalize_urls(prev['t'].rstrip() + r['t'].lstrip())
                    prev['url_end_y'] = r['y']
                    continue
            r['t'] = normalize_urls(r['t'])
            out.append(r)
        result.append(out)
    return result
