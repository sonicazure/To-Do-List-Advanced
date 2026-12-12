"""Remove publisher stamps and isolated folios before column/footnote analysis."""
import re
from collections import Counter
from statistics import median

NOTICE = re.compile(
    r'(?i)(?:\bdownloaded (?:from|by)\b|^\s*access provided by\b|'
    r'^\s*(?:for personal use only|all rights reserved)\b|'
    r'^\s*(?:copyright[\s©c⃝()]*\d{4}|©\s*\d{4})\b|'
    r'^\s*this content downloaded from\b|^\s*all use subject to\b|'
    r'^\s*\d{4}-\d{3}[\dX]/\d{2}/\d{4}-\d{4}\$[\d.]+\s*$)')
FOLIO = re.compile(r'(?:\d{1,4}|[ivxlcdm]{1,8})[.]?', re.I)
FOLIO_LABEL = re.compile(r'(?:\d{1,4}\s+[A-Z][^.!?;:]{1,80}|[A-Z][^.!?;:]{1,80}\s{2,}\d{1,4})$')
RUNNING_HEAD = re.compile(r'(?:\d{1,4}\s+[^\d.!?;:]{3,80}|[^\d.!?;:]{3,80}\s+\d{1,4})$')
SIGNATURE_MARK = re.compile(r'^[A-Z]{1,5}(?:\.[A-Z]{1,3})?\s*[-–—]\s*[A-Z0-9*]{1,4}$')


def _side(row):
    width = row.get('pw', 0)
    return width > 0 and (row.get('x1', row['x']) < .075*width or row['x'] > .925*width)


def _vertical(row):
    direction = row.get('dir', (1, 0))
    height = row.get('y1', row['y']+row['s'])-row['y']
    width = row.get('x1', row['x'])-row['x']
    return abs(direction[1]) > .7 or (height > 5*max(1, width) and len(row['t']) > 25)


def _ocr_noisy_top_folio(text):
    """识别扫描页顶因 OCR 畸变产生的页码或纯数字页眉（如 i8oo、i8 o o、ii4 iBoo、1 1 3）。"""
    s = text.strip()
    if not s or len(s) > 24:
        return False
    compact = re.sub(r'\s+', '', s)
    if not compact:
        return False
    if re.fullmatch(r'[\d\s./-]+', s):
        return True
    # 含数字且其余全是易与数字混淆的字母/符号（如 1800 -> i8oo / iBoo / ii4 iBoo）
    if any(ch.isdigit() for ch in compact) and re.fullmatch(r'[0-9iIlLoOBsS./\-]+', compact):
        return True
    return False


def top_folio_band(rows, body):
    """Recognize a numbered running head above the first body line, including deep margins."""
    ordered = sorted((r for r in rows if not _vertical(r)),key=lambda r:(r['y'],r['x']))
    if not ordered or ordered[0]['y']>.18*ordered[0]['ph']:
        return []
    top=ordered[0]
    band=[r for r in ordered if abs(r['y']-top['y'])<.65*max(r['s'],top['s'])]
    following=ordered[len(band):]
    if not following or following[0]['y']-top['y']<1.35*body:
        return []
    text=' '.join(r['t'].strip() for r in band)
    if top['y'] < .10 * top['ph'] and _ocr_noisy_top_folio(text):
        return band
    if following[0]['y']-top['y']<1.65*body:
        return []
    letters=''.join(c for c in text if c.isalpha())
    prose=next((r for r in following[:5] if len(r['t'])>=38 and not r.get('bold')
                and sum(c.islower() for c in r['t'])>=15),None)
    running_style=(prose and letters.isupper() and prose.get('font') and
                   all(r.get('font')!=prose['font'] and r['s']<.97*body for r in band))
    if running_style and RUNNING_HEAD.fullmatch(text) and not re.fullmatch(r'(?:CHAPTER|PART|SECTION|BOOK)\s+\d+',text):
        return band
    return []


