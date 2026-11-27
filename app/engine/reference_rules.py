"""普通翻译、高级选段和 OCR 修复共用的参考文献保护规则。"""
import re
import unicodedata

SECTION_BREAK = '<!-- translation-section-break -->'


REFERENCE_TITLES = {
    'references', 'referencelist', 'referencescited', 'bibliography',
    'bibliographies', 'bibliographicalreferences', 'bibliographicreferences',
    'selectedreferences', 'selectedbibliography', 'selectbibliography',
    'workscited', 'worksconsulted', 'literaturecited',
    '参考文献', '參考文獻', '引用文献',
}
REFERENCE_SUBHEADINGS = {
    'primarysources', 'secondarysources', 'books', 'articles', 'journalarticles',
    'websites', 'onlinesources', 'archivalsources', 'publishedsources',
    'unpublishedsources', 'films', 'filmography',
}


def heading_text(text):
    text = unicodedata.normalize('NFKC', text).strip()
    text = re.sub(r'\[([^\]\n]+)\]\([^\n)]*\)',r'\1',text)
    text = re.sub(r'^\s*(?:>\s*)?(?:#{1,6}\s*)?', '', text)
    text = re.sub(r'[*_`]', '', text).strip()
    text = re.sub(r'^(?:\d+(?:\.\d+)*|[IVXLC]+)[.)：:\s]+', '', text)
    text = re.sub(r'-\s*\n\s*', '', text)
    return text.strip(' .:：-–—')


def heading_key(text):
    return re.sub(r'\s+', '', heading_text(text)).lower()


def is_reference_heading(text):
    # 仅匹配整个短标题，不能因正文提到 references 就跳过正文。
    if len(text) > 130:
        return False
    key = heading_key(text)
    # 常见 OCR I/l/1 混淆，限定在书目标题这个封闭词表内。
    return key in REFERENCE_TITLES or key.replace('1', 'l').replace('bibii', 'bibli') in REFERENCE_TITLES


def bibliography_text(block):
    lines = block.splitlines()
    if lines and re.match(r'^>\s*\[!', lines[0]):
        lines = lines[1:]
    return ' '.join(re.sub(r'^\s*>\s?', '', line).strip() for line in lines
                    if not re.match(r'^\s*>?\s*\^[-\w]+\s*$', line)).strip()


def bibliography_entry_start(block):
    """Surname-first, dated entries inside a verified reference section."""
    return bool(re.match(
        r"^[A-ZÀ-ÖØ-Þ][\w’'-]+(?:\s+[A-ZÀ-ÖØ-Þ][\w’'-]+){0,3},\s+[A-ZÀ-ÖØ-Þ]"
        r"[^()!?]{0,95}\((?:\[\d{4}\]\s*)?(?:1[5-9]\d{2}|20\d{2})[a-z]?\)\s+\S",
        bibliography_text(block)))


