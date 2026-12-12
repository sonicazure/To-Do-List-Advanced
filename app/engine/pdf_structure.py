"""PDF 文本结构：清理重复内容、还原自然段并绑定脚注。"""
import re
from url_rules import DOI_RE, EXPLICIT_URL_RE, join_url_rows
from collections import Counter
from statistics import median
from heading_rules import HEADING_WORD_RE, heading_continues, join_heading_text, wrapped_word_continues
from reference_rules import SECTION_BREAK, is_reference_heading, reference_section_start, is_bibliography_entry, bibliography_entry_start
from markdown_blocks import STRUCTURE_RE
from translation_rules import classical_locator
from citation_rules import continues_citation, ENDNOTES_HEADING, ENDNOTE_ENTRY, ENDNOTE_SPACE_ENTRY
from epigraph_rules import (quote_opens, explicit_attribution, layout_attribution, split_inline_attribution)

BOILERPLATE = [
    r"JSTOR is a not-for-profit",
    r"Your use of the JSTOR archive",
    r"collaborating with JSTOR to digitize",
    r"This content downloaded from",
    r"All use subject to",
    r"Terms & Conditions of Use",
    r"accepted for inclusion in",
    r"Recommended Citation",
    r"Additional services and information",
    r"this article cites \d+ articles",
    r"Social Science Collections",
    r"send all new manuscript submissions",       # 期刊编辑部公告
    r"mailing list",                              # 网页"订阅/相关文章"尾巴
    r"Posts\s*in\s*This\s*Series",                # 网页"本系列文章"尾巴
]


BOILER_RE = re.compile("|".join(BOILERPLATE), re.IGNORECASE)


LINE_JUNK = [
    r"^\s*\d{1,2}/\d{1,2}/\d{4}[,\s]",          # 浏览器打印时间戳
    r"^\s*\d{1,3}\s*/\s*\d{1,3}\s*$",           # 页码分数 1/7
    r"^[A-Za-z\-]+\s+\d{1,3}\s*/\s*\d{1,3}\s*$",  # 折行 URL 尾部+页码
    r"^\s*Downloaded from\b",                   # SAGE 下载声明
    r"^\s*JOURNAL OF\b.*\bVol\.",               # SAGE 刊名页脚
    r"^\s*(Email Alerts|Subscriptions|Reprints|Permissions)\s*[:：]",
    r"^\s*Citations?\s*\(this article",
    r"SAGE Journals Online and HighWire",
    r"^[A-Z][A-Za-z]+( [A-Za-z]+)* \d+ \(\d{4}\), \d+-\d+\.?$",  # 刊名页脚
    r"collaborating with JSTOR|preserve and extend access",  # JSTOR 数字化声明折行
    r"^to History in Africa\.?$",
]


LINE_JUNK_RE = re.compile("|".join(LINE_JUNK), re.IGNORECASE)


def _norm(line: str) -> str:
    return re.sub(r"[^a-z]", "", line.lower())


def drop_repeated(pages_text: list) -> set:
    """返回应删除行的归一化集合（跨页重复行）。"""
    npages = len(pages_text)
    counts = {}
    for lines in pages_text:
        seen = set()
        for ln in lines:
            n = _norm(ln)
            if len(n) >= 6:
                seen.add(n)
        for n in seen:
            counts[n] = counts.get(n, 0) + 1
    thresh = max(3, int(npages * 0.3))
    return {n for n, c in counts.items() if c >= thresh}


_JUNK_LINE_RE = re.compile(r"^\s*(JSTOR|Cambridge University Press)\s*$", re.IGNORECASE)


def is_junk(text: str, drop_norm: set) -> bool:
    return (
        _norm(text) in drop_norm
        or re.fullmatch(r"\s*\d{1,4}\s*", text) is not None
        or _JUNK_LINE_RE.match(text) is not None
        or LINE_JUNK_RE.search(text) is not None
    )


SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


NOTE_START = re.compile(r"^\s*(?:⟦(?P<tag>[^⟧]+)⟧|\[(?P<bracket>\d{1,3})\]|(?P<super>[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|(?P<num>\d{1,3})(?:[.)]\s*|\s+|(?=[A-Za-z]))|(?P<symbol>[*†‡]+)\s*)(?P<text>.*)$")


