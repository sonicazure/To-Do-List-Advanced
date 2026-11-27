"""Markdown 分块与题录识别；只处理文本和页码映射。"""
import re
from heading_rules import HEADING_WORD_RE, heading_continues, join_heading_text
from reference_rules import SECTION_BREAK, is_reference_heading
from epigraph_rules import split_epigraph_blocks

STRUCTURE_RE = re.compile(r"^\s*(#{1,6}\s|\||[-*+]\s|\d+[.)]\s|!\[|```|>)")


FRONT_MATTER_LABELS = {
    "title": ("标题", "Title"),
    "author": ("作者", "Author"),
    "source": ("来源", "Source"),
    "doi": ("DOI", "DOI"),
    "link": ("链接", "Link"),
    "publisher": ("出版方", "Publisher"),
    "abstract": ("摘要", "Abstract"),
}


def front_matter(blocks: list, pages_of: list, note_indices=()) -> tuple:
    """识别首页封面题录 → (items: {块序号: [(角色, 文本), ...]}, drops: {块序号})。
    保守策略：只有识别出 JSTOR 引文/来源行/DOI 等封面特征时才做标注，
    认不出封面类型的文档（如整页 OCR 的网页截图）原样保留。"""
    if not pages_of:
        return {}, set()
    first_pg = min((min(pg) for pg in pages_of if pg), default=None)
    if first_pg is None:
        return {}, set()  # Only intentionally excluded material was selected.
    zone = []
    for i, pg in enumerate(pages_of):
        if i in note_indices or blocks[i].startswith('> [!'):
            break
        if first_pg not in pg:
            break
        zone.append(i)
        if len(blocks[i]) >= 250:  # 摘要候选块之后不再扫描
            break
    # 摘要常排在正文第一页（封面页的下一页）开头：把紧随封面区的长块也纳入识别区
    nxt = len(zone)
    if zone and nxt < len(blocks) and nxt not in note_indices and len(blocks[nxt]) >= 250:
        zone.append(nxt)
    items, drops = {}, set()
    source_text = ""

    def is_url(s: str) -> bool:
        return bool(re.fullmatch(r"(https?://|www\.)\S+", s.strip()))

    j = 0
    while j < len(zone):
        i = zone[j]
        b = blocks[i].strip()
        m = re.match(r"(?is)^(?P<title>.*?)\s+Author\(s\):\s*(?P<author>.*?)"
                     r"\s+Source:\s*(?P<source>.*?)\s+Published by:\s*(?P<pub>.*)$", b)
        if m:  # JSTOR 合并引文行：拆成 标题/作者/来源/出版方
            items[i] = [("title", m.group("title")), ("author", m.group("author")),
                        ("source", m.group("source")), ("publisher", m.group("pub"))]
            source_text = m.group("source")
            j += 1
            continue
        if re.match(r"(?i)^the online version", b):
            drops.add(i)  # “本文在线版本见…”引导语，由链接标签取代
            if j + 1 < len(zone) and is_url(blocks[zone[j + 1]]):
                items[zone[j + 1]] = [("link", blocks[zone[j + 1]].strip())]
                j += 1
            j += 1
            continue
        m = re.match(r"(?i)^published by:?\s*(.*)$", b)
        if m:
            rest = m.group(1).strip()
            if rest:
                items[i] = [("publisher", rest)]
            else:
                drops.add(i)
                if j + 1 < len(zone) and is_url(blocks[zone[j + 1]]):
                    items[zone[j + 1]] = [("publisher", blocks[zone[j + 1]].strip())]
                    j += 1
            j += 1
            continue
        m = re.match(r"(?i)^stable url:\s*(\S+)", b)
        if m:
            items[i] = [("link", m.group(1))]
            j += 1
            continue
        if is_url(b):
            if re.search(r"(?i)(jstor\.org/terms|/terms\b)", b):
                drops.add(i)  # JSTOR 条款链接，无关
            elif re.fullmatch(r"https?://[^/]+", b):
                drops.add(i)  # 期刊首页裸域名，冗余
            else:
                items[i] = [("link", b)]
            j += 1
            continue
        m = re.match(r"(?i)^doi[:.]?\s*(\S+)", b)
        if m:
            items[i] = [("doi", m.group(1))]
            j += 1
            continue
        if (re.search(r"\b(19|20)\d{2}\b", b) and (";" in b or "Vol" in b)
                and len(b) < 160):
            items[i] = [("source", b)]
            source_text = b
            j += 1
            continue
        j += 1

    if not items:
        return {}, set()
    roles_so_far = [r for it in items.values() for r, _ in it]
    for i in zone:
        if i in items or i in drops:
            continue
        b = blocks[i].strip()
        if re.match(r'^#{1,6}\s+',b):
            continue
        if source_text and b in source_text:
            drops.add(i)  # 期刊名单独行，已并入来源
            continue
        words = b.split()
        authorish = (1 <= len(words) <= 5
                     and not re.search(r'[.!?;:,"“”()0-9]', b)
                     and all(w[0].isupper() for w in words if w[0].isalpha()))
        if "title" not in roles_so_far:
            if 12 <= len(b) < 250 and len(words) >= 2 and not authorish:
                items[i] = [("title", b)]
                roles_so_far.append("title")
                continue
        elif "author" not in roles_so_far and authorish:
            items[i] = [("author", b)]
            roles_so_far.append("author")
            continue
        if len(b) >= 250 and "abstract" not in roles_so_far:
            items[i] = [("abstract", b)]
            roles_so_far.append("abstract")
    return items, drops


