"""基于坐标的保守版式分析：页边杂项、字号标题、碎行和局部双栏。"""
import re
from collections import Counter
from statistics import median
from reference_rules import is_reference_heading
from citation_rules import continues_citation, ENDNOTES_HEADING
from heading_rules import HEADING_WORD_RE,heading_key,numbered_heading_level,join_heading_text,heading_continues,wrapped_word_continues


def normalized(text):
    return re.sub(r'[^a-z\u4e00-\u9fff]', '', text.lower())


def stable_gutter(gaps):
    """Indented quotations widen a gap without moving the actual column boundary."""
    candidates=[(left+right)/2 for left,right in gaps]
    candidate=max(candidates,key=lambda x:sum(left<x<right for left,right in gaps))
    support=[(left,right) for left,right in gaps if left<candidate<right]
    return (max(left for left,right in support)+min(right for left,right in support))/2


def column_pairs(rows, width):
    # Native columns may have baselines offset by a fraction of a point in either direction.
    candidates=[r for r in rows if 'x1' in r and .06*width < r['x1']-r['x'] < .75*width]
    return [(a,b) for a in candidates for b in candidates
            if b['x']-a['x1'] >= 6 and abs(a['y']-b['y']) < .7*min(a['s'],b['s'])]


def merge_fragments(rows):
    # 先找稳定栏缝：约 12pt 的窄栏距不能按普通词间空白合并。
    ordered = sorted(rows, key=lambda r: (r['y'], r['x']))
    width = max((r.get('x1', r['x']) for r in rows), default=0)-min((r['x'] for r in rows), default=0)
    gutters = [(a['x1'],b['x']) for a,b in column_pairs(ordered,width)]
    gutter = stable_gutter(gutters) if len(gutters)>=3 else None
    bands = []
    for row in sorted(rows, key=lambda r: (r['y'], r['x'])):
        row = dict(row)
        row['t'] = re.sub(r'[ \t]+', ' ', row['t']).strip()
        if bands and abs(row['y'] - bands[-1][0]['y']) <= .7 * max(row['s'], bands[-1][0]['s']):
            bands[-1].append(row)
        else:
            bands.append([row])
    merged = []
    for band in bands:
        line = []
        for row in sorted(band, key=lambda r:r['x']):
            crosses_column = bool(line and gutter is not None and line[-1]['x'] < gutter < row['x'])
            if line and not crosses_column and 'x1' in line[-1] and 0 <= row['x']-line[-1]['x1'] <= max(16, 1.8*min(row['s'],line[-1]['s'])):
                last = line[-1]
                last['t'] += ' ' + row['t']
                last['x1'] = row.get('x1', row['x'])
                last['y1'] = max(last.get('y1',last['y']+last['s']), row.get('y1',row['y']+row['s']))
                last['s'] = max(last['s'],row['s'])
            else:
                line.append(row)
        merged.extend(line)
    return merged


def same_heading_group(a, b, leading):
    """两行在同页、字号接近且视觉上相邻，才视为同一个换行标题。"""
    if a.get('heading_group') or b.get('heading_group'):
        return bool(a.get('heading_group') and a.get('heading_group')==b.get('heading_group'))
    if a['p'] != b['p'] or not 0 <= b['y'] - a['y'] <= 2.2 * leading:
        return False
    if abs(a['s'] - b['s']) > .22 * max(a['s'], b['s']):
        return False
    if abs(a['x'] - b['x']) <= max(28, 2 * max(a['s'], b['s'])):
        return True
    if all('x1' in r and 'pw' in r for r in (a, b)):
        return abs((a['x'] + a['x1']) - (b['x'] + b['x1'])) <= .22 * a['pw']
    return False