def is_bibliography_entry(block):
    """无标题范围／纯引用脚注的补充判断；不把含引文的论述段落整体跳过。"""
    text = bibliography_text(block)
    text = re.sub(r'^\s*(?:#{1,6}\s+)?(?:\[\d+\]|\d+[.)])\s*', '', text)
    surname=r"[A-ZÀ-ÖØ-Þ][\w’'-]+(?:\s+(?:and|&)\s+[A-ZÀ-ÖØ-Þ][\w’'-]+)?"
    citation=surname+r'\s+\(?(?:1[5-9]\d{2}|20\d{2})[a-z]?\)?(?::\s*[\d,\s–—-]+)?'
    citation_text=text[1:-1] if text.startswith('(') and text.endswith(')') else text
    if re.fullmatch(r'(?:(?:See|Also see|Cf\.)\s+)?'+citation+r'(?:\s*;\s*'+citation+r')*\.?',citation_text):
        return True  # A note containing only citations is not missing prose.
    # A discourse opener is not a surname. In particular "Thus, Kant ..."
    # and "Previously, Williams (1940: 78) ..." are explanatory prose.
    if re.match(r'(?i)^(?:thus|finally|previously|interestingly|indeed|certainly|however|'
                r'moreover|furthermore|similarly|instead|consequently|hence|rather|'
                r'nevertheless|nonetheless|first|second|third|here|there|elsewhere|'
                r'specifically|in particular|for example|for instance|in contrast)\s*,',text):
        return False
    if re.match(r'^(?:Discussing|Following|Reading|Considering|Concerning|Regarding|Comparing)\b',text):
        return False
    year = re.search(r'\b(?:1[5-9]\d{2}|20\d{2})[a-z]?\b|\bn\.d\.', text)
    if not year:
        return False
    if re.search(r'\b(?:studied|had|has|have|was|were|is|are|worked|argued|made|'
                 r'concluded|found|proposed|emphasized|undersells|created|linked)\b',text[:year.start()]):
        return False
    # 会议/首次刊载信息属于纯出版出处，不是解释性脚注。
    if re.match(r'(?i)^(?:paper (?:first )?(?:delivered|presented)|first published|originally published|reprinted from)\b', text):
        return bool(re.search(r'(?i)\b(?:conference|published|press|journal|reprinted)\b', text))
    # 姓氏, 名字/首字母 ... 年份。对年份距离和句法作约束，排除普通叙述。
    author = re.match(r"^[A-ZÀ-ÖØ-Þ][\w’'-]+(?:\s+[A-ZÀ-ÖØ-Þ][\w’'-]+){0,2},\s+[A-ZÀ-ÖØ-Þ][\w.’'-]*", text)
    publication = re.search(r'(?i)\b(?:press|publisher|journal|vol\.|pp\.|doi\b)|https?://doi\.', text)
    after_year = text[year.end():]
    # A narrative parenthetical reference can contain pages, further citations,
    # or brackets before its closing parenthesis and reporting verb.
    opening=text.rfind('(',0,year.start())
    if opening>=0:
        depth=0
        for i in range(opening,len(text)):
            if text[i]=='(':depth+=1
            elif text[i]==')':
                depth-=1
                if depth==0:
                    if re.match(r'\s*,?\s*(?:argu\w*|noted?|suggest\w*|show\w*|explain\w*|'
                                r'discuss\w*|observ\w*|claim\w*|writ\w*|wrote|demonstrat\w*|'
                                r'stat\w*|conclud\w*|made|make\w*|creat\w*|link\w*|worked?|'
                                r'found|find\w*|propos\w*|emphasiz\w*|undersell\w*|had|has|'
                                r'was|were|is|are|could|would|did)\b',text[i+1:]):
                        return False
                    break
    # 出版信息之后继续解释或致谢的注释不是纯书目，必须翻译整段。
    if re.search(r'(?i)[.)]\s+(?:this|these|that|those|I|we|he|she|they|it|see|for|however|also|in fact)\b', after_year):
        return False
    if re.match(r'(?i)^[\s)\]]*(?:argues?|notes?|suggests?|shows?|explains?|discusses?|observes?|claims?|writes?|demonstrates?|states?)\b',after_year):
        return False
    dated_citation = year.start()<180 and re.match(r'[\s)\]]*[.,:]',after_year)
    if author and (dated_citation or publication):
        return True
    # Annual Reviews uses surname + compact initials, without a comma: "Adger WN. 2006. ...".
    compact_author = re.match(r"^[A-ZÀ-ÖØ-Þ][\w’'-]+\s+(?:[A-Z]\.?(?:\s*|$)){1,4}(?=[.,;\s])", text)
    corporate_author = re.match(r'^[A-Z]{2,12}\.\s+(?:1[5-9]\d{2}|20\d{2})\b', text)
    if ((compact_author or corporate_author) and dated_citation and year.start()<180
            and re.match(r'[\s)\]]*[.,:]\s*[A-ZÀ-ÖØ-Þ“‘\"\x27]', after_year)):
        return True
    # 编号书目可使用全名，需同时具备明确出版字段；说明性引导词不算作者。
    full_name = re.match(r'^[A-Z][a-z]+(?:\s+(?:[A-Z]\.|[A-Z][a-z]+)){1,4},\s', text)
    return bool(full_name and publication and re.match(r'[A-Z“‘\"\x27]',text[full_name.end():]))


def reference_mask(blocks, note_indices=()):
    """返回逐块保护标记，标题层级内持续生效；独立脚注单独判断。"""
    active, level = False, None
    result = []
    for index, block in enumerate(blocks):
        if block.strip() == SECTION_BREAK:
            active, level = False, None
            result.append(True)
            continue
        title = is_reference_heading(block)
        heading = re.match(r'^\s*(#{1,6})\s+', block)
        standalone = is_bibliography_entry(block)
        if index in note_indices:
            result.append(standalone)
            continue
        if title and reference_section_start(blocks, index):
            active = True
            level = len(heading[1]) if heading else None
            result.append(True)
            continue
        if block.startswith('> [!'):
            result.append(standalone)
            continue
        # 长篇论述不能仅因之前出现过书目标题就一直免译。
        if active and not (standalone or bibliography_entry_start(block)) and len(bibliography_text(block)) >= 300:
            active, level = False, None
        if active and heading:
            key = heading_key(block)
            subsection = key in REFERENCE_SUBHEADINGS or bool(re.fullmatch(r'[a-z](?:[-–—][a-z])?',key))
            if not subsection and not standalone and (level is None or len(heading[1]) <= level):
                active, level = False, None
        elif active and re.fullmatch(r'(?i)(?:appendix(?:\s+[A-Z0-9]+)?|conclusions?|introduction|abstract|(?:an?\s+)?afterword|preface|notes|endnotes|chapter\s+\d+.*)', heading_text(block)):
            active, level = False, None
        result.append(active or standalone)
    return result


def reference_section_start(blocks, index):
    """书目标题须有后文佐证；目录条目不能开启全篇免译。也可用于 PDF 行。"""
    if not is_reference_heading(blocks[index]):
        return False
    following = []
    dated_starts = 0
    for block in blocks[index+1:index+9]:
        if block.strip() == SECTION_BREAK:
            break
        text = heading_text(block)
        if not text or re.fullmatch(r'[\divxlcdm]+', text):
            continue
        if re.match(r'(?i)^(?:index|contents|table of contents|(?:an?\s+)?afterword|appendix|notes|endnotes)\b', text):
            return False
        following.append(block)
        dated_starts += bibliography_entry_start(block)
        if dated_starts>=2:
            return True
        if len(following) == 1:
            if is_bibliography_entry(block) or heading_key(block) in REFERENCE_SUBHEADINGS:
                return True
            if len(bibliography_text(block)) >= 300:
                return False
        # PDF 的作者、年份和出版字段可能被拆成多行。
        if is_bibliography_entry(' '.join(following)):
            return True
    # 显式 Markdown 章节保留兼容性，但仍须通过上述目录和长正文排除。
    return bool(re.match(r'^\s*#{1,6}\s+', blocks[index]))