def normalize_marker(value):
    return value.translate(SUPERSCRIPTS).strip()


def explicit_note_start(text):
    return bool(re.match(r'^\s*(?:⟦[^⟧]+⟧|\[\d{1,3}\]|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡]+)',text))


def note_start(text):
    if re.match(r'^\s*\d{1,4}f{1,2}(?=[\s,;:.)\]])',text):
        return None  # A page locator such as 195f is not note number 195.
    m = NOTE_START.match(text)
    if not m:
        return None
    mark = next(m.group(k) for k in ("tag", "bracket", "super", "num", "symbol") if m.group(k))
    return normalize_marker(mark), m.group("text").strip()


def marker_pattern(mark, allow_flattened=True):
    escaped = re.escape(mark)
    supers = mark.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))
    variants = [r"⟦" + escaped + r"⟧", r"\[" + escaped + r"\]"]
    if supers != mark:
        variants.append(r"(?<![⁰¹²³⁴⁵⁶⁷⁸⁹])" + supers + r"(?![⁰¹²³⁴⁵⁶⁷⁸⁹])")
    if mark.isdigit() and allow_flattened:
        # OCR 常把上标压平：只接受词尾或句末标记，不把日期、页码、数量当注号。
        variants.append(r"(?<=[A-Za-z.,;!?，。；！？)])" + escaped + r"(?![\w])")
        variants.append(r"(?<=[.!?])\s+" + escaped + r"(?![\w])")
    elif not mark.isdigit():
        variants.append(r"(?<!\*)" + escaped + r"(?!\*)")
    return re.compile("|".join(variants))


