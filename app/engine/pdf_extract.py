"""PDF 文字读取、质量检查与本地 OCR；返回带坐标和页码的行。"""
import re
import hashlib
import json
import threading
import time
from pathlib import Path
from statistics import median
from collections import Counter
from atomic_io import sha256_file
from app_config import APP_DIR
from execution_context import check, report
from translation_progress import atomic_text
from pdf_structure import normalize_marker

def _rec(t, x, y, s, p, ph):
    return {"t": t, "x": x, "y": y, "s": s, "p": p, "ph": ph}


_OCR_LOCK = threading.RLock()
_OCR_FULL = None
_OCR_LATIN = None
from product_paths import RESOURCES,DATA_ROOT
LATIN_MODEL=RESOURCES/'ocr/latin_PP-OCRv3_rec_mobile.onnx'
LATIN_MODEL_SHA256='e9d7a33667e8aaa702862975186adf2012e3f390cc0f9422865957125f8071cf'


def _ocr_full(language='auto'):
    """全文 OCR 专用：双通道检测融合（两种缩放策略漏检的行互补）+ 间隙补扫实例。"""
    global _OCR_FULL, _OCR_LATIN
    with _OCR_LOCK:
        if language == 'latin':
            if _OCR_LATIN is None:
                from rapidocr_onnxruntime import RapidOCR
                if not LATIN_MODEL.is_file() or sha256_file(LATIN_MODEL) != LATIN_MODEL_SHA256:
                    raise ValueError('其他外文的 OCR 模型缺失或损坏，请恢复resources/ocr 中的拉丁语系模型。')
                options = {'rec_model_path': str(LATIN_MODEL)}
                _OCR_LATIN = (
                    [RapidOCR(det_limit_type='min', det_limit_side_len=2000, **options),
                     RapidOCR(det_limit_type='max', det_limit_side_len=3000, **options)],
                    RapidOCR(det_limit_type='min', det_limit_side_len=1200, **options),
                )
            return _OCR_LATIN
        if _OCR_FULL is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR_FULL = (
                [RapidOCR(det_limit_type="min", det_limit_side_len=2000),
                 RapidOCR(det_limit_type="max", det_limit_side_len=3000)],
                RapidOCR(det_limit_type="min", det_limit_side_len=1200),
            )
        return _OCR_FULL


def _overlap(a, b) -> float:
    """两框重叠面积 / 较小框面积（一框含另一框也算重复，防零面积除零）。"""
    ax0, ay0 = min(p[0] for p in a), min(p[1] for p in a)
    ax1, ay1 = max(p[0] for p in a), max(p[1] for p in a)
    bx0, by0 = min(p[0] for p in b), min(p[1] for p in b)
    bx1, by1 = max(p[0] for p in b), max(p[1] for p in b)
    inter = max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))
    if inter <= 0.0:
        return 0.0
    denom = min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0))
    if denom <= 0.0:
        return 0.0
    return inter / denom


def _merge_ocr(results: list) -> list:
    """双通道结果框级融合：高度重叠的框保留置信度高的一个。"""
    cands = [c for res in results for c in (res or [])]
    cands.sort(key=lambda c: -c[2])
    kept = []
    for box, txt, score in cands:
        if any(_overlap(box, k[0]) > 0.5 for k in kept):
            continue
        kept.append((box, txt, score))
    return kept


def _gap_fill(img, merged, strip_eng, rounds: int = 3) -> list:
    """间隙补扫：检测相邻行间的异常大空隙，裁带重扫找回整页检测漏掉的行。"""
    for _ in range(rounds):
        ordered = sorted(merged, key=lambda c: c[0][0][1])
        gaps = []
        for a, b in zip(ordered, ordered[1:]):
            ya1 = max(pt[1] for pt in a[0])
            yb0 = min(pt[1] for pt in b[0])
            h = ya1 - min(pt[1] for pt in a[0])
            if h > 0 and yb0 - ya1 > 1.6 * h:
                gaps.append((ya1 - h, yb0 + h))  # 上下各扩一行高，不切行
        if not gaps:
            break
        cands = []
        for y0, y1 in gaps:
            off = max(0, int(y0))
            band = img[off:min(img.shape[0], int(y1)), :]
            if band.size == 0:
                continue
            with _OCR_LOCK:
                res, _ = strip_eng(band)
            for box, txt, s in (res or []):
                if s >= 0.7 and len(txt.strip()) >= 15:  # 滤掉切行产生的垃圾
                    cands.append(([[pt[0], pt[1] + off] for pt in box], txt, s))
        before = len(merged)
        merged = _merge_ocr([merged, cands])
        if len(merged) == before:
            break
    return merged


