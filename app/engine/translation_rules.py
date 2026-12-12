"""纯文本翻译规则：判断正文、保护引用、校验中文结果；不发送请求。"""
import re
from html import unescape
from heading_rules import HEADING_WORD_RE
from citation_rules import AUTHOR_YEAR_CITATION, NOTE_LOCATOR
from url_rules import URL_RE, prose_without_urls

LATIN_RE = re.compile(r'[A-Za-zÀ-ÖØ-öø-ÿ]')
REFERENCE_RE = re.compile(r'\[\[.*?\]\]|\[\^[^\]]+\]|(?<!!)\[(?:\d+|[*†‡?]+)\](?![\[(])')
INLINE_REFERENCES = re.compile(REFERENCE_RE.pattern+'|'+AUTHOR_YEAR_CITATION.pattern)
NUMBERED_NOTE_REFERENCES = re.compile(INLINE_REFERENCES.pattern+'|'+NOTE_LOCATOR.pattern)
MARKDOWN_LINK_RE = re.compile(r'\[(?P<label>(?:\\.|[^\]\\])*)\]\((?P<destination><[^>\n]+>|(?:\\.|[^()\s])+(?:\((?:\\.|[^()])*\)(?:\\.|[^()\s])*)?)(?:\s+["\x27][^\n]*?["\x27])?\)')
HTML_ANCHOR_RE = re.compile(r'<a\s+(?:id|name)=["\x27][^"\x27<>]+["\x27]\s*></a>',re.I)
IMAGE_RE = re.compile(r'(?<!\\)!'+MARKDOWN_LINK_RE.pattern)


def validate_ocr_repair(original,fixed):
    """A repair may fix glyphs/spacing, never replace a source with a reply."""
    import unicodedata
    from difflib import SequenceMatcher
    a=re.sub(r'[^\w]','',unicodedata.normalize('NFKC',original)).casefold()
    b=re.sub(r'[^\w]','',unicodedata.normalize('NFKC',fixed)).casefold()
    if a and (len(b)<.92*len(a) or len(b)>1.12*len(a)
              or SequenceMatcher(None,a,b,autojunk=False).ratio()<.94):
        raise ValueError('OCR 修复改动或删减过多，保留识别原文。')


def foreign_letters(text):
    # Foreign prose also uses extended Latin, Cyrillic, Greek, Arabic, kana,
    # etc. Chinese-only text stays unchanged; formulas are handled separately.
    return [c for c in text if c.isalpha() and not (
        '\u3400'<=c<='\u9fff' or '\uf900'<=c<='\ufaff' or '\U00020000'<=c<='\U000323af')]


def classical_locator(text):
    """例如 II.8.1, 2, IV.5.2：整段只有卷章节号。"""
    roman = r'[IVXLCDM]+'
    locator = (rf'\(?{roman}\.\d+(?:\.\d+)*'
               rf'(?:\s*[,;]\s*(?:{roman}\.)?\d+(?:\.\d+)*)*\)?\.?')
    return bool(re.fullmatch(locator, text.strip()))