def split_body_footnotes(pages: list, do_fn: bool) -> tuple:
    """页底位置 + 注号 + 小字/间距/正文匹配，适用于原生文本和 OCR 坐标。"""
    # Running heads were already removed by pdf_margins using geometry, font
    # and page-number evidence. A second frequency-only pass could erase a
    # legitimate repeated sentence at the top of a page.
    from pdf_layout import document_body_size
    doc_body = document_body_size(pages)
    body_pages, fn_pages, physical_notes = [], {}, {}
    for rows in pages:
        clean = [r for r in rows if r.get('caption') or not is_junk(r["t"], set())]
        previous_notes = physical_notes.get(clean[0]['p']-1, []) if clean else []
        continuation = previous_notes and not re.search(r'[.!?。！？][”’"\x27)\]]*$', previous_notes[-1]['t'].strip())
        from pdf_layout import reading_order
        ordered = reading_order(clean)
        columns = list(dict.fromkeys(r.get('column') for r in ordered))
        note_ids = set()
        foot = []
        for column in columns:
            region = [r for r in ordered if r.get('column') == column]
            ruled=next((i for i,r in enumerate(region) if r.get('footnote_top') is not None),None)
            if do_fn and ruled is not None:
                foot.extend(region[ruled:]);note_ids.update(id(v) for v in region[ruled:])
                continue
            from pdf_layout import page_metrics
            body_size = page_metrics(region, doc_body=doc_body)[0]
            prose_gaps = [
                b['y'] - a['y'] for a, b in zip(region, region[1:])
                if 2 < b['y'] - a['y'] < 80
                and abs(a.get('text_size', a['s']) - body_size) <= max(.8, .15 * body_size)
                and abs(b.get('text_size', b['s']) - body_size) <= max(.8, .15 * body_size)
            ]
            gaps = prose_gaps or [b['y']-a['y'] for a,b in zip(region,region[1:]) if 2 < b['y']-a['y'] < 80]
            gap = median(gaps) if gaps else 14
            body_left = min((v['x'] for v in region if len(v['t']) > 35 and not v.get('heading') and not v.get('caption')), default=0)
            seen_ref_or_endnote = False
            for i, r in enumerate(region):
                if i > 0 and (is_reference_heading(region[i - 1]['t']) or ENDNOTES_HEADING.fullmatch(region[i - 1]['t'].strip())):
                    seen_ref_or_endnote = True
                if not do_fn or i == 0 or r['y'] < .28*r['ph'] or seen_ref_or_endnote:
                    continue
                if any(v.get('heading') for v in region[i:]):
                    continue
                mark = note_start(r['t'])
                # Detect each column separately so a left-column footnote cannot eat right-column prose.
                tail_ids = {id(v) for v in region[i:]}
                before = ' '.join(v['t'] for v in ordered if id(v) not in tail_ids)
                matched = bool(mark and marker_pattern(mark[0]).search(before))
                tail_sizes = [v.get('text_size', v['s']) for v in region[i:]]
                small = median(tail_sizes) < .92*body_size
                separated = r['y']-region[i-1]['y'] > 1.45*gap
                # Small numbered quotations/lists are not footnotes merely
                # because they occur low on a page. Require a body marker, an
                # explicit superscript/bracket marker, or an unmistakable bottom
                # footnote zone (much smaller font to page bottom + dotted note number)
                # when OCR corrupted inline superscripts into quotes/asterisks/degree signs.
                explicit=explicit_note_start(r['t'])
                has_body_above = any(
                    not v.get('heading') and not v.get('caption')
                    and v.get('text_size', v['s']) >= .88 * body_size
                    for v in region[:i]
                )
                at_margin_left = (not body_left) or (r['x'] <= body_left + 26)
                dotted_num = re.match(r"^\s*(\d{1,3})\.\s+\S", r['t'])
                typographic_note = bool(
                    has_body_above and at_margin_left and r['y'] >= .38 * r['ph']
                    and (separated or r['y'] - region[i-1]['y'] > 1.28 * gap)
                    and median(tail_sizes) < .86 * body_size
                    and max(tail_sizes) < .91 * body_size
                    and dotted_num and not (1400 <= int(dotted_num[1]) <= 2099)
                )
                orphan_cont = bool(
                    previous_notes and has_body_above and at_margin_left and r['y'] >= .60 * r['ph']
                    and r['y'] - region[i-1]['y'] > 1.75 * gap
                    and median(tail_sizes) < .83 * body_size
                    and max(tail_sizes) < .88 * body_size
                    and not r.get('heading') and not r.get('caption')
                    and (continuation or r['t'].lstrip()[:1].islower())
                )
                if (mark and (matched or explicit) and
                        ((small and (separated or matched)) or (matched and separated))) or typographic_note or (
                        continuation and at_margin_left and small and separated and not r.get('heading')
                        and r.get('text_size',r['s'])<.88*body_size) or orphan_cont:
                    foot.extend(region[i:]);note_ids.update(tail_ids)
                    break
        body_pages.append([r for r in ordered if id(r) not in note_ids])
        if foot:
            physical_page=foot[0]['p']
            previous_text=' '.join(v['t'] for v in previous_notes)
            citation_continues=bool(previous_notes and not explicit_note_start(foot[0]['t'])
                                    and continues_citation(previous_text,foot[0]['t']))
            if continuation or citation_continues or (previous_notes and foot and foot[0].get('footnote_top') is not None
                                                     and not note_start(foot[0]['t'])):
                while foot and (not note_start(foot[0]['t']) or
                                (not explicit_note_start(foot[0]['t'])
                                 and (continues_citation(' '.join(v['t'] for v in previous_notes),foot[0]['t'])
                                      or (previous_notes and not re.search(r'[.!?。！？][”"\x27)]?$',previous_notes[-1]['t'].strip())
                                          and foot[0]['x']<=min(v['x'] for v in foot)+3)))):
                    previous_notes.append(foot.pop(0))
            if foot:
                fn_pages[foot[0]["p"]] = foot
                physical_notes[physical_page]=foot
                # 隐藏 OCR 层把标题上标 * 识别成孤立右引号：仅在同页唯一星号脚注佐证时恢复。
                if note_start(foot[0]['t']) and note_start(foot[0]['t'])[0]=='*':
                    candidates=[r for r in body_pages[-1] if r.get('heading') and r.get('ocr_layer')
                                and r['t'].endswith(('’', "'")) and not re.search(r'[‘“\"]',r['t'])]
                    if len(candidates)==1 and not any('*' in r['t'] for r in body_pages[-1]):
                        candidates[0]['t']=candidates[0]['t'][:-1]+'⟦*⟧'
            elif previous_notes:
                physical_notes[physical_page]=previous_notes
    return body_pages, fn_pages