_OCR_CACHE_VER = "v3-markers-dual-gapfill-300dpi"


def ocr_pages(pdf: Path, page_indices=None, language=None):
    """无文字层扫描件：RapidOCR 双通道融合 + 间隙补扫，返回带坐标的行记录。
    安全句柄管理 + 节流批量缓存落盘：暂停/异常不锁死 PDF 且大幅减少 fsync。"""
    import numpy as np
    import pymupdf
    from execution_context import cache_path, source_content_identity, ocr_language
    task_cache = cache_path('ocr.json')
    cache_dir = DATA_ROOT / 'translation/legacy-cache/ocr'
    if task_cache is None:
        cache_dir.mkdir(parents=True, exist_ok=True)
    language = language or ocr_language()
    identity = source_content_identity() or f"{pdf.resolve()}:{pdf.stat().st_size}:{pdf.stat().st_mtime_ns}"
    if language == 'latin':
        identity += ':latin:' + LATIN_MODEL_SHA256
    cache_file = task_cache or cache_dir / f"{hashlib.sha256(identity.encode()).hexdigest()[:24]}.json"
    cache = {"ver": _OCR_CACHE_VER, "pages": {}}
    if cache_file.exists():
        try:
            c = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(c, dict) and c.get("ver") == _OCR_CACHE_VER and isinstance(c.get("pages"), dict):
                cache = c
        except Exception:
            pass

    engines, strip_eng = None, None
    pages = []
    dirty_count = 0
    last_flush = time.monotonic()

    def _flush_cache(*, force=False):
        nonlocal dirty_count, last_flush
        if dirty_count == 0:
            return
        if force or dirty_count >= 5 or (time.monotonic() - last_flush) >= 3.0:
            atomic_text(cache_file, json.dumps(cache, ensure_ascii=False), fsync=force)
            dirty_count = 0
            last_flush = time.monotonic()

    try:
        with pymupdf.open(str(pdf)) as doc:
            selected = list(page_indices) if page_indices is not None else list(range(len(doc)))
            for progress, page_index in enumerate(selected, 1):
                check()
                i, p = page_index + 1, doc[page_index]
                key = str(i - 1)
                if key in cache["pages"]:
                    recs = [dict(r) for r in cache["pages"][key]]
                else:
                    if engines is None:
                        engines, strip_eng = _ocr_full('latin') if language == 'latin' else _ocr_full()
                    pix = p.get_pixmap(dpi=300, alpha=False)
                    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    with _OCR_LOCK:
                        pass_results = [eng(img)[0] for eng in engines]
                    merged = _merge_ocr(pass_results)
                    merged = _gap_fill(img, merged, strip_eng)
                    scale = p.rect.height / pix.height
                    recs = []
                    for box, txt, _score in merged:
                        x0, y0 = box[0][0] * scale, box[0][1] * scale
                        h = (box[3][1] - box[0][1]) * scale
                        r = _rec(txt, x0, y0, h, i - 1, p.rect.height)
                        r["ocr"] = True
                        r["x1"] = max(pt[0] for pt in box) * scale
                        recs.append(r)
                    recs = merge_detached_markers(recs)
                    cache["pages"][key] = recs
                    dirty_count += 1
                    _flush_cache(force=False)
                for rec in recs:
                    rec['pw'] = p.rect.width
                pages.append(recs)
                print(f"    OCR 进度 {progress}/{len(selected)}（原文第 {i} 页）", flush=True)
                report('ocr', done=progress, total=len(selected), page=i)
    finally:
        _flush_cache(force=True)
    return pages, "RapidOCR双通道融合+间隙补扫（无文字层扫描件）" + ('·拉丁语系' if language == 'latin' else ''), False


LIGATURES=str.maketrans(dict(zip('ﬀﬁﬂﬃﬄﬅﬆ',('ff','fi','fl','ffi','ffl','st','st'))))
LIGATURE_CHARS=set('ﬀﬁﬂﬃﬄﬅﬆ')