def mark_outline_titles(pages,outline):
    """书签只在目标页的连续原文完全吻合时生效，不用目录文字替换原文。"""
    by_page={}
    for depth,title,page in outline or []:
        if page>0 and len(heading_key(title))>=6:
            by_page.setdefault(page-1,[]).append((depth,heading_key(title)))
    matches=[]
    for rows in pages:
        if not rows:continue
        used=set()
        for depth,key in by_page.get(rows[0]['p'],[]):
            for start in range(len(rows)):
                if start in used:continue
                text='';end=start
                while end<min(len(rows),start+9) and end not in used:
                    row=rows[end]
                    if end>start and row['y']-rows[end-1]['y']>max(85,3*row['s']):break
                    part=heading_key(row['t'])
                    # Publisher bookmarks may say "5 Title" while the page
                    # prints "chapter 5" above "Title". Use the numeral for
                    # matching only, retaining the full printed heading.
                    if end==start and key[:1].isdigit():
                        chapter=re.fullmatch(r'(?i)\s*(?:chapter|chapitre|kapitel)\s+(\d+)\s*',row['t'])
                        if chapter:part=chapter[1]
                    text+=part
                    if not key.startswith(text):break
                    if text==key:
                        group=rows[start:end+1]
                        content=[r for r in group if not re.fullmatch(r'[\dIVXLC]+[.]?',r['t'])] or group
                        merged=dict(content[0]);merged['t']=group[0]['t']
                        for line in group[1:]:merged['t']=join_heading_text(merged['t'],line['t'])
                        merged['s']=max(r['s'] for r in content)
                        merged['y1']=max(r.get('y1',r['y']+r['s']) for r in group)
                        merged['x1']=max(r.get('x1',r['x']) for r in group)
                        merged['outline_depth']=depth
                        rows[start]=merged;used.update(range(start+1,end+1));matches.append(merged)
                        break
                    end+=1
                if text==key:break
        rows[:]=[r for i,r in enumerate(rows) if i not in used]
    if matches:
        base=min(depth for depth,_,page in outline if page>0)
        for row in matches:row['heading']=min(6,2+row['outline_depth']-base)
    return pages