def without_note_marks(text):
    text = re.sub(r'(?:⟦[^⟧]+⟧|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\[\d{1,3}\])\s*$', '', text).rstrip()
    # OCR 会把句末上标注号认作注册号、度号或引号；这里只用于判断段落是否结束。
    return re.sub(r'(?<=[.!?"”’)])(?:[\d\x27"’*®°~]+)$', '', text)


def join_rich(body_pages: list, *, preceding=None) -> tuple:
    """带坐标拼接：缩进/行距还原自然段，跨页接续，参考文献逐条独立。"""
    from pdf_layout import reading_order, mark_endnote_regions, mark_lineated_text, mark_quote_regions, same_heading_group
    body_pages = join_url_rows([reading_order(rows) for rows in body_pages])
    body_pages = mark_endnote_regions(body_pages)
    body_pages = mark_quote_regions(body_pages)
    # OCR 有时把题记末尾的闭引号和署名识别成同一行。
    body_pages = [[dict(r, t=part) for r in rows
                   for part in (split_inline_attribution(r['t']) or (r['t'],))]
                  for rows in body_pages]
    mark_lineated_text(body_pages, preceding)
    pinfo = {}
    for recs in body_pages:
        if not recs:
            continue
        xs = Counter(round(r["x"] / 4) for r in recs)
        body_x = xs.most_common(1)[0][0] * 4
        ys = [r["y"] for r in recs]
        gaps = [b - a for a, b in zip(ys, ys[1:]) if 2 < b - a < 120]
        lens = sorted(len(r["t"].strip()) for r in recs if r["t"].strip())
        p90 = lens[int(len(lens) * 0.9)] if lens else 80  # 页内行宽 P90：两端对齐排版下段末短行的判定基准
        pinfo[recs[0]["p"]] = (body_x, median(gaps) if gaps else 14.0, p90)

    rows = [r for page in body_pages for r in page]
    texts = [r['t'] for r in rows]
    reference_starts = {id(r) for i, r in enumerate(rows) if reference_section_start(texts, i)}
    blocks, pages_of = [], []
    buf, bpages, prev, in_refs, pend, quoted = "", set(), None, False, False, False
    last_title, last_title_kind = None, None
    last_endnote_num = None
    caption_pages={rows[0]['p'] for rows in body_pages if rows and all(r.get('caption') for r in rows)}
    deferred_captions=[]

    def adjacent(a,b):
        return b>a and all(page in caption_pages for page in range(a+1,b))

    def word_wrap(previous, text):
        return bool(prev and previous.endswith('-') and (
            wrapped_word_continues(previous,text) or prev.get('soft_hyphen') and text[:1].isalpha()))

    def join_word(previous, text):
        # A chain already made of complete hyphenated words may wrap at one
        # of its printed hyphens. A discretionary hyphen is always removed.
        if not prev.get('soft_hyphen') and re.search(r'[^\W\d_]+(?:-[^\W\d_]+){2,}-$',previous):
            return previous+text
        return previous[:-1]+text

    def emit_captions(rows):
        blocks.append(' '.join(r['t'].strip() for r in rows))
        pages_of.append({r['p'] for r in rows})

    def flush():
        nonlocal buf, bpages, quoted
        if buf:
            blocks.append('> '+buf if quoted else buf)
            pages_of.append(set(bpages))
            buf, bpages, quoted = "", set(), False
        for captions in deferred_captions:emit_captions(captions)
        deferred_captions.clear()

    for recs in body_pages:
        if recs and recs[0]['p'] in caption_pages:
            # Full-page illustrations can interrupt a paragraph. Place the
            # caption after that paragraph, not between its two sentence halves.
            if buf:deferred_captions.append(recs)
            else:emit_captions(recs)
            continue
        if recs and prev is not None and recs[0]["p"] > prev["p"] + 1 and not adjacent(prev['p'],recs[0]['p']):
            flush()
            prev, pend = None, False
        idx_r = 0
        while idx_r < len(recs):
            r = recs[idx_r]
            if r.get('caption'):
                cg = r.get('caption_group')
                cap_rows = [r]
                idx_r += 1
                while idx_r < len(recs) and recs[idx_r].get('caption') and (cg is None or recs[idx_r].get('caption_group') == cg):
                    cap_rows.append(recs[idx_r])
                    idx_r += 1
                # 半页插图图注若遇上方未结束的跨页句子或断词，暂存到当前自然段结束后再输出，绝不拦腰劈断句子
                if buf and not re.search(r'[.!?。！？]["”’\x27)\]]*$', without_note_marks(buf)):
                    deferred_captions.append(cap_rows)
                else:
                    flush()
                    emit_captions(cap_rows)
                    prev, pend = None, False
                    last_title, last_title_kind = None, None
                continue
            idx_r += 1
            if in_refs:
                r['quote'] = False
                r.pop('hard_line',None)
            st = r["t"].strip()
            if not st:
                continue
            if r.get('endnote'):
                entry = ENDNOTE_ENTRY.match(st)
                if not entry:
                    space_entry = ENDNOTE_SPACE_ENTRY.match(st)
                    if space_entry:
                        cand_num = int(space_entry[1])
                        at_boundary = (
                            not prev or not prev.get('endnote')
                            or not buf
                            or cand_num == 1
                            or (last_endnote_num is not None and last_endnote_num < cand_num <= last_endnote_num + 5)
                            or bool(re.search(r'[.!?。！？]["”’)\]]*$', without_note_marks(buf)))
                        )
                        if at_boundary and not (buf and word_wrap(buf, st)):
                            entry = space_entry
                if entry or not prev or not prev.get('endnote'):
                    flush()
                if entry:
                    last_endnote_num = int(entry[1])
                    st = f'[{entry[1]}] ' + st[entry.end():]
                if buf and word_wrap(buf, st):
                    buf = join_word(buf, st)
                else:
                    buf = (buf + ' ' + st).strip()
                bpages.add(r['p'])
                prev, pend = r, False
                continue
            if prev is not None and prev.get('endnote'):
                flush()
                prev, pend = None, False
                last_endnote_num = None
            if r.get('quote_label'):
                flush()
                blocks.append('> '+st)
                pages_of.append({r['p']})
                prev,pend=None,False
                continue
            if not in_refs and r.get('hard_line'):
                if r['stanza_start']:
                    flush()
                buf += ('  \n> ' if buf else '') + st
                bpages.add(r['p'])
                quoted = True
                prev, pend = r, False
                last_title, last_title_kind = None, None
                continue
            if prev is not None and prev.get('hard_line'):
                flush()
                prev, pend = None, False
            # A wrapped "1992) ..." is citation text, not list item 1992).
            # Keep the surrounding quote style even if the year uses another font.
            citation_continuation = bool(
                buf and prev is not None and not in_refs
                and not r.get('heading') and not r.get('byline')
                and prev.get('column') == r.get('column')
                and (r['p'] == prev['p'] and (0 <= r['y']-prev['y'] <= 2.2*pinfo[r['p']][1] or bool(deferred_captions))
                     or adjacent(prev['p'],r['p']))
                and continues_citation(buf, st))
            word_continuation = bool(
                buf and prev is not None and not r.get('heading') and not r.get('byline')
                and not r.get('chinese_layout')
                and (adjacent(prev['p'],r['p']) or (r['p']==prev['p']
                     and prev.get('column')==r.get('column')
                     and (0<=r['y']-prev['y']<=2.2*pinfo[r['p']][1] or bool(deferred_captions))))
                and word_wrap(buf,st))
            text_continuation = citation_continuation or word_continuation
            if text_continuation:
                r = dict(r, quote=quoted)
            # 括号中的卷章节号常换行，罗马数字不能被当作全大写标题。
            if (buf.endswith('/') and buf.count('(') > buf.count(')')
                    and classical_locator(st) and prev is not None
                    and prev['p'] == r['p'] and prev.get('column') == r.get('column')
                    and 0 <= r['y'] - prev['y'] <= 2.2*pinfo[r['p']][1]):
                buf += st
                bpages.add(r['p'])
                flush()
                prev, pend = None, False
                last_title, last_title_kind = None, None
                continue
            if buf and bool(r.get('quote')) != quoted:
                flush()
            if r.get('byline'):
                flush();blocks.append(st);pages_of.append({r['p']})
                last_title,last_title_kind=None,None
                prev,pend=None,False
                continue
            if r.get('caption'):
                flush();blocks.append(st);pages_of.append({r['p']})
                prev,pend=None,False
                last_title,last_title_kind=None,None
                continue
            if re.fullmatch(r'[A-Za-z](?:[ \t]+[A-Za-z]){1,15}',st):
                flush();blocks.append(st);pages_of.append({r['p']})
                prev,pend=None,False
                last_title,last_title_kind=None,None
                continue
            if r.get('heading'):
                flush()
                if (last_title_kind == r['heading'] and last_title
                        and not r.get('separate_heading')
                        and not is_reference_heading(st)
                        and same_heading_group(last_title, r, pinfo[r['p']][1])):
                    blocks[-1] = join_heading_text(blocks[-1],st)
                    pages_of[-1].add(r['p'])
                else:
                    blocks.append('#'*r['heading']+' '+st)
                    pages_of.append({r['p']})
                last_title, last_title_kind = r, r['heading']
                prev, pend, in_refs = None, False, id(r) in reference_starts
                continue
            body_x, med, p90 = pinfo.get(r["p"], (0, 14.0, 80))
            body_x = r.get('quote_left',r.get('flow_left',body_x))
            if r.get('chinese_layout'):
                # 中文归档已按整行坐标确定段首，不再套用英文短行、句点及缩进规则。
                # 保留原行文本在缓冲区中的连续子串，供按页脚注匹配使用。
                if r.get('break_before') or r.get('standalone'):
                    flush()
                buf = (buf + ' ' + st).strip()
                bpages.add(r['p'])
                if r.get('standalone'):
                    flush()
                prev, pend = r, False
                last_title, last_title_kind = None, None
                continue
            if not word_continuation and (HEADING_WORD_RE.match(st) or is_reference_heading(st)):
                last_title, last_title_kind = None, None
                flush()
                blocks.append(st)
                pages_of.append({r["p"]})
                in_refs = id(r) in reference_starts
                prev = None
                continue
            # 题记的署名/出处必须另起一块；下一则引语或正文也从新块开始。
            quote_context = bool(buf and (quoted or quote_opens(buf)))
            if (not in_refs and quote_context
                    and (explicit_attribution(st)
                         or (prev is not None
                             and layout_attribution(st, prev['x'], r['x'],
                                                    prev['t'], quoted and bool(r.get('quote')))))):
                last_title, last_title_kind = None, None
                quoted = True
                flush()
                blocks.append('> ' + st)
                pages_of.append({r['p']})
                prev, pend = None, False
                continue
            letters = [c for c in st if c.isascii() and c.isalpha()]
            if (len(letters) >= 3 and not any(c.islower() for c in letters)
                    and not re.search(r'[\u3400-\u4dbf\u4e00-\u9fff]', st)
                    and not in_refs):
                # 连续、对齐的全大写标题行合为一块；仍与正文分开。
                flush()
                if (last_title_kind == 'caps' and last_title
                        and same_heading_group(last_title, r, med * .82)):
                    blocks[-1] += ' ' + st
                    pages_of[-1].add(r['p'])
                else:
                    blocks.append(st)
                    pages_of.append({r["p"]})
                last_title, last_title_kind = r, 'caps'
                prev = None
                continue
            last_title, last_title_kind = None, None
            if not buf and (EXPLICIT_URL_RE.fullmatch(st) or DOI_RE.fullmatch(st)):
                # Independently printed addresses are kept as fixed text.
                flush()
                blocks.append(st)
                pages_of.append({r["p"]})
                prev = None
                continue
            m_list = None if text_continuation else re.match(r"^\s*(?:[-*+]|\d+[.)])\s", st)
            if STRUCTURE_RE.match(st) and not m_list and not text_continuation:
                flush()
                blocks.append(st)
                pages_of.append({r["p"]})
                prev = None
                continue
            if m_list:
                flush()  # 列表/编号项：自成新段开头，后续续行拼入
            if pend:
                # 段末短行延迟裁决：下一行小写开头说明句子未结束（引语/缩写等），不切开
                if not text_continuation and not (st[0].islower() and not m_list):
                    flush()
                pend = False
            new_para = False
            if buf and prev is not None and not text_continuation:
                if prev.get('column') is not None and r.get('column') is None:
                    new_para = True
                if in_refs:
                    if is_bibliography_entry(st) or bibliography_entry_start(st):
                        new_para = True
                    # 参考文献条目模式：上行结束 + 本行含年份或以 -- 开头 → 新条目
                    if (re.search(r'[.!?"”)\]]$', without_note_marks(buf))
                            and (re.search(r"(19|20)\d{2}", st[:60]) or st.startswith(("--", "---")))):
                        new_para = True
                else:
                    indented = r["x"] >= body_x + 6
                    prev_indented = prev["x"] >= body_x + 6 and prev["p"] == r["p"]
                    if (not buf.endswith("-") and not r.get("ocr")
                            and indented and not prev_indented
                            and re.search(r'[.!?"”’)\]:;]$', without_note_marks(buf))):
                        new_para = True  # 首次进入缩进且上段完整结束 → 新自然段（块引内不再重复切）
                    elif (prev["p"] == r["p"] and prev["y"] > 0
                          and r["y"] - prev["y"] > (2.2 if r.get("ocr") else 1.5) * med
                          and (re.search(r'[.!?"”’)\]]$', without_note_marks(buf)) or r.get('ocr_layer'))
                          and not st[0].islower()):
                        new_para = True  # 段间距 → 新自然段（上句须完整结束且本行非小写续句；OCR 页阈值放宽）
            if new_para or (r.get('break_before') and not text_continuation):
                flush()
            if buf:
                if word_continuation:
                    buf = join_word(buf,st)
                else:
                    buf += " " + st
            else:
                buf = st
                quoted = bool(r.get('quote'))
            bpages.add(r["p"])
            prev = r
            short_line = ((r.get('x1',r['x'])-r['x']) < .82*r['flow_width']
                          if r.get('flow_width') else len(st)<.72*p90)
            if (short_line
                    and re.search(r'[.!?."”’)\]:;]$', without_note_marks(st))):
                # 段末短行：两端对齐排版中自然段最后一行明显短于页宽 → 候选切段（下行裁决）
                pend = True
    flush()
    # 收尾合并被跨页或排版微差硬生生切开的英文断词段落（word-\n\nword）
    susp_conj = {'and', 'or', 'to', 'of', 'in', 'on', 'at', 'by', 'for', 'with', 'from', 'as', 'but', 'nor', 'so', 'yet', 'und', 'oder', 'og', 'et', 'ou'}
    merged_blocks, merged_pages = [], []
    for blk, pgs in zip(blocks, pages_of):
        if (merged_blocks
                and not merged_blocks[-1].startswith(('#', '>', '-', '*', '|', '[', '<!--'))
                and not blk.startswith(('#', '>', '-', '*', '|', '[', '<!--'))
                and re.search(r'[A-Za-z]{2,}-$', merged_blocks[-1])
                and re.match(r'^[a-z]{2,}', blk)):
            first_word = re.match(r'^[a-z]+', blk).group(0)
            prev_max = max(merged_pages[-1]) if merged_pages[-1] else -999
            curr_min = min(pgs) if pgs else 999
            if first_word not in susp_conj and 0 <= curr_min - prev_max <= 1:
                merged_blocks[-1] = merged_blocks[-1][:-1] + blk
                merged_pages[-1] = merged_pages[-1] | pgs
                continue
        merged_blocks.append(blk)
        merged_pages.append(pgs)
    return merged_blocks, merged_pages