def _letterspace_cutoff(chars, size):
    """基于字符真实间距双峰分布识别拉宽字距（Small Caps / 标题），返回字内假空格上限。"""
    if size <= 0 or len(chars) < 7:
        return None
    raw = ''.join(c['c'] for c in chars).strip()
    tokens = raw.split()
    if len(tokens) < 4:
        return None
    short_tokens = sum(1 for t in tokens if len(t) <= 2 and any(ch.isalpha() for ch in t))
    if short_tokens < 3 or short_tokens / len(tokens) < 0.55:
        return None
    ratios = []
    for i, ch in enumerate(chars):
        if ch['c'] == ' ' and 0 < i < len(chars) - 1:
            prev_c, next_c = chars[i - 1], chars[i + 1]
            if (prev_c['c'].isalpha() or prev_c['c'] in "’'") and (next_c['c'].isalpha() or next_c['c'] in "’'"):
                ratios.append((next_c['bbox'][0] - prev_c['bbox'][2]) / size)
    if len(ratios) < 3:
        return None
    small = [r for r in ratios if r <= 0.28]
    large = [r for r in ratios if r > 0.28]
    if len(small) >= 3 and large and min(large) >= 1.8 * max(0.05, median(small)):
        return (max(small) + min(large)) / 2.0
    single_alpha = sum(1 for t in tokens if len(t) == 1 and t.isalpha())
    if single_alpha >= 4 and single_alpha / len(tokens) >= 0.8 and max(ratios) <= 0.28:
        return 0.29
    return None


def native_span_text(span):
    chars=span.get('chars')
    if chars is None:
        return span['text'].translate(LIGATURES)
    size = span['size']
    ls_cut = _letterspace_cutoff(chars, size)
    parts=[]
    for i,char in enumerate(chars):
        value=char['c']
        if value==' ' and 0<i<len(chars)-1:
            previous,following=chars[i-1],chars[i+1]
            gap=following['bbox'][0]-previous['bbox'][2]
            word_continues=following['c'].isalpha() or (i==len(chars)-2 and following['c'] in '-\xad')
            tight_join = (
                gap < .06 * size
                and (previous['c'].isalpha() or previous['c'] in '-‐‑')
                and word_continues
            )
            lig_join = (
                previous['c'] in LIGATURE_CHARS
                and gap < .14 * size
                and following['c'].islower()
            )
            ls_join = (
                ls_cut is not None
                and (gap / size) < ls_cut
                and (previous['c'].isalpha() or previous['c'] in "’'")
                and (following['c'].isalpha() or following['c'] in "’'")
            )
            if tight_join or lig_join or ls_join:
                continue
        parts.append(value)
    return ''.join(parts).translate(LIGATURES)


def _rows_from_dict(d, page_idx, page_h) -> list:
    """优先保留 PDF 原生行；识别真实上标，不丢弃单独提取的注号。"""
    recs = []
    for block_index, block in enumerate(d['blocks']):
        for line in block.get('lines', []):
            spans = sorted((dict(s,text=value) for s in line['spans'] if (value:=native_span_text(s)).strip()),
                           key=lambda s:s['bbox'][0])
            if not spans:
                continue
            size = max(s['size'] for s in spans)
            bottom = max(s['bbox'][3] for s in spans)
            parts, prev_x = [], None
            for span in spans:
                value = span['text']
                is_mark = re.fullmatch(r'[0-9¹²³⁴⁵⁶⁷⁸⁹⁰*†‡]+', value.strip())
                raised = span.get('flags', 0)&1 or (span['size'] < .82*size and span['bbox'][3] < bottom-1)
                if is_mark and raised:
                    value = '⟦'+normalize_marker(value.strip())+'⟧'
                if prev_x is not None and span['bbox'][0]-prev_x > 2:
                    parts.append(' ')
                parts.append(value)
                prev_x = span['bbox'][2]
            line_text = ''.join(parts).strip()
            soft_hyphen = line_text.endswith('\xad') and not re.search(r'(?i)https?://\xad$', line_text)
            if soft_hyphen:
                line_text = line_text[:-1]+'-'
            line_text = line_text.replace('\xad', '')
            r = _rec(line_text, min(s['bbox'][0] for s in spans),
                     min(s['bbox'][1] for s in spans), size, page_idx, page_h)
            r['source_block'] = block_index
            if soft_hyphen:
                r['soft_hyphen'] = True
            r['text_size'] = median(s['size'] for s in spans for _ in range(max(1,len(s['text'].strip()))))
            fonts=Counter()
            bold=italic=total=0
            for span in spans:
                weight=len(span['text'].strip());total+=weight
                font=re.sub(r'^[A-Z]{6}\+', '',span.get('font','')).split('+')[0]
                fonts[font]+=weight
                if span.get('flags',0)&16 or re.search(r'(?i)bold|black|heavy|demi',font):bold+=weight
                if span.get('flags',0)&2 or re.search(r'(?i)italic|oblique|\.I$',font):italic+=weight
            r['font']=fonts.most_common(1)[0][0]
            r['bold']=bold>=max(1,total)*.6
            r['italic']=italic>=max(1,total)*.6
            r['x1'], r['y1'] = max(s['bbox'][2] for s in spans), bottom
            r['dir'] = list(line.get('dir', (1, 0)))
            recs.append(r)
    return merge_detached_markers(recs)