def remove_running_margins(pages):
    """Repeated short margin text needs stable geometry and header/footer evidence.

    Chapter heads are evaluated by their own occurrences, never by a percentage
    of the full book. Equal-size repeated body lines alone are insufficient.
    """
    groups={}
    page_bodies=[]
    for rows in pages:
        body_rows=[r for r in rows if len(r['t'])>30 and r.get('footnote_top') is None
                   and .09*r['ph']<r['y']<.85*r['ph'] and not _vertical(r)]
        sizes=sorted(r.get('text_size',r['s']) for r in body_rows)
        body=median(sizes[len(sizes)//2:]) if sizes else 12
        page_bodies.append(body)
        for r in rows:
            top=r['y']<.085*r['ph'];bottom=r['y']>.935*r['ph']
            if not (top or bottom) or r.get('heading') or _vertical(r):continue
            text=r['t'].strip()
            compact=re.sub(r'\s+','',text)
            if len(text)>180 or (len(text.split())>20 and len(compact)>120):continue
            small=r.get('text_size',r['s'])<.96*body
            folio=any(v is not r and FOLIO.fullmatch(v['t'].strip())
                      and abs(v['y']-r['y'])<max(r['s'],v['s']) for v in rows)
            if not (small or folio):continue
            key=re.sub(r'[^a-z\u3400-\u9fff]','',text.casefold())
            if len(key)<5:continue
            groups.setdefault((top,key),[]).append(r)
    removed=set()
    confirmed={}
    for gkey, values in groups.items():
        if len({r['p'] for r in values})<2:continue
        valid_peers=[]
        for r in values:
            peers=[v for v in values if abs(v['y']/v['ph']-r['y']/r['ph'])<=.014
                   and abs(v.get('text_size',v['s'])-r.get('text_size',r['s']))<=1.8]
            if len({v['p'] for v in peers})>=2:
                removed.add(id(r))
                valid_peers.append(r)
        if valid_peers:
            confirmed[gkey]=(
                median(r['y']/r['ph'] for r in valid_peers),
                median(r.get('text_size',r['s']) for r in valid_peers),
            )
    # 二次传播：同一套已确认的跨页页眉，即使某页旁边的页码漏扫或被 OCR 误识为短字母（如 12 -> 're'），也连同同行伪页码一并移除
    for rows, body in zip(pages, page_bodies):
        if not rows:
            continue
        for r in rows:
            top=r['y']<.085*r['ph'];bottom=r['y']>.935*r['ph']
            if not (top or bottom) or r.get('heading') or _vertical(r):
                continue
            key=re.sub(r'[^a-z\u3400-\u9fff]','',r['t'].strip().casefold())
            if (top, key) in confirmed:
                med_y, med_s = confirmed[(top, key)]
                if abs(r['y']/r['ph'] - med_y) <= .018 and abs(r.get('text_size', r['s']) - med_s) <= 2.2:
                    removed.add(id(r))
            if id(r) in removed:
                pw = r.get('pw', 0)
                for v in rows:
                    if v is r or id(v) in removed:
                        continue
                    vt = v['t'].strip()
                    at_corner = (not pw) or v['x'] < .20 * pw or v.get('x1', v['x']) > .80 * pw
                    if len(vt) <= 4 and at_corner and abs(v['y'] - r['y']) < max(r['s'], v['s']):
                        removed.add(id(v))
        # 单页续页顶栏页眉（如 '224   Select Bibliography'）：极顶部与页码同基线且与正文明显隔离
        ordered = sorted((r for r in rows if id(r) not in removed and not _vertical(r)), key=lambda r: (r['y'], r['x']))
        if len(ordered) >= 3 and ordered[0]['y'] < .065 * ordered[0]['ph']:
            first = ordered[0]
            band = [r for r in ordered if abs(r['y'] - first['y']) < .75 * max(r['s'], first['s'])]
            rest = ordered[len(band):]
            pw = first.get('pw', 0)
            has_corner_folio = any(
                FOLIO.fullmatch(v['t'].strip())
                and ((not pw) or v['x'] < .20 * pw or v.get('x1', v['x']) > .80 * pw)
                for v in band
            )
            if (1 < len(band) <= 3 and has_corner_folio and rest
                    and rest[0]['y'] - max(v['y'] for v in band) > 2.0 * body
                    and sum(len(v['t'].strip()) for v in band) <= 95):
                removed.update(id(v) for v in band)
    return [[r for r in rows if id(r) not in removed] for rows in pages]


def clean_margins(pages):
    """Use position and orientation; never blacklist ordinary body mentions of copyright."""
    counts = Counter()
    for rows in pages:
        counts.update({r['t'].strip().casefold() for r in rows if _side(r) and _vertical(r)})
    result = []
    for rows in pages:
        sizes = sorted(r.get('text_size', r['s']) for r in rows
                       if len(r['t']) > 35 and not _vertical(r) and r['y'] < .9*r['ph'])
        body = median(sizes[len(sizes)//2:]) if sizes else 12
        kept = []
        for row in rows:
            text = row['t'].strip()
            if (_side(row) and _vertical(row)
                    and (NOTICE.search(text) or counts[text.casefold()] >= 2)):
                continue
            # A first-page copyright box may sit beside the abstract, far from the footer.
            narrow = (row.get('pw', 0) and row.get('x1', row['x'])-row['x'] < .35*row['pw']
                      and (row['x'] < .12*row['pw'] or row['x'] > .65*row['pw']))
            at_edge = row['y'] > .92*row['ph'] or row['y'] < .06*row['ph']
            if NOTICE.search(text) and (at_edge or (narrow and row['s'] < .95*body)):
                continue
            kept.append(row)
        # Native PDFs often extract "176" and "Crate" as separate, widely spaced spans.
        # Only an isolated lowest baseline containing a bare folio or gather signature mark qualifies.
        bottom = [r for r in kept if r['y'] > .92*r['ph']]
        removed = {id(r) for r in top_folio_band(kept,body)}
        for folio in bottom:
            ft = folio['t'].strip()
            is_sig = bool(SIGNATURE_MARK.fullmatch(ft))
            if not ((folio['y'] > .94*folio['ph'] and FOLIO.fullmatch(ft)) or is_sig):
                continue
            band = [r for r in bottom if abs(r['y']-folio['y']) < .7*max(r['s'], folio['s'])]
            above = [r for r in kept if r['y'] < min(v['y'] for v in band)-body]
            isolated = not above or min(v['y'] for v in band)-max(v['y'] for v in above) > (1.4*body if is_sig else 1.6*body)
            short = sum(len(r['t']) for r in band) < 140 and sum(len(r['t'].split()) for r in band) <= 12
            small = all(r['s'] <= (0.88 * body if is_sig else body) for r in band)
            if isolated and short and small:
                removed.update(id(r) for r in band)
        # The original text layer can deliver a folio and running head as one line.
        if len(kept)>=3:
            *above, last=sorted(kept,key=lambda r:r['y'])
            if (last['y']>.88*last['ph'] and last.get('text_size',last['s'])<.96*body
                    and last['y']-above[-1]['y']>1.8*body
                    and FOLIO_LABEL.fullmatch(last['t'].strip())):
                removed.add(id(last))
        result.append([r for r in kept if id(r) not in removed])
    return remove_running_margins(result)