def footnote_paras(fns: list) -> list:
    from pdf_layout import reading_order
    fns = join_url_rows([reading_order(fns)])[0]
    paras, buf = [], ""
    left=min((r['x'] for r in fns),default=0)
    for r in fns:
        st = r["t"].strip()
        # A line beginning "365 days" is a number in a continuing sentence,
        # not note 365. Flattened note numbers need a real paragraph boundary.
        flowing_number=(not explicit_note_start(st) and r['x']<=left+3
                        and buf and not re.search(r'[.!?。！？][”"\x27)]?$',buf))
        locator_cont=bool(buf and (
            re.search(r'(?i)\b(?:pp?|vols?|nos?|ch(?:ap)?|figs?|sec)\.\s*$', buf)
            or (buf.count('(') > buf.count(')') and re.match(r'^\s*\d{1,4}[)\],.;:]', st))
        ))
        if note_start(st) and buf and not locator_cont and (explicit_note_start(st) or
                                      (not flowing_number and not continues_citation(buf,st))):
            paras.append(buf)
            buf = ""
        if wrapped_word_continues(buf, st):
            buf = buf[:-1] + st
        else:
            buf = (buf + " " + st).strip()
    if buf:
        paras.append(buf)
    return [p for p in paras if not BOILER_RE.search(p)]