def document_body_size(pages):
    page_medians = []
    for rows in pages:
        prose = [
            r.get('text_size', r['s']) for r in rows
            if len(r['t'].strip()) > 42 and not r.get('heading') and not r.get('caption')
            and r.get('footnote_top') is None and .10 * r['ph'] < r['y'] < .80 * r['ph']
        ]
        if len(prose) >= 4:
            prose.sort()
            page_medians.append(median(prose[len(prose) // 2:]))
    return median(page_medians) if len(page_medians) >= 3 else None


def page_metrics(rows, doc_body=None):
    prose=[r for r in rows if len(r['t'])>40 and not r.get('heading') and not r.get('caption')
           and r.get('footnote_top') is None and r['y']<.88*r['ph']]
    if len(prose) < 2 and doc_body:
        font = Counter(r.get('font', '') for r in rows).most_common(1)
        return float(doc_body), float(doc_body) * 1.3, font[0][0] if font else ''
    sizes=[r.get('text_size',r['s']) for r in prose] or [r['s'] for r in rows]
    common=Counter(round(s*2)/2 for s in sizes)
    mode=max(common,key=lambda n:(common[n],-n)) if common else 12
    upper=Counter(round(r.get('text_size',r['s'])*2)/2 for r in prose if r['y']<.42*r['ph'])
    established=[size for size,count in upper.items() if count>=2]
    if established:
        mode=max(established)
    elif len(prose) >= 5:
        ordered_prose = sorted(prose, key=lambda r: r['y'])
        top_cluster = [r.get('text_size', r['s']) for r in ordered_prose[:min(6, len(ordered_prose))]]
        top_med = median(top_cluster[:3]) if len(top_cluster) >= 3 else 0
        if top_med >= mode * 1.18 and sum(1 for r in ordered_prose if abs(r.get('text_size', r['s']) - top_med) <= max(0.8, 0.10 * top_med)) >= 3:
            mode = round(top_med * 2) / 2
    if doc_body and mode < 0.84 * doc_body:
        near_doc = [s for s in sizes if abs(s - doc_body) <= 0.16 * doc_body]
        if near_doc:
            mode = round(median(near_doc) * 2) / 2
    is_ocr_like = any(r.get('ocr') or r.get('ocr_layer') for r in rows)
    tol = max(.26, .10 * mode) if is_ocr_like else .26
    near = [s for s in sizes if abs(s - mode) <= tol]
    body = median(near) if near else (median(sizes) if sizes else 12)
    main_tol = max(.35, .12 * body) if is_ocr_like else .35
    main=[r for r in prose if abs(r.get('text_size',r['s'])-body)<main_tol] or prose
    gaps=[b['y']-a['y'] for a,b in zip(main,main[1:]) if .6*body<b['y']-a['y']<2.2*body]
    leading=median(gaps) if gaps else body*1.3
    font=Counter(r.get('font','') for r in main).most_common(1)
    return body,leading,font[0][0] if font else ''


def mark_headings(pages, doc_body=None):
    groups=[]
    for rows in pages:
        if not rows:continue
        body,leading,body_font=page_metrics(rows, doc_body=doc_body)
        prose_widths = [
            r.get('x1', r['x']) - r['x'] for r in rows
            if len(r['t']) > 40 and 'x1' in r and abs(r.get('text_size', r['s']) - body) <= max(.6, .14 * body)
        ]
        measure_w = median(prose_widths) if prose_widths else 0
        for i,r in enumerate(rows):
            text=r['t'].strip();words=text.split();ratio=r.get('text_size',r['s'])/max(1,body)
            previous=rows[i-1] if i else None
            following=rows[i+1] if i+1<len(rows) else None
            before=r['y']-previous['y'] if previous else float('inf')
            if previous and previous.get('outline_depth') is not None:
                before=r['y']-previous.get('y1',previous['y'])+min(previous['s'],body*1.2)
            after=following['y']-r['y'] if following else float('inf')
            if r.get('outline_depth') is not None or r.get('footnote_top') is not None or r.get('caption'):continue
            if re.fullmatch(r'[A-Za-z](?:[ \t]+[A-Za-z]){1,15}',text):continue
            if (previous and previous.get('column')==r.get('column')
                    and 0<before<2.2*leading and wrapped_word_continues(previous['t'],text)):
                continue
            line_w = r.get('x1', r['x']) - r['x']
            if measure_w > 0 and line_w > 0.78 * measure_w and re.search(r'[A-Za-z]-$', text):
                continue
            if (previous and not previous.get('heading') and not previous.get('byline') and not previous.get('caption')
                    and previous.get('column') == r.get('column') and 0 < before < 1.48 * leading
                    and ratio < 1.32
                    and not re.search(r'[.!?:;。！？：；]["”’\x27)\]*°®0-9]*$', previous['t'].strip())):
                continue
            # 姓名的字体常比正文大，不能把标题下方的作者认作小标题。
            name_words=[w for w in re.sub(r'[,()]',' ',text).split()
                        if w.casefold() not in {'and','et','und','y','de','van','von','der'}]
            name_like=(1<=len(words)<=14 and len(text)<160 and not re.search(r'[;:!?\d]',text)
                and name_words and all(not w[0].isalpha() or w[0].isupper() for w in name_words))
            previous_width=(previous.get('x1',previous['x'])-previous['x']) if previous else 0
            ocr_byline=(r.get('ocr') and previous and before<5*leading and after>1.6*leading
                and r.get('x1',r['x'])-r['x']<previous_width*.75)
            affiliation=(following and re.match(r'(?i)^(?:department|school|faculty|institute|university|laboratory|email\s*:)',following['t']))
            byline=(previous and (previous.get('heading') or previous['s']>=body*1.4)
                and not re.fullmatch(r'[\dIVXLC]+[.]?',previous['t'])
                and before<5*leading and name_like
                and ((previous['s']>r['s']*1.08
                      and (r.get('italic') and (ratio<1.4 or before>2*leading and after>2*leading
                                              and font_family(r)==font_family(previous))
                           or ratio<1.4 and affiliation and previous['s']>1.6*body)) or ocr_byline)
                and not HEADING_WORD_RE.match(text) and not numbered_heading_level(text))
            credit=re.match(r'(?i)^(?:by|edited by)\s+(.+)$',text)
            credit_words=[w for w in re.sub(r'[,()]',' ',credit[1]).split()
                          if w.casefold() not in {'and','et','und','y','de','van','von','der'}] if credit else []
            credit_names=(credit_words and len(credit_words)<=12 and len(text)<160
                          and not re.search(r'[;:!?\d]',text)
                          and all(w[0].isupper() for w in credit_words))
            credit_context=(previous and (previous.get('heading') or previous['s']>=1.4*body)
                            and before<5*leading)
            cover_credit=(r['p']==0 and i<=2 and r['y']<.35*r['ph'] and after>1.6*leading)
            if byline or (credit_names and (credit_context or cover_credit)):
                r['byline']=True;continue
            alpha=[c for c in text if c.isalpha()]
            numbered=numbered_heading_level(text)
            if (not words or len(text)>190 or len(words)>25 or r.get('quote') or ratio<.84
                    or (len(alpha) < 2 and not numbered and not any('\u4e00' <= c <= '\u9fff' for c in text))
                    or (len(words) == 1 and text.islower() and not known)
                    or re.match(r'(?i)^(?:https?://|doi\b|figure\s+\d|table\s+\d|fig\.\s*\d|图\s*\d|表\s*\d)',text)
                    or re.fullmatch(r'[\dIVXLCDMivxlcdm.()]+',text)
                    or re.fullmatch(r'[\d\s./-]+',text)
                    or re.fullmatch(r'[a-z]{1,2}',text)
                    or (any(ch.isdigit() for ch in text) and re.fullmatch(r'[0-9iIlLoOBsS\s./\-]+',text))
                    or (text.startswith(('"', '“')) and not text.endswith(('"', '”')) and text[1:2].islower())):
                continue
            distinct=bool(r.get('font') and body_font and r['font']!=body_font)
            is_ocr_row = bool(r.get('ocr') or r.get('ocr_layer'))
            styled=distinct or r.get('bold') or ratio>=(1.14 if is_ocr_row else 1.035)
            isolated=before>1.55*leading and after>1.08*leading
            caps=len(alpha)>=4 and all(c.isupper() for c in alpha)
            title_case=sum(w[0].isupper() for w in words)/len(words)>=.55
            terminal=bool(re.search(r'[.,!;，。！；]$',text))
            known=bool(HEADING_WORD_RE.match(text) or is_reference_heading(text))
            # Publishers can set sectional headings smaller than body prose
            # in a separate upright font and leave space on both sides.
            display_section=(distinct and not r.get('italic') and isolated
                and following and following.get('font')!=r.get('font')
                and len(words)<=12 and len(text)<=92 and not terminal)
            if display_section:
                r['section_heading']=True
            full_prose_line = bool(measure_w > 0 and line_w > 0.84 * measure_w and not caps and not known and not numbered)
            candidate=(((ratio>=1.28 and not full_prose_line) and not r.get('italic') and not terminal)
                or display_section
                or (ratio>=.94 and styled and isolated and not terminal and not full_prose_line
                    and (not r.get('italic') or ratio>=1.05) and len(text)<=95)
                or (known and (before>1.3*leading or after>1.3*leading or styled))
                or (ratio>=.94 and numbered and isolated and (styled or numbered>2 or title_case) and not terminal)
                or (ratio>=.94 and isolated and not terminal and not full_prose_line and len(words)<=18 and (caps or title_case)))
            wrapped=(following and 0<following['y']-r['y']<1.5*leading
                and len(following['t'])<190 and not re.search(r'[.!;。！；]$',text)
                and ((distinct and following.get('font')==r.get('font'))
                     or (caps and following['t'].isupper())))
            continuation=(previous and previous.get('heading') and not previous.get('outline_depth')
                and 0<r['y']-previous['y']<1.5*leading
                and distinct and previous.get('font')==r.get('font')
                and abs(previous['s']-r['s'])<.12*r['s'] and not terminal)
            # Upright display titles can wrap. An italic passage in the
            # body font size is prose, even when its first row starts a page.
            candidate=candidate or (ratio>=1.08 and before>1.55*leading and wrapped) or continuation
            if candidate:r['heading']=2
        current=None
        for i,r in enumerate(rows):
            if not r.get('heading'):
                current=None;continue
            previous=rows[i-1] if i else None
            join=False
            if current and previous and previous.get('heading'):
                same_font=(not previous.get('font') or not r.get('font') or previous['font']==r['font'])
                is_ocr_row = bool(r.get('ocr') or r.get('ocr_layer'))
                threshold=1.15 if is_ocr_row else 1.4
                large=previous['s']>=threshold*body and r['s']>=threshold*body
                if large and not is_ocr_row:
                    large=(abs(previous['s']-r['s'])<=.06*max(previous['s'],r['s'])
                        or current[0]['t'].isupper()
                        or heading_continues(current[0]['t'],r['t'],True))
                close=0<=r['y']-previous['y']<=max(leading*1.4,previous['s']*1.4)
                close=close and abs(previous['s']-r['s'])<=(.14 if is_ocr_row else .06)*max(previous['s'],r['s'])
                geometric_leading=max(leading,max(previous['s'],r['s'])*1.3) if large else leading
                a,b=previous,r
                if is_ocr_row and large:
                    # OCR / 隐藏扫描层框高受升降部、斜体和检测边缘影响，不能当精确字号。
                    a,b=dict(previous,s=max(previous['s'],r['s'])),dict(r,s=max(previous['s'],r['s']))
                join=(same_heading_group(a,b,geometric_leading) and (large or (same_font and close))
                    and not HEADING_WORD_RE.match(r['t']) and not HEADING_WORD_RE.match(previous['t'])
                    and not numbered_heading_level(r['t']) and not is_reference_heading(r['t'])
                    and r.get('outline_depth') is None and previous.get('outline_depth') is None)
            if not join:
                current=[];groups.append((current,body))
            current.append(r)
        # 独立章号归入其后大标题，不能留作脚注或丢弃。
        for i,r in enumerate(rows[:-1]):
            following=rows[i+1]
            label = re.fullmatch(r'(?i)(?:(?:chapter|chapitre|kapitel)\s+)?\d{1,3}[.]?',r['t'])
            if (label and following.get('heading')
                    and following['s']>=1.35*body and 0<following['y']-r['y']<6*leading):
                separator=': ' if r['t'][0].isalpha() else '. '
                following['t']=r['t'].rstrip('.')+separator+following['t']
                following['chapter_title']=True
                r['chapter_number']=True
        rows[:]=[r for r in rows if not r.get('chapter_number')]
    # 在整份选页内按版式等级统一分配，而非把每个标题固定成 ##。
    scores=[]
    for index,(group,body) in enumerate(groups):
        first=group[0]
        for row in group:row['heading_group']=f"{first['p']}:{index}"
        score=round(max(r.get('text_size',r['s']) for r in group)/max(1,body)*100)
        scores.append(score)
    # 原生电子排版文字层的字号是精确值；本地 OCR 与扫描件隐藏 OCR 层（ocr_layer）存在框高抖动，统一按鲁棒带宽聚类。
    precise={score for (group,_),score in zip(groups,scores) if not group[0].get('ocr') and not group[0].get('ocr_layer')}
    anchors=[];assigned={}
    for score in sorted(precise,reverse=True):
        if not anchors or anchors[-1]-score>4:anchors.append(score)
        assigned[score]=anchors[-1]
    pending=[]
    for score in sorted(set(scores)-precise,reverse=True):
        nearest=min(anchors,key=lambda s:abs(s-score)) if anchors else None
        if nearest is not None and abs(nearest-score)<=20:assigned[score]=nearest
        else:pending.append(score)
    extra=[]
    for score in pending:
        if not extra or extra[-1]-score>16:extra.append(score)
        assigned[score]=extra[-1]
    size_bands={anchor:i for i,anchor in enumerate(sorted(set(assigned.values()),reverse=True))}
    styles=[(size_bands[assigned[score]],bool(group[0].get('italic'))) for (group,_),score in zip(groups,scores)]
    ranks={style:min(6,2+i) for i,style in enumerate(sorted(set(styles)))}
    for (group,_),style in zip(groups,styles):
        level=(group[0]['heading'] if 'outline_depth' in group[0] else
               2 if group[0].get('chapter_title') else
               3 if group[0].get('section_heading') else ranks[style])
        numbered=numbered_heading_level(group[0]['t'])
        if numbered and numbered>2 and 'outline_depth' not in group[0]:level=max(level,numbered)
        for row in group:row['heading']=level
    return pages


def analyze_pages(pages,outline=None):
    from pdf_margins import clean_margins
    pages = clean_margins(pages)
    pages = [merge_fragments(rows) for rows in pages]
    pages = mark_outline_titles(pages,outline)
    result=[]
    for rows in pages:
        if not rows:
            result.append([])
            continue
        gaps=[b['y']-a['y'] for a,b in zip(rows,rows[1:]) if 5<b['y']-a['y']<40]
        leading=median(gaps) if gaps else 14
        # 标题本身也可能超过 25 字；用页面主体区域最常见的字号，
        # 避免短页面中多行大标题把正文中位字号抬高。
        sizes=[r['s'] for r in rows if len(r['t'])>25 and r.get('footnote_top') is None and r['y']<.82*r['ph']]
        if sizes:
            common=Counter(round(s) for s in sizes)
            body_size=median(s for s in sizes if round(s)==max(common, key=lambda n:(common[n],-n)))
        else:
            body_size=12
        clean=[]
        for i,r in enumerate(rows):
            at_edge=r['y']<.12*r['ph'] or r['y']>.90*r['ph']
            if at_edge and re.fullmatch(r'[\dIVXLCDMivxlcdm]+[.)]?',r['t']):
                chapter=(i+1<len(rows) and r['y']<.4*r['ph'] and r['s']>=body_size*1.7
                    and rows[i+1]['s']>=body_size*1.3 and rows[i+1]['y']-r['y']<6*leading)
                if not chapter:continue
            if (r['y']>.93*r['ph'] and r['s']<.8*body_size
                    and re.search(r'(?:[A-Za-z]\s+){8}', r['t'])):
                continue  # 极底部小字号、逐字加空格的刊名页脚，不能切断跨页正文。
            # 扫描页的页码可被认成字母/括号；只删除孤立、窄小、居中的最下方标记。
            center=(r['x']+r.get('x1',r['x']))/2
            centered=abs(center-r.get('pw',center*2)/2)<.13*r.get('pw',center*2)
            if (r['y']>.90*r['ph'] and len(r['t'])<=8 and centered and i>=len(rows)-2
                    and (i==0 or r['y']-rows[i-1]['y']>1.3*leading)):
                continue
            clean.append(r)
        result.append(clean)
    doc_body = document_body_size(result)
    from pdf_content import mark_inpage_captions
    result = mark_inpage_captions(result, doc_body_size=doc_body)
    return mark_headings(result, doc_body=doc_body)


def reading_order(rows):
    """局部双栏：先完整左栏，再右栏；全宽段落前后保持原顺序。"""
    if not rows or not all('x1' in r for r in rows):
        return rows
    rows=[dict(r) for r in rows]
    left=min(r['x'] for r in rows)
    right=max(r['x1'] for r in rows)
    width=right-left
    pairs=column_pairs(rows,width)
    if len(pairs)>=3:
        gutter=stable_gutter([(a['x1'],b['x']) for a,b in pairs])
        valid=[(a,b) for a,b in pairs if a['x1']<gutter and b['x']>gutter]
        if len(valid)>=3:
            start=min(a['y'] for a,b in valid)
            end=max(b['y'] for a,b in valid)
            crossing=[r for r in rows if r['x']<gutter-8 and r['x1']>gutter+8]
            lower=min((r['y'] for r in crossing if r['y']>end),default=float('inf'))
            upper=max((r['y'] for r in crossing if r['y']<start),default=-1)
            before=[r for r in rows if r['y']<=upper]
            band=[r for r in rows if upper<r['y']<lower]
            after=[r for r in rows if r['y']>=lower]
            columns=[[r for r in band if (r['x']+r['x1'])/2<gutter],
                     [r for r in band if (r['x']+r['x1'])/2>=gutter]]
            if all(len(col)>=3 for col in columns):
                for index,col in enumerate(columns):
                    col.sort(key=lambda r:r['y'])
                    for r in col:
                        r['column']=index
                        r['flow_width']=max(v['x1'] for v in col)-min(v['x'] for v in col)
                        r['flow_left']=min(v['x'] for v in col)
                rows=before+columns[0]+columns[1]+after
    for r in rows:
        r.setdefault('flow_width',width)
    return rows


def same_source_block(a,b):
    return a['p']==b['p'] and a.get('source_block') is not None and a['source_block']==b.get('source_block')


def font_family(row):
    return re.sub(r'(?i)[.-](?:ita(?:lic)?|oblique|bold|regular|roman)$','',row.get('font',''))


def mark_endnote_regions(pages):
    active = False
    previous_page = None
    for rows in pages:
        if not rows:
            continue
        page = rows[0]['p']
        if previous_page is not None and page != previous_page+1:
            active = False
        previous_page = page
        for row in rows:
            if ENDNOTES_HEADING.fullmatch(row['t']) and row.get('heading'):
                active = True
            elif row.get('heading') and (row['heading']<=2 or is_reference_heading(row['t'])):
                active = False
            elif active:
                row['endnote'] = True
                row.pop('heading',None)
    return pages


def mark_lineated_text(pages, preceding=None):
    """Keep hard breaks only when the text could have run on within its own measure."""
    previous = None
    for rows in pages:
        if preceding and rows:
            previous = preceding.get(rows[0]['p'], previous)
        run = []

        def finish():
            nonlocal previous
            if not run:
                return
            first = run[0]
            continuation = (len(run)<4 and previous and first is rows[0] and first['p']==previous['p']+1
                            and first['y']<.15*first['ph'] and previous['y']>.8*previous['ph']
                            and first.get('font')==previous.get('font')
                            and abs(first['x']-previous['x'])<.65*first['s'])
            # A narrow paragraph can fill every line. In verse, several lines
            # stop even though the next word could fit within the same measure.
            right=max(r['x1'] for r in run)
            intentional=sum(
                right-a['x1']>a['s']*(.85+.55*len(b['t'].split(maxsplit=1)[0]))
                and not a['t'].endswith(('-', '‐', '‑'))
                for a,b in zip(run,run[1:])
            )
            if continuation or (len(run)>=4 and intentional>=max(2,.35*(len(run)-1))):
                for i, row in enumerate(run):
                    row['hard_line'] = True
                    row['stanza_start'] = (row['y']-run[i-1]['y']>1.85*row['s'] if i
                                           else not (continuation and not re.search(r'[.!?。！？]$',previous['t'])))
                previous = run[-1]
            run.clear()

        for row in rows:
            eligible = ('x1' in row and row['t'].strip() and not any(row.get(flag) for flag in
                        ('ocr','ocr_layer','heading','byline','caption','chinese_layout','footnote_top','endnote'))
                        and row.get('column') is None)
            if not eligible or run and (row.get('font')!=run[-1].get('font')
                    or abs(row['x']-run[-1]['x'])>2*row['s']
                    or (abs(row['x']-run[-1]['x'])>.75*row['s']
                        and not same_source_block(run[-1],row))
                    or not 0<row['y']-run[-1]['y']<2.65*row['s']):
                finish()
            if eligible:
                run.append(row)
        finish()
    return pages


def mark_quote_regions(pages):
    """识别同字号的缩排引文及独立小字号引文，保留原来的正文边界。"""
    previous_page = []
    doc_body = document_body_size(pages)
    for rows in pages:
        body_size,leading,body_font=page_metrics(rows, doc_body=doc_body)
        main=[r['x'] for r in rows if len(r['t'])>40 and not (r.get('heading') or r.get('endnote'))
              and r.get('font')==body_font and abs(r.get('text_size',r['s'])-body_size)<.4]
        body_left=min(main,default=0)
        i=0
        while i<len(rows):
            r=rows[i]
            if 'text_size' not in r or any(r.get(flag) for flag in ('heading','byline','endnote','caption','chinese_layout')):
                i+=1
                continue
            prev=rows[i-1] if i else None
            preceding = rows[max(0,i-3):i]
            if not preceding and previous_page and previous_page[-1]['p']+1 == r['p']:
                preceding = previous_page[-3:]
            prior=preceding[-1] if preceding else None
            if (prior and prior.get('column') == r.get('column')
                    and (continues_citation(' '.join(v['t'] for v in preceding),r['t'])
                         or wrapped_word_continues(prior['t'],r['t'])) and not prior.get('quote')):
                i+=1
                continue
            continued=bool(not prev and prior and prior.get('quote')
                           and abs(prior.get('quote_left',prior['x'])-r['x'])<5
                           and font_family(prior)==font_family(r)
                           and abs(prior.get('text_size',prior['s'])-r['text_size'])<.45)
            letter=bool(re.fullmatch(r'(?i)letter\s+(?:to|from)\s+[^:]{1,72}:',r['t']))
            gap=r['y']-prev['y'] if prev else float('inf')
            next_line=rows[i+1] if i+1<len(rows) else None
            family=font_family(r)
            inset=(bool(main) and r['x']>body_left+7 and gap>1.22*leading
                   and (not prev or not same_source_block(prev,r)))
            inset_quote=inset and (next_line and next_line['x']>=r['x']-3 and font_family(next_line)==family
                                    or r.get('italic') and family!=font_family({'font':body_font}))
            small=r['text_size']<.93*body_size
            small_quote=small and (gap>1.20*leading or r.get('column') is not None)
            if not (continued or letter or inset_quote or small_quote):
                i+=1
                continue
            left=prior.get('quote_left',prior['x']) if continued else r['x']
            r.update(quote=True,quote_left=left)
            if letter or (next_line and re.fullmatch(r"[^.!?:,]{1,45},",r['t'])
                          and next_line['y']-r['y']>1.35*leading):
                r['quote_label']=True
            j=i+1
            while j<len(rows):
                v=rows[j]
                after=rows[j+1] if j+1<len(rows) else None
                resumed_prose=(after and same_source_block(v,after) and after['x']<left-4
                    and not same_source_block(rows[j-1],v) and v['y']-rows[j-1]['y']>1.22*leading)
                if (any(v.get(flag) for flag in ('heading','byline','endnote','caption'))
                        or v.get('column')!=r.get('column') or v['x']<left-4 or resumed_prose
                        or not 0<v['y']-rows[j-1]['y']<=max(18,1.85*leading)
                        or (not letter and font_family(v)!=family)
                        or abs(v.get('text_size',v['s'])-r['text_size'])>.55):
                    break
                v.update(quote=True,quote_left=left)
                if letter and j==i+1 and v['x']>left+20:
                    v['quote_label']=True  # Right-aligned date or editorial note.
                j+=1
            i=j
        previous_page = rows
    return pages