def native_page_rows(page, index):
    import pymupdf
    flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    rows = _rows_from_dict(page.get_text('rawdict',flags=flags), index, page.rect.height)
    for row in rows:
        row['pw'] = page.rect.width
    return rows


def annotate_footnote_rules(page, rows):
    """A short left-aligned rule plus smaller text identifies a native footnote zone."""
    candidates=[]
    for drawing in page.get_drawings():
        if drawing.get('width') is None or drawing['width']>1.2:
            continue
        for item in drawing.get('items',[]):
            if item[0]!='l':continue
            a,b=item[1:3];left,right=sorted((a.x,b.x));y=(a.y+b.y)/2
            if abs(a.y-b.y)>1 or not .10*page.rect.width<right-left<.45*page.rect.width:
                continue
            if not .18*page.rect.height<y<.92*page.rect.height:continue
            above=[r for r in rows if r['y']<y and len(r['t'])>25 and abs(r['x']-left)<25]
            below=[r for r in rows if r['y']>y and len(r['t'])>25 and abs(r['x']-left)<25]
            if not above or len(below)<2:continue
            body=median(r.get('text_size',r['s']) for r in above)
            small=median(r.get('text_size',r['s']) for r in below)<.94*body
            close=min(r['y'] for r in below)-y<2.5*body
            if small and close:candidates.append((y,left,body))
    for y,left,body in candidates:
        for r in rows:
            if r['y']>y and abs(r['x']-left)<max(25,2*body):r['footnote_top']=y
    return rows


def merge_detached_markers(recs):
    """OCR/文字层把小上标作为单独框时，合回视觉同一行，再过滤页码。"""
    result, removed = [dict(r) for r in recs], set()
    for i, r in enumerate(result):
        if not re.fullmatch(r'[0-9¹²³⁴⁵⁶⁷⁸⁹⁰*†‡]{1,3}', r['t'].strip()):
            continue
        candidates = [(j, other) for j,other in enumerate(result) if j != i
                      and len(other['t']) > 10 and abs(other['y']-r['y']) < other['s']*.9
                      and r['s'] < other['s']*.95
                      and (abs(r['x']-other.get('x1', -1000)) < other['s']*1.5
                           or abs(r.get('x1', r['x'])-other['x']) < other['s']*1.5)]
        if len(candidates) == 1:
            j, other = candidates[0]
            marker = '⟦'+normalize_marker(r['t'])+'⟧'
            if r['x'] < other['x']:
                other['t'] = marker+' '+other['t']
                other['x'] = r['x']
            else:
                other['t'] += marker
            removed.add(i)
    return sorted((r for i,r in enumerate(result) if i not in removed), key=lambda r:(r['y'],r['x']))


