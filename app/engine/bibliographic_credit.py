"""Local bibliographic evidence for names; never infer an author from body citations."""
import html
import re
import unicodedata


def text_value(value):
    text = unicodedata.normalize('NFKC', html.unescape(str(value or '')))
    return re.sub(r'\s+', ' ', text.replace('\u200b', '').replace('\ufeff', '')).strip()


_LABEL = re.compile(r'(?i)^(?:authors?(?:\(s\))?\s*[:：]|作者\s*[:：]|著者\s*[:：]|by\s+|edited\s+by\s+|editors?\s*[:：])\s*')
_EDITOR = re.compile(r'(?i)\s*[,(]?\s*\b(?:eds?|editors?)\b\.?\s*\)?\s*$')
_BAD_AUTHOR = re.compile(r'(?i)^(?:unknown|anonymous|author(?:s)?|作者不详|佚名|user\d*|admin(?:istrator)?|owner|default|none|null|n/?a|untitled|document\d*|microsoft\b.*|adobe\b.*|acrobat\b.*|pdf\b.*|latex\b.*|word\b.*|springer(?:[- ]nature)?|elsevier|taylor\s*&\s*francis|wiley|sage(?: publications)?)$')
_NOT_NAME = set('the a an of for in on to from with by is are as at and abstract keywords introduction conclusion references bibliography contents chapter edition second third revised volume issue article research review social theory climate change anthropology department university institute school faculty press publisher publishing copyright journal series editors also available download source isbn doi http https www'.split())
_PARTICLES = {'de', 'del', 'della', 'da', 'di', 'du', 'des', 'la', 'le', 'van', 'von', 'der', 'den', 'ter', 'ten', 'al', 'el', 'bin', 'ibn'}


def clean_credit(value):
    text = _LABEL.sub('', text_value(value)).strip()
    text = _EDITOR.sub('', text).strip(' ,;')
    text = re.sub(r'(?i)\s*\((?:orcid\b[^)]*|\d[\d,;\s]*)\)', '', text)
    text = re.sub(r'(?<=[^\W\d_])[\d¹²³⁴⁵⁶⁷⁸⁹⁰*†‡]+(?=\s|[,;、，]|$)', '', text)
    return text.strip(' \t,;*†‡')


def first_author(value):
    if isinstance(value, (list, tuple)):
        return first_author(value[0]) if value else ''
    if isinstance(value, dict):
        return first_author(value.get('name', ''))
    raw = text_value(value)
    text = clean_credit(raw)
    text = re.split(r'(?i)\s*(?:[;；、，]|\s+and\s+|\s+&\s+|\s+et\s+al\.?)\s*', text)[0]
    pieces = [part.strip() for part in text.split(',') if part.strip()]
    if len(pieces) > 1:
        # Preserve inverted catalogue names ("Merry, Sally Engle"), whereas
        # "Susan A. Crate, Mark Nuttall" is a list of two complete names.
        inverted = (len(pieces[0].split()) == 1 and len(pieces[1].split()) <= 3
                    and not (_EDITOR.search(raw) and len(pieces[1].split()) == 1))
        text = ', '.join(pieces[:2]) if inverted else pieces[0]
    return clean_credit(text)


def usable_author(value):
    text = clean_credit(value)
    if (not text or _BAD_AUTHOR.fullmatch(text) or len(text) > 250
            or re.search(r'[\x00-\x1f\\/@=]|\.(?:pdf|docx?)\b', text, re.I)):
        return ''
    if re.fullmatch(r'[a-z\d_.-]+', text):
        return ''  # Office login IDs are not bibliographic authors.
    return text


def person_name(value, *, single=False, relaxed=False):
    text = first_author(value)
    if not usable_author(text) and not (relaxed and re.fullmatch(r'[a-z]+', text)):
        return False
    if re.fullmatch(r'[\u3400-\u9fff·]{2,12}', text):
        return not re.search(r'作者|摘要|大学|学院|出版社|委员会|目录|研究', text)
    words = text.replace(',', ' ').split()
    if text.casefold() in {'new york', 'new delhi', 'all rights reserved'}:
        return False
    if not (1 if single else 2) <= len(words) <= 6:
        return False
    for word in words:
        key = word.casefold().strip('.')
        if re.fullmatch(r'[A-Z]\.?', word):
            continue
        if key in _PARTICLES:
            continue
        if key in _NOT_NAME or not re.fullmatch(r"[^\W\d_]+(?:[.'’\-][^\W\d_]+)*\.?", word, re.UNICODE):
            return False
        if not relaxed and not word[0].isupper():
            return False
    return True


def filename_credit(stem):
    """Use explicit delimiters; parentheses such as '(Second Edition)' are not names."""
    original = text_value(stem)
    stem = re.sub(r'\s*\([^()]*(?:z-lib|1lib\.|library\.)[^()]*\)\s*$', '', original, flags=re.I)
    stem = re.sub(r'^(?:\d{1,3}[_ ]+|Ch\.?\s*\d+(?:-\d+)?\s+)', '', stem, flags=re.I)
    dated = re.match(r'^(.+?)[_\s-]*\(?(?:1[5-9]|20)\d{2}\)?\s*[-_–— ]+\s*(.+)$', stem)
    if dated:
        name = first_author(dated[1].replace('_', ' '))
        if person_name(name, single=True, relaxed=True):
            return {'author': name, 'title': dated[2].replace('_', ' ').strip()}
    credited = re.match(r'^(.+?)\s+\(([^()]*(?:\([^()]*\)[^()]*)?)\)\s*$', stem)
    if credited and person_name(credited[2], single=True):
        return {'author': first_author(credited[2]), 'title': credited[1].replace('_', ' ').strip()}
    for delimiter in (r'\s*[：:]\s*', r'\s+[-–—]\s+', r'_+'):
        parts = re.split(delimiter, stem)
        for count in range(1, min(4, len(parts))):
            name, title = ' '.join(parts[:count]), ' '.join(parts[count:])
            if person_name(name) and len(title.split()) >= 2:
                return {'author': first_author(name), 'title': title.strip()}
        if len(parts) == 2 and person_name(parts[1]) and not person_name(parts[0]):
            return {'author': first_author(parts[1]), 'title': parts[0].strip()}
    return {'title': original, 'author': ''}


