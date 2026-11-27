"""PDF 排版网址：限定域名/路径模式，不吞掉相邻正文。"""
import re

TLD = r'(?:com|org|net|edu|gov|ac|co|uk|pe|fr|de|cn|info|io|ar|br|za|au|ca|us|eu)'
HOST = rf'(?:[A-Za-z0-9-]+\s*\.(?!\s+(?:www\b|https?\b))\s*)+{TLD}(?:\s*\.\s*{TLD})*(?![A-Za-z0-9_-])'
PART = r'[A-Za-z0-9_%~+@=&?#:]+(?:[.-][A-Za-z0-9_%~+@=&?#:]+)*'
PATH = rf'(?:\s*/\s*{PART}(?:\s*-\s*{PART})*)*'
URL_RE = re.compile(rf'(?<![\w])(?:https?\s*:\s*/\s*/\s*)?{HOST}{PATH}', re.I)
TAIL_RE = re.compile(rf'^\s*(?:\.\s*{HOST}|{TLD}(?=\s*/)){PATH}[)）\].,。]*\s*$', re.I)
EXPLICIT_URL_RE=re.compile(r'(?:https?://|ftp://|mailto:|www\.)[^\s<>"\x27]+',re.I)
DOI_RE=re.compile(r'(?i)(?:(?:doi)\s*:\s*)*10\.\d{4,9}/[^\s<>]+')
PATH_LINE_RE = re.compile(rf'(?:/{PART})+[)）\].,。]*')


def normalize_urls(text):
    # PDF/EPUB publishers insert zero-width breaks inside otherwise normal URLs.
    text=re.sub(r'[\u200b\ufeff]','',text)
    def compact(m):
        return re.sub(r'\s+', '', m[0])
    return URL_RE.sub(compact, text)


def prose_without_urls(text):
    text=normalize_urls(text)
    if TAIL_RE.fullmatch(text):
        return ''
    return DOI_RE.sub('',EXPLICIT_URL_RE.sub('',URL_RE.sub('', text)))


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
                tail = re.search(r'(?:https?\s*:\s*/\s*/|www\s*\.)[^\n]*$', prev['t'], re.I)
                url=normalize_urls(tail[0]).strip() if tail else ''
                prefix_only=re.fullmatch(r'https?://|www\.',url,re.I)
                split_extension=(url.endswith('.') and EXPLICIT_URL_RE.fullmatch(url) and
                                 re.match(r'(?:https?://|www\.)[^/]+/',url,re.I) and
                                 re.match(r'^[a-z0-9]{2,6}(?=[/?])',r['t'].lstrip(),re.I))
                continuation = bool(prefix_only and re.match(HOST, normalize_urls(r['t']), re.I)
                                    or split_extension
                                    or re.match(r'^\s*\.', r['t']) or TAIL_RE.fullmatch(r['t'])
                                    or re.match(r'^\s*-\s*[a-z0-9]', r['t'])
                                    or PATH_LINE_RE.fullmatch(normalize_urls(r['t']).strip()))
                close = 0 <= r['y']-prev.get('url_end_y', prev['y']) <= max(35, prev['s']*3)
                same_flow = prev.get('p') == r.get('p') and prev.get('column') == r.get('column')
                if tail and continuation and close and same_flow:
                    prev['t'] = normalize_urls(prev['t'].rstrip() + r['t'].lstrip())
                    prev['url_end_y'] = r['y']
                    continue
            r['t'] = normalize_urls(r['t'])
            out.append(r)
        result.append(out)
    return result