def standalone_notation(text):
    """纯公式、卷章节定位符原样保留；包含叙述词的段落仍须翻译。"""
    text = re.sub(r'(?m)^\s*>\s?', '', text).strip()
    if re.fullmatch(r'[A-Za-z](?:[ \t]+[A-Za-z]){1,15}',text):
        return True  # Figure panel labels, e.g. a b c d, carry no translatable prose.
    if classical_locator(text):
        return True
    # 图书馆分类号 + 著者号，以及可选的年份、杜威号、控制号。
    # 必须整行匹配，带说明文字时仍须翻译。
    if re.fullmatch(r"[A-Z]{1,3}\d{1,4}(?:\.\d+)?\s*\.?[A-Z]\d+(?:\s*[A-Z]\d+)*(?:\s+[\d.'’/–—-]+(?:dc\d{1,2})?)*", text,re.I):
        return True
    if re.fullmatch(r'[IVXLCDM]+[.)]?', text):
        return True
    if text and re.fullmatch(r'x{0,3}(?:ix|iv|v?i{0,3})[.)]?',text):
        return True  # Lowercase preliminary page numbers (vii, xiv, ...).
    identifier=r'[A-Z]{1,6}(?:[-/.][A-Z]{1,6})*[-/]?\d+(?:[./-]\d+)*'
    if re.fullmatch(identifier+r'(?:\s+'+identifier+r')*',text):
        return True  # Archive IDs and sector codes carry no prose.
    if re.fullmatch(r'[-–—\s]*[A-Z]{2,6}(?:-[A-Za-z0-9]{1,6})+',text):
        return True  # Short hyphenated uppercase codes such as NK-Fu, NK-WW, NK-DS.
    if re.fullmatch(r'[-–—•·*#/\s]+[A-Z]{2,8}',text):
        return True  # Punctuation-prefixed OCR/table acronyms such as - --WBSU.
    if (re.search(r'\d',text) and re.fullmatch(r'[A-Z0-9\s,;:/().–—-]+',text)
            and all(len(word)==1 for word in re.findall(r'[A-Z]+',text))):
        return True  # Figure/table keys such as A 1–4 B 5–6, never a sentence.
    if re.fullmatch(r'\([A-Z][A-Z.]{1,11}\),\s*\d[\d\s,;:.()A-Z–—-]*',text):
        return True  # Index continuation: (WAPDA), 247; not the expanded name.
    # 不以字母数量判断公式：求和上下限及变量也会累计出多个字母。
    math = re.sub(r'\\(?:frac|sum|prod|int|bar|overline|sqrt|left|right)(?![A-Za-z])', ' ', text)
    if not re.search(r'[=∑Σ∫∏≠≤≥]', text) and not re.search(r'\\(?:sum|prod|int)\b', text):
        return False
    if re.search(r'[^\w\s$^{}\[\]()+*/=.,:;<>|−–∑Σ∫∏≠≤≥∞√±×÷-]', math):
        return False
    words = re.findall(r'[^\W\d_]+', math, re.UNICODE)
    return bool(words) and all(len(w) == 1 or w in {'sin', 'cos', 'tan', 'log', 'ln', 'lim', 'exp'}
                               for w in words)


def prose_text(text):
    """判断是否需要翻译与校验译文时，使用同一份可读正文。"""
    text = unescape(text)
    text = IMAGE_RE.sub('',text)
    text = INLINE_REFERENCES.sub('', text)
    text = MARKDOWN_LINK_RE.sub(lambda m:m['label'],text)
    text = HTML_ANCHOR_RE.sub('',text)
    text = re.sub(r'ZXQREF\d+QXZ|`[^`]*`', '', text)
    return prose_without_urls(text)


def translatable(block: str) -> bool:
    s = block.strip()
    if not s or s.startswith(("```", "~~~")) or re.match(r'^---\n.*\n(?:---|\.\.\.)$', s, re.S):
        return False
    if re.fullmatch(r"!\[.*?\]\(.*?\)", s):
        return False
    bare = re.sub(r'^#{1,6}\s+', '', s)
    if not HTML_ANCHOR_RE.sub('',bare).strip():
        return False
    if standalone_notation(bare):
        return False
    if re.fullmatch(r"(?i)(?:https?://|www\.|//)\S+|(?:doi\s*:?\s*)?10\.\d{4,9}/\S+|ISBN(?:-1[03])?[\s:=]*[\dXxOolIBb-]{8,30}", bare):
        return False  # 纯 URL 行不翻译
    return len(foreign_letters(prose_text(s))) >= 2


INDEX_HEADING_RE = re.compile(
    r'(?i)^(?:(?:general|author|name|person|persons|subject|place|topical|work|title)\s+)?'
    r'index(?:\s+of\s+(?:persons|names|subjects|places|authors|terms|works|titles|topics))?$'
    r'|^(?:总|综合|人名|著者|作者|主题|地名|事项|篇名|作品)?索引$'
)


