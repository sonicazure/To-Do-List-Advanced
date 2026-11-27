"""Distinguish native figure captions from pages that genuinely need OCR."""
import re

CAPTION_RE=re.compile(r'^\s*(?:fig(?:ure)?\.?|table|plate|图|表)\s*\d+(?:[.\-]\d+)*\s*[.:：]?',re.I)
FOLIO_RE=re.compile(r'\s*(?:\d{1,4}|[ivxlcdm]{1,8})\s*',re.I)


def caption_only_page(page,rows):
    """A native caption plus an illustration is not a damaged/empty text page.

    Scans without reliable native captions still take the OCR path. A page is
    not an illustration merely because it contains an image.
    """
    text=[r for r in rows if r['t'].strip() and not FOLIO_RE.fullmatch(r['t'])]
    if not text or sum(len(r['t']) for r in text)>600:return False
    first=text[0]
    if not CAPTION_RE.match(first['t']):return False
    if any(abs(r.get('text_size',r['s'])-first.get('text_size',first['s']))>1.2 for r in text):return False
    if any(r['y']-previous['y']>2.5*max(r['s'],previous['s']) for previous,r in zip(text,text[1:])):return False
    area=page.rect.width*page.rect.height
    return any((info['bbox'][2]-info['bbox'][0])*(info['bbox'][3]-info['bbox'][1])>.10*area
               for info in page.get_image_info())