_COMMON_SHORT_WORDS = {
    'the', 'and', 'for', 'with', 'from', 'into', 'onto', 'upon', 'over', 'under',
    'lamp', 'fire', 'gas', 'light', 'night', 'life', 'shop', 'room', 'stage', 'street',
    'index', 'part', 'book', 'act', 'art', 'war', 'new', 'old', 'one', 'two', 'six', 'ten',
    'all', 'not', 'but', 'who', 'was', 'are', 'his', 'her', 'its', 'our', 'out', 'see', 'end',
    'age', 'era', 'sun', 'air', 'oil', 'wax', 'man', 'men', 'day', 'way', 'law', 'use', 'eye',
    'vol', 'edn', 'ist', '2nd', '3rd', '4th', 'ibid', 'idem', 'chap', 'fig', 'nos', 'yet', 'may', 'can',
}
_VALID_TINY_TOKENS = {
    'a', 'i', 'in', 'of', 'on', 'to', 'at', 'by', 'or', 'as', 'is', 'it', 'an', 'be', 'we', 'he',
    'no', 'so', 'up', 'do', 'my', 'me', 'us', 'go', 'if', 'de', 'la', 'le', 'du', 'et', 'au', 'en',
    'un', 'im', 'zu', 'am', 'pp', 'p', 'st', 'mr', 'dr', 'ms', 'ed', 'tr', 'cf', 'eg', 'ie', 'vs',
}


def has_hidden_ocr_font(page) -> bool:
    return any(('glyphless' in font[3].lower() or 'invisibleocr' in font[3].lower())
               for font in page.get_fonts())