def index_mask(blocks):
    """索引中的词条与定位符完整保留；索引说明文字仍正常翻译。"""
    from reference_rules import SECTION_BREAK,heading_text
    active=False;level=6;result=[]
    for block in blocks:
        first=block.splitlines()[0] if block else ''
        title=heading_text(first).strip()
        heading=re.match(r'^\s*(#{1,6})\s+',first)
        is_idx_head = bool(INDEX_HEADING_RE.fullmatch(title))
        if block==SECTION_BREAK:active=False
        if heading and len(heading[1])<=level and not is_idx_head:
            active=False
        if is_idx_head:
            active=True;level=len(heading[1]) if heading else 6;result.append(False);continue
        linked=MARKDOWN_LINK_RE.sub(lambda m:m['label'],block)
        linked=' '.join(re.sub(r'<a\b[^>]*></a>','',linked).split())
        page=r'(?:\d+|[ivxlcdmIVXLCDM]+)'
        locator=page+r'(?:[-–—]'+page+r')?(?:n{1,2}\.?\s*\d+(?:[-–—]\d+)?)?'
        entry=bool(re.fullmatch(r'.{1,180}?,\s*'+locator+r'(?:\s*[,;]\s*'+locator+r')*\.?',linked))
        if not entry and ';' in linked:
            # One index paragraph can contain dozens of subentries. It is still
            # a locator structure, not a chapter to send as a single long request.
            clauses=linked.split(';')
            entry=all(re.fullmatch(r'.{1,300}?(?:,\s*|\s+)'+locator+r'(?:\s*,\s*'+locator+r')*\.?',c.strip())
                      or re.fullmatch(r'(?i).{0,180}\bsee(?: also)?\s+[^.!?]+\.?',c.strip()) for c in clauses)
        result.append(active and entry)
    return result


def protect_links(text, *, note_locators=False):
    tokens = []
    def replace(m):
        tokens.append(m.group())
        return f'ZXQREF{len(tokens)-1}QXZ'
    text = (NUMBERED_NOTE_REFERENCES if note_locators else INLINE_REFERENCES).sub(replace,text)
    text = HTML_ANCHOR_RE.sub(replace,text)
    def markdown_link(match):
        start,end=match.span('destination')
        relative_start=start-match.start();relative_end=end-match.start()
        tokens.append(match['destination'])
        return match[0][:relative_start]+f'ZXQREF{len(tokens)-1}QXZ'+match[0][relative_end:]
    text = MARKDOWN_LINK_RE.sub(markdown_link,text)
    text = URL_RE.sub(replace, text)
    from url_rules import EXPLICIT_URL_RE
    text = EXPLICIT_URL_RE.sub(replace,text)
    return text, tokens


def link_instruction(tokens):
    if not tokens:
        return ''
    markers = ', '.join(f'ZXQREF{i}QXZ' for i in range(len(tokens)))
    return '\n逐一原样保留以下占位符，放在对应的引文或论述旁，保持注号和引文的顺序。\n' + markers


def restore_links(text, tokens):
    found = set(re.findall(r'ZXQREF(?:\d+|数字)QXZ', text))
    expected = {f'ZXQREF{i}QXZ' for i in range(len(tokens))}
    if found != expected:
        raise ValueError(f'模型输出含多余占位符或缺少引用标记。缺少：{sorted(expected-found)}；多出：{sorted(found-expected)}')
    for i, token in enumerate(tokens):
        placeholder = f'ZXQREF{i}QXZ'
        if text.count(placeholder) != 1:
            raise ValueError('模型改动了引用标记，不能安全保存译文。')
        text = text.replace(placeholder, token)
    return text


