"""识别被换行拆开的标题；只在续行线索明确时合并。"""
import re
import unicodedata

from reference_rules import is_reference_heading


def wrapped_word_continues(previous, following):
    """A letter-hyphen followed by lowercase text is a wrapped word, not a paragraph."""
    return bool(re.search(r'[^\W\d_][\-‐‑\u00ad]$', previous.rstrip())
                and following.lstrip()[:1].islower())


def heading_key(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def numbered_heading_level(text):
    """仅提供编号深度；是否为标题还须由格式或版式佐证。"""
    text=re.sub(r'^#{1,6}\s+', '', text).strip()
    match=re.match(r'^(\d{1,3}(?:\.\d{1,3}){1,4})[.)]?\s+\S',text)
    if match:return min(6,len(match[1].split('.'))+1)
    if re.match(r'(?i)^(?:chapter|part|section|chapitre|kapitel)\s+(?:\d+|[ivxlcdm]+)\b',text):return 2
    if re.match(r'^第[一二三四五六七八九十百零〇\d]+[章节篇部]',text):return 2
    if re.match(r'^(?:\d{1,3}[.)]|[IVXLC]+[.)]|[一二三四五六七八九十]+、)\s*\S',text):return 2
    if re.match(r'^[（(][一二三四五六七八九十\d]+[）)]\s*\S',text):return 3
    return None


def join_heading_text(first,second):
    first,second=first.rstrip(),second.lstrip()
    if re.search(r'[^\W\d_]-$',first) and second and second[0].isalpha():
        return (first[:-1] if second[0].islower() else first)+second
    if re.search(r'[\u3400-\u9fff]$',first) and re.match(r'[\u3400-\u9fff]',second):
        return first+second
    return first+' '+second


def heading_continues(first: str, second: str, adjacent: bool) -> bool:
    if is_reference_heading(first) or is_reference_heading(second):
        return False
    if HEADING_WORD_RE.match(first) or HEADING_WORD_RE.match(second):
        return False
    if numbered_heading_level(second) or re.match(r'(?i)^(?:by|edited by)\s+',second):
        return False
    first_words, second_words = first.split(), second.split()
    if not first_words or not second_words:
        return False
    if re.search(r'[-–—,:]$', first):
        return True
    if first_words[-1].lower().strip('.,:') in {
            'a', 'an', 'and', 'as', 'at', 'between', 'by', 'for', 'from', 'in',
            'of', 'on', 'or', 'the', 'to', 'with', 'without',
            'de', 'du', 'des', 'la', 'le', 'les', 'et', 'à', 'au', 'aux', 'dans', 'pour', 'sur'}:
        return True
    if second_words[0][0].islower():
        return True
    return (adjacent and len(first_words) >= 2 and len(second_words) >= 2
            and first == first.upper() and second == second.upper()
            and not re.match(r'(?i)^(chapter|part|section)\b', first))


HEADING_WORD_RE = re.compile(
    r"(?i)^#{0,6}\s*(abstract|introduction|conclusions?|notes|references|bibliography"
    r"|works\s+cited|acknowledg(e)?ments?|appendix|(?:an?\s+)?afterword|preface|endnotes"
    r"|contents|table\s+of\s+contents|index|résumé|préface|conclusion|bibliographie"
    r"|methods?|methodology|results?|discussion|background|findings|limitations?"
    r"|摘要|引言|绪论|背景|方法|结果|讨论|结论|结语|参考文献)\.?\s*$"
)