def split_blocks(md: str, merge_wrapped_headings=False) -> list:
    front = re.match(r'\A---\r?\n.*?\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)', md, re.S)
    if front:
        return [front.group().strip()] + split_blocks(md[front.end():], merge_wrapped_headings)
    blocks, buf, fence = [], [], None
    last_heading, blank_after_heading = None, False
    for line in md.splitlines():
        marker = re.match(r'^\s*(`{3,}|~{3,})(.*)$', line)
        if marker and fence is None:
            if buf:
                blocks.append('\n'.join(buf))
                buf = []
            last_heading = None
            fence = (marker[1][0], len(marker[1]))
            buf.append(line)
            continue
        if fence:
            buf.append(line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= fence[1] and not marker[2].strip():
                blocks.append('\n'.join(buf))
                buf, fence = [], None
            continue
        if not line.strip():
            if buf:
                blocks.append("\n".join(buf))
                buf = []
                last_heading = None
            if last_heading:
                blank_after_heading = True
            continue
        heading = re.match(r'^\s*(#{1,6})\s+(\S.*)$', line)
        if heading or is_reference_heading(line):
            if buf:
                blocks.append('\n'.join(buf))
                buf = []
                last_heading = None
            level, title = (len(heading[1]), heading[2].strip()) if heading else (None, None)
            if (merge_wrapped_headings and last_heading == level and level is not None
                    and heading_continues(re.sub(r'^#{1,6}\s+', '', blocks[-1]),
                                          title, not blank_after_heading)):
                blocks[-1] = join_heading_text(blocks[-1],title)
            else:
                blocks.append(line)
            last_heading, blank_after_heading = level, False
            continue
        if buf and not STRUCTURE_RE.match(buf[0]) and re.fullmatch(r'\s*(?:={3,}|-{3,})\s*',line):
            level=1 if line.strip().startswith('=') else 2
            blocks.append('#'*level+' '+' '.join(value.strip() for value in buf))
            buf=[];last_heading=level;blank_after_heading=False
            continue
        if (merge_wrapped_headings and last_heading and not blank_after_heading
                and not STRUCTURE_RE.match(line) and not re.match(r'^\s*(?:\[\^|<)',line)
                and (blocks[-1].endswith(('  ','\\'))
                    or heading_continues(re.sub(r'^#{1,6}\s+','',blocks[-1]),line.strip(),True))):
            blocks[-1]=join_heading_text(blocks[-1].rstrip('\\'),line.lstrip())
            continue
        last_heading = None
        if buf and line.lstrip().startswith("|") != buf[-1].lstrip().startswith("|"):
            blocks.append("\n".join(buf))
            buf = []
        buf.append(line)
    if buf:
        blocks.append("\n".join(buf))
    return blocks