def restore_translation_links(text,tokens):
    """允许恢复地址和空锚点；真实脚注／引文标记缺失时仍严格失败。"""
    if 'ZXQREF' in re.sub(r'ZXQREF\d+QXZ','',text):raise ValueError('链接占位符格式损坏，不能安全恢复。')
    missing=[];repaired=False
    for i,token in enumerate(tokens):
        marker=f'ZXQREF{i}QXZ'
        if marker in text:continue
        # The service sometimes returns the exact protected literal instead.
        if token and text.count(token)==1:
            text=text.replace(token,marker);repaired=True;continue
        if token and text.count(token)>1:raise ValueError('受保护标记被重复展开，不能安全恢复。')
        if re.fullmatch(r'(?:https?://|ftp://|mailto:|www\.)\S+',token,re.I) or HTML_ANCHOR_RE.fullmatch(token):
            missing.append((marker,token));continue
        return restore_links(text,tokens),False  # Raises for absent semantic markers.
    if missing:
        # A single empty destination is unambiguous. Otherwise retain source
        # addresses separately, without guessing their position in Chinese prose.
        if len(missing)==1 and re.search(r'\]\(\s*\)',text) and re.fullmatch(r'(?:https?://|ftp://|mailto:)\S+',missing[0][1],re.I):
            text=re.sub(r'\]\(\s*\)',lambda m:']('+missing[0][0]+')',text,count=1)
        else:text+='\n\n'+'  \n'.join(marker for marker,token in missing)
        repaired=True
    semantic=[f'ZXQREF{i}QXZ' for i,token in enumerate(tokens) if INLINE_REFERENCES.fullmatch(token)]
    if semantic and [m for m in re.findall(r'ZXQREF\d+QXZ',text) if m in semantic]!=semantic:
        raise ValueError('注号或引文定位的顺序与原文不一致。')
    return restore_links(text,tokens),repaired


SOURCE_QUOTATION = re.compile(r'“[^“”]+”|«[^«»]+»|"[^"]+"|「[^「」]+」|『[^『』]+』')
_ZH_DOUBLE_QUOTATION = re.compile(r'“[^“”]+”|«[^«»]+»|"[^"]+"|「[^「」]+」')
_ZH_SINGLE_QUOTATION = re.compile(r'‘[^‘’]+’|『[^『』]+』')
_ZH_TITLE_QUOTATION = re.compile(r'《[^《》]+》|〈[^〈〉]+〉')


def _count_translated_quotations(text: str) -> int:
    """分层独立统计双引号、嵌套弯单引号与书名号，避免外层双引号在 findall 中吞没内层单引号与书名号。"""
    return (
        len(_ZH_DOUBLE_QUOTATION.findall(text))
        + len(_ZH_SINGLE_QUOTATION.findall(text))
        + len(_ZH_TITLE_QUOTATION.findall(text))
    )
EDITORIAL_INSERTION = re.compile(r'\[[^\[\]]*[^\W\d_][^\[\]]*\]|［[^［］]+］|〔[^〔〕]+〕|【[^【】]+】')
ABBREV_EXPANSION_RE = re.compile(r'\b[A-Z]{2,}(?:[/-][A-Z]{2,})*\s*\[[^\[\]]*[^\W\d_][^\[\]]*\]|\[\s*(?i:sic)\.?\s*\]')
MODEL_REFUSAL_RE = re.compile(
    r'(?:抱歉|对不起)[，,、\s]*(?:您(?:只)?(?:提供|输入)|这段输入|该输入)|'
    r'(?:不是|不构成|不包含).{0,16}可(?:翻译|识别)的.{0,12}(?:文本|内容|自然语言)|'
    r'请(?:提供|把)(?:需要翻译|要翻译|完整的?|有效的?).{0,12}(?:原文|文本)|'
    r'我无法(?:翻译|完成这条翻译|可靠地翻译)'
)
_AUTHOR_PART = r"(?:[A-Z]\.\s*)*[A-ZÀ-ÖØ-Þ][^\W\d_]+(?:[’'-][^\W\d_]+)*"
_AUTHOR_JOIN = r"(?:\s*[,、]\s*(?:and\s+|&\s+|和\s*|与\s*|以及\s*)?|\s+(?:and|&)\s+|\s*(?:和|与|以及)\s*|\s+)"
_AUTHOR_LIST = rf"{_AUTHOR_PART}(?:{_AUTHOR_JOIN}{_AUTHOR_PART}){{0,6}}(?:\s+et al\.)?"
_YEAR_TOKEN = r"(?:1[5-9]\d{2}|20\d{2})[a-z]?"
NARRATIVE_CITATION_RE = re.compile(
    rf"{_AUTHOR_LIST}\s*(?:"
    rf"[(（][^()（）\n]{{0,80}}{_YEAR_TOKEN}[^()（）\n]{{0,80}}[)）]"
    rf"|{_YEAR_TOKEN}(?:\s*[,;]\s*{_YEAR_TOKEN})*"
    rf")"
)
CJK_GLOSS_RE = re.compile(r'(?<=[\u3400-\u4dbf\u4e00-\u9fff”」』》])[(（][^()（）\n]{1,80}[)）]')