def _is_clean_ocr_word(word: str) -> bool:
    cl = word.strip(".,;:!?\"'‘’“”()[]—–-")
    if not cl:
        return False
    if re.fullmatch(r'(?:1[4-9]\d{2}|20\d{2})[a-z]?|\d{1,4}(?:[-–—]\d{1,4})?n{0,2}', cl):
        return True
    if re.fullmatch(r'(?:[A-Z]\.){1,3}', word.strip(',;:()[]')):
        return True
    if len(cl) >= 4 and re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ]+(?:[-'’][A-Za-zÀ-ÖØ-öø-ÿ]+)*", cl):
        if re.search(r'[a-z][A-Z]', cl) and not cl.startswith(('Mc', 'Mac', 'De', 'Le', 'La', 'St')):
            return False
        if re.search(r'(.)\1{3,}', cl, re.I) or len(cl) >= 24:
            return False
        return True
    if cl.lower() in _COMMON_SHORT_WORDS:
        return True
    if any('\u4e00' <= ch <= '\u9fff' for ch in cl):
        return True
    return False


def filter_ocr_layer_rows(rows: list) -> list:
    """清除扫描件隐藏 OCR 文字层（GlyphLessFont / InvisibleOCR）在铜版画线条与背透空白页上脑补的伪字噪点。"""
    if not rows:
        return []
    alpha_good = [
        r for r in rows
        if 8.5 <= r['s'] <= 36.0
        and sum(1 for w in r['t'].split() if _is_clean_ocr_word(w) and any(c.isalpha() for c in w)) >= 2
    ]
    if not alpha_good:
        titles = [
            r for r in rows if 11.5 <= r['s'] <= 44.0
            and re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ\u4e00-\u9fff][A-Za-zÀ-ÖØ-öø-ÿ\u4e00-\u9fff\s:—–,'’-]{1,64}", r['t'].strip())
            and any(_is_clean_ocr_word(w) and any(c.isalpha() for c in w) for w in r['t'].split())
            and all(len(w) >= 2 or w.lower() in {'a', 'i'} for w in r['t'].split())
        ]
        if titles and len(rows) <= 4:
            return titles
        return []
    prose_sizes = [r.get('text_size', r['s']) for r in alpha_good if len(r['t']) >= 25]
    ref_s = median(prose_sizes) if prose_sizes else median(r['s'] for r in alpha_good)
    kept = []
    for r in rows:
        t = r['t'].strip()
        s = r['s']
        if not t:
            continue
        if re.fullmatch(r'\d{1,4}', t):
            kept.append(r)
            continue
        if s < min(8.2, 0.54 * ref_s):
            continue
        if s > max(36.0, 2.35 * ref_s) and sum(1 for w in t.split() if _is_clean_ocr_word(w) and any(c.isalpha() for c in w)) < 2:
            continue
        words = t.split()
        clean_cnt = sum(_is_clean_ocr_word(w) for w in words)
        alpha_clean_cnt = sum(1 for w in words if _is_clean_ocr_word(w) and any(c.isalpha() for c in w))
        noise_syms = len(re.findall(r'[=+<>|\\*%®«»©]', t))
        short_frags = sum(
            1 for w in words
            if not _is_clean_ocr_word(w)
            and len(re.sub(r'[^A-Za-zÀ-ÖØ-öø-ÿ]', '', w)) <= 3
            and w.lower().strip(".,;:!?\"'‘’“”()[]—–-") not in _VALID_TINY_TOKENS
        )
        if alpha_clean_cnt == 0 and len(t) <= 45:
            # 保留正常字号的页码、罗马数字、章节号或括号年份/页码收尾行（如 '137).'、'1891)'、'(1940).'）
            if not (
                re.fullmatch(r'(?i)[ivxlcdm]+[.)]?|\*\s*\*\s*\*', t)
                or (s >= 0.60 * ref_s and re.search(r'\d', t) and re.fullmatch(r"[\d\s.,;:()\[\]‘’“”\"'—–-]+", t))
            ):
                continue
        if noise_syms >= 1 and alpha_clean_cnt <= 1 and short_frags >= 1 and len(t) <= 55 and not re.match(r"^\s*(?:\*|\d+\.|©\s*\d{4})\s*", t):
            continue
        if len(words) >= 3 and short_frags / len(words) >= 0.55 and alpha_clean_cnt <= 1:
            continue
        kept.append(r)
    return kept


def extract_pages(pdf: Path, page_indices=None,ocr_language=None):
    """所有 PDF 统一保留坐标；只读取选中页，混合扫描件逐页判断 OCR。"""
    import pymupdf
    pages, scanned, hidden = {}, [], []
    with pymupdf.open(str(pdf)) as doc:
        outline=doc.get_toc()
        selected = list(page_indices) if page_indices is not None else list(range(len(doc)))
        for i in selected:
            check()
            p = doc[i]
            is_hidden_ocr = has_hidden_ocr_font(p)
            native = native_page_rows(p, i)
            if is_hidden_ocr and p.get_images():
                from pdf_layout import merge_fragments
                native = filter_ocr_layer_rows(merge_fragments(native))
            txt = '\n'.join(r['t'] for r in native)
            from pdf_content import caption_only_page
            figure = caption_only_page(p, native)
            if not figure and not is_hidden_ocr and (damaged_text_layer(txt) or (len(txt.strip()) < 80 and p.get_images())):
                scanned.append(i)
            elif not figure and is_hidden_ocr and damaged_text_layer(txt):
                scanned.append(i)
            else:
                pages[i] = annotate_footnote_rules(p,native)
                if figure:
                    for row in pages[i]:row['caption']=True
                if is_hidden_ocr:
                    hidden.append(i)
                for row in pages[i]:
                    row['ocr_layer'] = is_hidden_ocr
    if scanned:
        recs, _, _ = ocr_pages(pdf, scanned,language=ocr_language) if ocr_language else ocr_pages(pdf, scanned)
        pages.update(zip(scanned, recs))
    engine = "PyMuPDF坐标提取" + (f"+扫描件文字层（{len(hidden)}页）" if hidden else '') + (f"+RapidOCR（{len(scanned)}页）" if scanned else "")
    from pdf_layout import analyze_pages
    return analyze_pages([pages[i] for i in selected],outline=outline), engine, True, True


def ocr_block_indices(pages, mapping):
    recognized={r['p'] for rows in pages for r in rows if r.get('ocr')}
    return {i for i, source_pages in enumerate(mapping) if source_pages & recognized}


def damaged_text_layer(text):
    """错误字体映射的控制字符和混合乱码；不是用正文是否英文判定。"""
    if len(text) < 80:
        return False
    invalid = sum((ord(c)<32 and c not in '\r\n\t') or 127<=ord(c)<=159 or c=='\ufffd' for c in text)
    if invalid >= 10 and invalid/len(text) > .02:
        return True
    tokens = re.findall(r'\S{4,}', text)
    corrupted = [v for v in tokens if re.search(r'[a-z][A-Z][a-z]|[a-z][0-9][a-z]|[a-z][<>|_][a-z]', v)]
    return len(corrupted)>=15 and len(corrupted)>len(tokens)*.35