def _key(text):
    return ''.join(c for c in text_value(text).casefold() if c.isalnum())


def _page_lines(page):
    lines = []
    for block in page.get_text('dict')['blocks']:
        for line in block.get('lines', []):
            spans = [s for s in line['spans'] if s['text'].strip()]
            if not spans or abs(line.get('dir', (1, 0))[1]) > .1:
                continue
            text = text_value(''.join(s['text'] for s in spans
                              if not (s.get('flags', 0) & 1 and re.fullmatch(r'[\d\s,*†‡a-z]+', s['text']))))
            if text:
                lines.append((line['bbox'], text))
    return sorted(lines, key=lambda item: (round(item[0][1], 1), item[0][0]))


def _title_span(lines, known):
    target = _key(known)
    matches = []
    if len(target) < 8:
        return None
    for start in range(min(35, len(lines))):
        for end in range(start + 1, min(start + 9, len(lines) + 1)):
            candidate = _key(' '.join(text for box, text in lines[start:end]))
            if candidate == target or (len(candidate) >= 24 and target.startswith(candidate)
                                       and len(candidate) >= len(target) * .7):
                matches.append((len(candidate), start, end))
    return max(matches, default=None)


def pdf_catalog_credit(doc):
    """Use explicit editor roles only when the catalog title and credit agree."""
    for index in range(min(8, len(doc))):
        text = doc[index].get_text()
        if 'cataloging-in-publication' not in text.replace('\xad', '').casefold():
            continue
        text = ' '.join(text.replace('\xad', '').split())
        names = re.search(r'\bNames:\s*(.*?)\s+Title:\s*([^/]+)\s*/\s*(.*?)\s*,\s*editors?\.', text, re.I)
        if not names or not re.search(r',\s*editor\.', names[1], re.I):
            continue
        title = re.sub(r'\s+([:;])', r'\1', names[2].strip())
        editors = names[3].strip()
        if all(person_name(part) for part in re.split(r'\s+and\s+|\s*,\s*', editors, flags=re.I)):
            return {'title': title, 'author': editors, 'author_role': 'editor'}
    return {}


def pdf_credit(doc, metadata, fallback):
    """Read only the front matter, independent of the requested translation range.

    A verified title, an explicit author label, or an abstract/affiliation boundary
    must support a byline. Series catalogues, reviews and body citations cannot.
    This is a text-layer reader; no network/model or full-document OCR is invoked.
    """
    known = text_value(metadata.get('title')) or fallback['title']
    surname = _key(first_author(fallback.get('author', '')))
    best = None
    for index in range(min(8, len(doc))):
        page = doc[index]
        lines = [(box, text) for box, text in _page_lines(page) if box[1] < page.rect.height * .8]
        page_text = '\n'.join(text for box, text in lines)
        if re.search(r'(?i)also (?:in the series|by)|series editors?|table of contents|^references\b|^bibliography\b', page_text, re.M):
            continue
        span = _title_span(lines, known)
        candidates = []
        for i, (box, text) in enumerate(lines[:40]):
            # Ignore the body of an abstract and subsequent article text.
            if re.match(r'(?i)^(?:abstract|摘要|keywords|关键词)\b', text):
                break
            explicit = _LABEL.match(text)
            if explicit and (span or index < 2):
                credit = clean_credit(text)
                if not credit and i + 1 < len(lines):
                    credit = clean_credit(lines[i + 1][1])
                if person_name(credit, single=True):
                    candidates.append((4, i, credit))
            if not person_name(text):
                continue
            if span and span[2] <= i < span[2] + 6 and box[1] - lines[span[2] - 1][0][3] < 130:
                candidates.append((3, i, clean_credit(text)))
            elif surname and surname in {_key(w) for w in first_author(text).replace(',', ' ').split()}:
                candidates.append((2, i, clean_credit(text)))
            elif index < 2 and i > 0 and i + 1 < len(lines):
                after = lines[i + 1][1]
                if re.match(r'(?i)^(?:abstract\b|摘要|department\b|school\b|university\b|institute\b)', after):
                    candidates.append((1, i, clean_credit(text)))
        if not candidates:
            continue
        score, position, author = max(candidates, key=lambda c: (c[0], -c[1]))
        # Keep adjacent coauthors in the document credit; filenames use first_author.
        end_box = lines[position][0]
        for box, text in lines[position + 1:position + 4]:
            if box[1] - end_box[3] > 22 or not person_name(text):
                break
            author += '、' + clean_credit(text)
            end_box = box
        title = ' '.join(text for box, text in lines[span[1]:span[2]]) if span else ''
        evidence = (score, -index, author, title)
        if best is None or evidence[:2] > best[:2]:
            best = evidence
        if score >= 3:
            break
    return {'author': best[2], 'title': best[3]} if best else {}
