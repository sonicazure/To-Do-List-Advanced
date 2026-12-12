"""Distinguish figure captions (full-page and in-page) from body prose."""
import re
from statistics import median

CAPTION_RE = re.compile(r'^\s*(?:fig(?:ure)?\.?|table|plate|图|表)\s*\d+(?:[.\-]\d+)*\s*[.:：]?', re.I)
CREDIT_PAREN_RE = re.compile(
    r'\(\s*(?:source\b|photo\b|courtesy\b|detail\b|from\b|archiv|museum|library|biblioth|collection|institut|galerie)',
    re.I,
)
FOLIO_RE = re.compile(r'\s*(?:\d{1,4}|[ivxlcdm]{1,8})\s*', re.I)


def caption_only_page(page, rows):
    """A figure caption plus an illustration is not a damaged/empty text page.

    Supports both numbered captions (Fig. 1 ...) and unnumbered museum/source
    plate captions on full-page illustrations.
    """
    body_rows = [
        r for r in rows
        if r['t'].strip()
        and not FOLIO_RE.fullmatch(r['t'])
        and r['y'] >= 0.08 * r['ph']
        and r['y'] <= 0.92 * r['ph']
    ]
    if not body_rows or len(body_rows) > 6 or sum(len(r['t']) for r in body_rows) > 600:
        return False
    first = body_rows[0]
    joined = ' '.join(r['t'].strip() for r in body_rows)
    pw = first.get('pw', page.rect.width)
    centered_narrow = pw > 0 and all(
        r['x'] > 0.14 * pw and r.get('x1', r['x']) < 0.88 * pw for r in body_rows
    )
    has_credit = bool(CREDIT_PAREN_RE.search(joined) or re.search(r'\([^()]{4,90}\)\s*\.?$', joined))
    if not (CAPTION_RE.match(first['t']) or (len(body_rows) <= 5 and sum(len(r['t']) for r in body_rows) <= 360 and centered_narrow and has_credit)):
        return False
    if any(abs(r.get('text_size', r['s']) - first.get('text_size', first['s'])) > 2.4 for r in body_rows):
        return False
    if any(r['y'] - previous['y'] > 2.8 * max(r['s'], previous['s']) for previous, r in zip(body_rows, body_rows[1:])):
        return False
    area = page.rect.width * page.rect.height
    return any(
        (info['bbox'][2] - info['bbox'][0]) * (info['bbox'][3] - info['bbox'][1]) > .10 * area
        for info in page.get_image_info()
    )


def mark_inpage_captions(pages, doc_body_size=None):
    """识别图文混排页中位于大幅图像空白区下方的居中/小字插图图注，避免误判为标题或劈断跨页正文。"""
    group_seq = 0
    for rows in pages:
        if not rows or all(r.get('caption') for r in rows):
            continue
        prose = [
            r for r in rows
            if len(r['t'].strip()) >= 38
            and not r.get('heading')
            and r.get('footnote_top') is None
            and 0.08 * r['ph'] < r['y'] < 0.88 * r['ph']
        ]
        if len(prose) < 2:
            continue
        sizes = sorted(r.get('text_size', r['s']) for r in prose)
        upper_half = sizes[len(sizes) // 2:]
        body_s = median(upper_half) if upper_half else sizes[-1]
        if doc_body_size and body_s < 0.85 * doc_body_size:
            near_doc = [r.get('text_size', r['s']) for r in prose if abs(r.get('text_size', r['s']) - doc_body_size) <= 0.16 * doc_body_size]
            if near_doc:
                body_s = median(near_doc)
        body_rows = [r for r in prose if abs(r.get('text_size', r['s']) - body_s) <= 0.16 * body_s]
        if len(body_rows) < 2:
            continue
        body_left = median(sorted(r['x'] for r in body_rows)[:max(1, len(body_rows) // 2)])
        body_right = median(sorted(r.get('x1', r['x']) for r in body_rows)[len(body_rows) // 2:])
        body_w = body_right - body_left
        if body_w < 160:
            continue
        gaps = [b['y'] - a['y'] for a, b in zip(body_rows, body_rows[1:]) if 0.5 * body_s < b['y'] - a['y'] < 2.4 * body_s]
        leading = median(gaps) if gaps else body_s * 1.3

        ph = rows[0]['ph']
        i = 0
        while i < len(rows):
            r = rows[i]
            if r.get('caption') or r.get('footnote_top') is not None:
                i += 1
                continue
            prev_bottom = rows[i - 1].get('y1', rows[i - 1]['y'] + rows[i - 1]['s']) if i > 0 else 0.06 * ph
            void_above = r['y'] - prev_bottom
            # Must sit right under a sizable illustration void (>= 14% of page height)
            if void_above < 0.14 * ph:
                i += 1
                continue
            cand = []
            j = i
            while j < min(len(rows), i + 6):
                cur = rows[j]
                cur_s = cur.get('text_size', cur['s'])
                cur_x1 = cur.get('x1', cur['x'])
                is_small = cur_s < 0.91 * body_s
                inset_both = (cur['x'] > body_left + 26 and cur_x1 < body_right - 26)
                explicit_cap = bool(CAPTION_RE.match(cur['t']) or CREDIT_PAREN_RE.search(cur['t']))
                if not (is_small and (inset_both or explicit_cap)):
                    break
                if cand and (cur['y'] - cand[-1]['y'] > 2.4 * max(cur['s'], cand[-1]['s'])):
                    break
                cand.append(cur)
                j += 1
            if cand:
                after_gap = (rows[j]['y'] - cand[-1]['y']) if j < len(rows) else 0.12 * ph
                joined = ' '.join(c['t'].strip() for c in cand)
                centered = all(
                    abs(((c['x'] + c.get('x1', c['x'])) / 2.0) - ((body_left + body_right) / 2.0)) < 0.16 * body_w
                    for c in cand
                )
                if after_gap > 1.75 * leading and (centered or CAPTION_RE.match(cand[0]['t']) or CREDIT_PAREN_RE.search(joined)):
                    group_seq += 1
                    for c in cand:
                        c['caption'] = True
                        c['caption_group'] = group_seq
                        c.pop('heading', None)
                    i = j
                    continue
            i += 1
    return pages