def _strip_retained_foreign_citations(text):
    """Strip legitimate foreign author-year citations and brief CJK-attached glosses."""
    text = NARRATIVE_CITATION_RE.sub('', text)
    return CJK_GLOSS_RE.sub('', text)


def validate_prose_layout(source, translation):
    """Check visible quotation boundaries and the end of a complete sentence."""
    source, translation = prose_text(source).strip(), prose_text(translation).strip()
    if _count_translated_quotations(translation) < len(SOURCE_QUOTATION.findall(source)):
        raise ValueError('译文遗漏引文或书名的界定标记，请完整翻译并保留引文边界。')
    required_insertions = EDITORIAL_INSERTION.findall(ABBREV_EXPANSION_RE.sub('', source))
    if len(EDITORIAL_INSERTION.findall(translation)) < len(required_insertions):
        raise ValueError('译文遗漏原文方括号内的补充说明。')
    if (len(re.findall(r'[^\W\d_]+',source))>=20
            and re.search(r'[.!?][”»」』"\)\]]*$',source)
            and not re.search(r'[。！？.!?…][”»」』"）)\]】]*$|[”»」』"]$',translation)):
        raise ValueError('译文在句子中间结束，请补全原文的结尾。')


def validate_translation(source, translated):
    if standalone_notation(source) and source.strip() == translated.strip():
        return
    if re.search(r'ZXQREF数字QXZ|保留\s*ZXQREF.*占位符|占位符原样', translated):
        raise ValueError('译文混入了系统指令。')
    if MODEL_REFUSAL_RE.search(translated):
        raise ValueError('模型返回了拒译套话而非译文，请核对原文片段是否为噪点。')
    original, result = prose_text(source), prose_text(translated)
    if (re.fullmatch(r'(?:[A-Z]{2,10}\.|\([A-Z]{2,10}\)\.?)', original.strip())
            and not HEADING_WORD_RE.match(original)
            and re.sub(r'[^A-Z]', '', original) == re.sub(r'[^A-Z]', '', result)
            and not re.search(r'[a-z]', result)):
        return  # 独立缩写不强制音译；不为整段英文提供豁免。
    # 纯专有名词+作品名+年份的短题记署名（如 '—LoneLady, *Silvering* (2014)' -> '——LoneLady，《Silvering》（2014）'）
    if (len(original.strip()) <= 80
            and re.match(r'^\s*(?:>\s*)?[—–-]{1,3}\s*[A-ZÀ-ÖØ-Þ]', original.strip())
            and re.search(r'[《》——（）]', result)):
        return
    result = re.sub(r'^\s*(?:中文译文|中文翻译|翻译结果|译文)\s*[:：]?\s*', '', result)
    latin = len(foreign_letters(original))
    chinese = len(re.findall(r'[\u3400-\u4dbf\u4e00-\u9fff]', result))
    if latin >= 2 and not chinese:
        raise ValueError('翻译服务未返回可用的中文译文；该片段已被判定为需要翻译的文字。')
    if latin >= 20:
        remaining = len(foreign_letters(_strip_retained_foreign_citations(result)))
        if remaining > max(30, chinese*4):
            raise ValueError('译文仍主要是外文，可能只翻译了开头或仅给原文加了中文标签。')
    words=len(re.findall(r'[^\W\d_]+',original))
    if words>=80 and len(re.sub(r'\s','',result))<words*.4:
        raise ValueError('译文长度明显不足，可能遗漏了正文。')