def assemble_rich(body_pages: list, fn_pages: dict, *, preceding=None) -> tuple:
    blocks, pages_of = join_rich(body_pages, preceding=preceding)
    kept = [(b, pg) for b, pg in zip(blocks, pages_of) if not BOILER_RE.search(b)]
    blocks, pages_of = [b for b, _ in kept], [pg for _, pg in kept]
    original_blocks = list(blocks)
    attached, unmatched, links = {}, [], {}
    for page in sorted(fn_pages):
        for ordinal, para in enumerate(footnote_paras(fn_pages[page]), 1):
            parsed = note_start(para)
            mark, text = parsed if parsed else ("?", para)
            pattern = marker_pattern(mark)
            explicit = marker_pattern(mark, allow_flattened=False)
            if any(explicit.search(r['t']) for rows in body_pages for r in rows if r['p']==page):
                # Prefer the extracted superscript over an ordinary locator such
                # as Heidegger I.5.33 in the same paragraph.
                pattern = explicit
            # 按实际页上的行匹配，避免跨页段中别页重复注号误配。
            candidate_texts = [part for rows in body_pages for r in rows if r["p"] == page
                               for part in (split_inline_attribution(r['t']) or (r['t'],))
                               if pattern.search(part)]
            candidates = [i for i,b in enumerate(original_blocks) if page in pages_of[i]
                          and pattern.search(b) and any(t.rstrip("-") in b for t in candidate_texts)]
            label = f"脚注 {mark}（原文第 {page+1} 页）"
            if len(candidates) == 1:
                idx = candidates[0]
                anchor = f"fn-p{page+1}-{ordinal}"
                # 先放无可匹配数字的占位符，防止下页同号脚注匹配到已生成链接的页码。
                placeholder = f'ZXQNOTE{len(links)}QXZ'
                links[placeholder] = f"[[#^{anchor}|{mark}]]"
                blocks[idx] = pattern.sub(lambda m: placeholder, blocks[idx], count=1)
                quoted = f"> [!note] {label}\n> {text}\n>\n> ^{anchor}"
                attached.setdefault(idx, []).append((quoted, {page}))
            else:
                # 扫描件/隐藏 OCR 层常把正文上标数字误识为引号/星号/度号；优先按原页归属到该页正文自然段后，避免被堆至全书末尾
                is_ocr_fn = any(r.get('ocr') or r.get('ocr_layer') for r in fn_pages[page])
                page_prose = [
                    i for i, b in enumerate(original_blocks)
                    if page in pages_of[i] and not b.startswith(('#', '<!--'))
                ]
                if is_ocr_fn and page_prose:
                    idx = candidates[0] if candidates else page_prose[-1]
                    quoted = f"> [!note] {label}\n> {text}"
                    attached.setdefault(idx, []).append((quoted, {page}))
                else:
                    unmatched.append((f"> [!warning] {label}：未能唯一匹配正文标记，请核对\n> {text}", {page}))
    out, mapped, previous_pages = [], [], set()
    for i,b in enumerate(blocks):
        if previous_pages and pages_of[i] and min(pages_of[i]) > max(previous_pages)+1:
            out.append(SECTION_BREAK)
            mapped.append(set())
        previous_pages = pages_of[i]
        b = re.sub(r"⟦([^⟧]+)⟧", r"[\1]", b)
        for placeholder, link in links.items():
            b = b.replace(placeholder, link)
        out.append(b)
        mapped.append(pages_of[i])
        for note, pg in attached.get(i, []):
            out.append(note)
            mapped.append(pg)
    for note, pg in unmatched:
        out.append(note)
        mapped.append(pg)
    return "\n\n".join(out), mapped
