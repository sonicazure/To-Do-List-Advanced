"""Keep wrapped author-year citations inside their surrounding paragraph."""
import re


YEAR_RE = re.compile(r'(?<!\d)(?:1[5-9]\d{2}|20\d{2}|2100)[a-z]?(?!\w)')
OPEN_CITATION_RE = re.compile(r'[(（\[]([^()（）\[\]]{0,300})$')
PARENTHETICAL_RE = re.compile(r'\([^()]{0,500}\)|（[^（）]{0,500}）|\[[^\[\]]{0,500}\]')
ENDNOTES_HEADING = re.compile(r'(?i)^(?:notes?|endnotes?|注释|尾注)\s*[:：.]?$')
ENDNOTE_ENTRY = re.compile(r'^(\d{1,3})[.)](?:[ \t]+(?=\S)|(?=[^\W\d_]))')
ENDNOTE_SPACE_ENTRY = re.compile(r'^(\d{1,3})[ \t]+(?=[A-ZÀ-ÖØ-Þ"“‘\x27(\[]|[a-z])')
NAME = r"[A-ZÀ-ÖØ-Þ][^\W\d_]+(?:[’'-][^\W\d_]+)*"
AUTHORS = rf'{NAME}(?:(?:\s+(?:and|&)\s+|\s+){NAME}){{0,3}}(?:\s+et al\.)?'
YEAR = r'(?:1[5-9]\d{2}|20\d{2})[a-z]?'
PAGE_SPAN = r'\d{1,5}(?:[–—-]\d{1,5})?'
PAGES = rf'(?:\s*[:,]\s*(?:pp?\.\s*)?{PAGE_SPAN}(?:,\s*{PAGE_SPAN})*)'
CITATION = rf'{AUTHORS}(?:,\s*|\s+){YEAR}{PAGES}?'
AUTHOR_YEAR_CITATION = re.compile(rf'\((?:see\s+|cf\.\s+)?{CITATION}(?:\s*;\s*{CITATION})*\)')
NOTE_LOCATOR = re.compile(r'(?<=, )(?:\d{1,5}(?:[–—-]\d{1,5})?|[ivxlcdm]{1,8})(?=[.;](?:\s|$)|$)')


def continues_citation(previous, following):
    """An open author-year parenthesis outranks PDF list/indent heuristics."""
    stack=[]
    pairs={')':'(', '）':'（', ']':'['}
    for i,char in enumerate(previous):
        if char in '(（[':stack.append((char,i))
        elif char in pairs and stack and stack[-1][0]==pairs[char]:stack.pop()
    if not stack:
        return False
    tail = previous[stack[-1][1]+1:]
    author_before=bool(re.search(r"[^\W\d_][\w’'-]+\s*$",previous[:stack[-1][1]]))
    head = re.split(r'[)）\]]', following, maxsplit=1)[0]
    citation = tail + ' ' + head
    return (len(citation) <= 500 and bool(YEAR_RE.search(citation))
            and (author_before or any(c.isalpha() for c in re.sub(YEAR_RE, '', citation))))


def repair_citation_wraps(text):
    """Remove model-inserted line/paragraph breaks only within author-year cites."""
    def repair(match):
        value = match[0]
        if '\n' in value and YEAR_RE.search(value) and any(c.isalpha() for c in YEAR_RE.sub('', value)):
            return re.sub(r'\s*\n\s*', ' ', value)
        return value
    return PARENTHETICAL_RE.sub(repair, text)
