"""书籍前置页专用语法：目录条目、题名、出版信息与叙述页边界。"""
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median

PREFIX = '<!-- book-front:v1 '
SUFFIX = ' -->'
TOC_HEADING = re.compile(r'(?i)^(?:(?:[ivxlcdm]+|\d+)\s+)?(?:table\s+of\s+contents|contents|目录|目次|sommaire|table des matières|inhaltsverzeichnis)(?:\s+[ivxlcdm\d]+)?$')
LIST_HEADING = re.compile(r'(?i)^(?:list\s+of\s+(?:figures|tables|illustrations|maps)|图目录|表目录|插图目录|illustrations)$')
CHAPTER_ONE = re.compile(r'(?i)^(?:chapter|chapitre|kapitel)\s+(?:1|one|i)\b|^第[一1]章')
PART = re.compile(r'(?i)^(?:part|book|section)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b|^第[一二三四五六七八九十\d]+[部篇卷]')
ROMAN = r'(?=[ivxlcdm]+$)m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})'
FOLIO = r'(?:[A-Z]?\d{1,4}(?:[-–—]\d{1,4})?|[ivxlcdm]{1,9}(?:[-–—][ivxlcdm]{1,9})?)'
TAIL = re.compile(r'(?i)^(.*?)(?:\s*[.·…⋯]{2,}\s*|\s*,\s*|\s+)('+FOLIO+r')\s*$')
NUMBER = re.compile(r'(?i)^(?:(chapter|chapitre|kapitel|appendix|第)\s*)?(\d+(?:\.\d+)*|[IVXLCDM]+|[A-Z])(?:[.)：:]|\s)+(\S.*)$')
ISBN = re.compile(r'(?i)^(ISBN(?:-1[03])?\s*[:：]?\s*)?(\d[\dXx -]{7,}[\dXx])\s*(.*)$')
LEADERS = re.compile(r'[.·…⋯\s]+')
CREDIT_CONNECTOR = re.compile(r'(?i)(?:^and\s+|\s+and$)')


def pack(unit):
    return PREFIX+json.dumps(unit,ensure_ascii=False,separators=(',',':'))+SUFFIX


def unpack(block):
    if not block.startswith(PREFIX) or not block.endswith(SUFFIX):
        return None
    try:
        unit=json.loads(block[len(PREFIX):-len(SUFFIX)])
        return unit if isinstance(unit,dict) and unit.get('kind') in {
            'toc_heading','toc_entry','front_heading','field','identifier','literal','blank'} else None
    except (ValueError,TypeError):
        return None


def key(text):
    return ''.join(c for c in text.casefold() if c.isalnum())


def folio(value):
    if re.fullmatch(r'[A-Z]?\d{1,4}(?:[-–—]\d{1,4})?',value):
        return True
    return all(bool(v and re.fullmatch(ROMAN,v,re.I)) for v in re.split('[-–—]',value))


def locator(text, *, max_page=None):
    text=text.translate(dict.fromkeys(map(ord,'\u200b\u2060\ufeff')))
    text=re.sub(r'⟦([^⟧]+)⟧',r' \1 ',text)
    text=re.sub(r'\s+',' ',text).strip()
    if re.fullmatch(r'(?i)appendix\s+[A-Z]',text):return text,''
    match=TAIL.fullmatch(text.strip())
    if match and folio(match[2]) and re.search(r'[^\W\d_]',match[1]):
        page_val = match[2]
        has_leaders = bool(re.search(r'[.·…⋯]{2,}\s*'+re.escape(page_val)+r'\s*$', text.strip()))
        if page_val.isdigit():
            pnum = int(page_val)
            # 标题末尾逗号紧跟的 4 位历史年份（如 'funeral, 1746'、'Two thermolamps, 1802'）不是目录页码
            if not has_leaders and 1400 <= pnum <= 2099 and re.search(r',\s*'+re.escape(page_val)+r'\s*$', text.strip()):
                return text.strip(), ''
            if max_page is not None and pnum > max(max_page + 40, 450):
                return text.strip(), ''
        return match[1].rstrip(' .·…⋯,\t'),page_val
    return text.strip(),''


def numbered_title(text):
    match=NUMBER.match(text)
    if match and not match[1] and match[2].isalpha() and not re.fullmatch(r'[IVXLCDM]+',match[2]):
        return None
    return match


def visual_lines(rows):
    """合并同一基线的标题、作者和页码碎块；调用方先分目录栏。"""
    groups=[]
    for row in sorted(rows,key=lambda r:(r['y'],r['x'])):
        if not row['t'].strip():continue
        if groups and abs(row['y']-groups[-1][0]['y']) <= .48*max(row['s'],groups[-1][0]['s']):
            groups[-1].append(row)
        else:groups.append([row])
    result=[]
    for group in groups:
        group.sort(key=lambda r:r['x'])
        first=dict(group[0])
        first.update(t=' '.join(r['t'].strip() for r in group),
                     x=min(r['x'] for r in group),x1=max(r.get('x1',r['x']) for r in group),
                     s=max(r['s'] for r in group))
        result.append(first)
    return result


def toc_columns(rows):
    """两个有独立页码对齐线的目录栏按先左后右读取。"""
    if not rows:return []
    width=rows[0].get('pw',max(r.get('x1',r['x']) for r in rows))
    tracks=[]
    for row in rows:
        if folio(row['t'].strip()) and row['x']>.25*width and .08*row['ph']<row['y']<.92*row['ph']:
            x=row.get('x1',row['x'])
            group=next((g for g in tracks if abs(median(g)-x)<14),None)
            if group is None:tracks.append([x])
            else:group.append(x)
    tracks=sorted((median(g),len(g)) for g in tracks if len(g)>=3)
    if len(tracks)>=2 and tracks[-1][0]-tracks[0][0]>.25*width:
        split=(tracks[0][0]+tracks[-1][0])/2
        left=[r for r in rows if r['x']<split]
        right=[r for r in rows if r['x']>=split]
        return [left,right]
    entries=[r for r in rows if locator(r['t'])[1] and r.get('x1',r['x'])-r['x']<.56*width]
    left=[r for r in entries if r['x']<.35*width]
    right=[r for r in entries if r['x']>.5*width]
    if len(left)>=3 and len(right)>=3 and max(r.get('x1',r['x']) for r in left)<min(r['x'] for r in right):
        split=(max(r.get('x1',r['x']) for r in left)+min(r['x'] for r in right))/2
        return [[r for r in rows if r['x']<split],[r for r in rows if r['x']>=split]]
    return [rows]


def strip_furniture(lines):
    def furniture(row):
        text=row['t'].strip()
        edge=row['y']<.065*row['ph'] or row['y']>.88*row['ph']
        return LEADERS.fullmatch(text) or (edge and (
            folio(text) or re.fullmatch(r'[ivxlcdmIl1]{1,9}',text,re.I) or TOC_HEADING.fullmatch(text)))
    return [r for r in lines if not furniture(r)]


def toc_lines(rows):
    return [visual_lines(column) for column in toc_columns(strip_furniture(rows))]


def person(text):
    from bibliographic_credit import person_name
    return not PART.match(text) and not re.search(r'(?i)\b(?:college|library|bibliotheca|museum|foundation)\b',text) and person_name(text)


def parse_toc(rows,*,figures=False,continued=False,columns=None,max_page=None):
    units=[]
    is_ocr_like = any(r.get('ocr') or r.get('ocr_layer') for r in rows)
    author_size_ratio = .86 if is_ocr_like else .96
    for lines in toc_lines(rows) if columns is None else columns:
        pending=None;current=None
        # Numbered chapter rows determine the main indentation, independently on each page.
        numbered=[r for r in lines if numbered_title(locator(r['t'], max_page=max_page)[0])]
        chapter_x=median(r['x'] for r in numbered) if numbered else min((r['x'] for r in lines),default=0)
        sizes=[r['s'] for r in numbered]
        chapter_size=median(sizes) if sizes else 0
        for row in lines:
            text=row['t'].strip()
            if TOC_HEADING.fullmatch(text) or LIST_HEADING.fullmatch(text):continue
            title,page=locator(text, max_page=max_page)
            if PART.match(title):
                current={'kind':'toc_entry','title':title,'number':'','page':page,'level':0,'entry_type':'part'}
                units.append(current);pending=None;continue
            number='';numbered=numbered_title(title)
            if numbered and not (not figures and pending and row['s']<pending['_size']*author_size_ratio and person(title)):
                prefix,number,title=numbered.groups()
                if prefix:number=prefix+' '+number
            if page:
                author=''
                # Explicit author credits are never mixed into title/page columns (disabled for figure lists).
                if not figures:
                    credit=re.match(r'(?is)^(.*?)\s+(?:[—–]|/|\bby\b)\s+(.+)$',title)
                    if credit and person(credit[2]):title,author=credit[1],credit[2]
                if pending:
                    credit_text=(pending.get('author','')+' '+title).strip()
                    if not figures and pending['title'] and row['s']<pending['_size']*author_size_ratio and (
                            pending.get('author') or person(title)):
                        author=credit_text;title=pending['title'];number=pending.get('number','')
                    else:title=(pending['title']+' '+title).strip();number=pending.get('number','') or number
                    level=pending['level'];pending=None
                elif figures:level=0
                elif number or re.fullmatch(r'(?i)(?:references|select bibliography|bibliography|index(?:\s+of\s+\w+)?|preface|foreword|prologue|epilogue|acknowledg(?:e)?ments?|list of figures|list of tables|参考文献|索引|前言|致谢)',title):level=1
                elif (chapter_size and row['s']<chapter_size*.94 and row['x']>chapter_x+9) or (not numbered and row['x']>chapter_x+10):level=2
                else:level=1
                current={'kind':'toc_entry','title':title,'number':number,'page':page,'level':level,'entry_type':'item',
                         '_size':row['s'],'_x':row['x']}
                if author:current['author']=author
                units.append(current)
            elif not figures and pending and row['s']<pending['_size']*author_size_ratio and (person(text) or CREDIT_CONNECTOR.search(text)):
                pending['author']=(pending.get('author','')+' '+text).strip()
            elif current and current.get('entry_type')=='part' and len(text)<180:
                current['subtitle']=(current.get('subtitle','')+' '+text).strip()
                current=None
            elif not figures and current and person(text) and row['s']<current.get('_size',0)*author_size_ratio:
                current['author']=(current.get('author','')+' '+text).strip()
            elif re.fullmatch(r'(?i)(?:appendix\s+[A-Z\d]+|epilogue|appendices|附录[一二三四五六七八九十A-Z\d]*)',text):
                appendix=bool(re.match(r'(?i)^appendix\s+|^附录',text))
                pending={'title':'' if appendix else text,'number':text if appendix else '','level':1,'_size':row['s']}
            elif text:
                if pending:
                    pending['title']+=' '+title
                else:pending={'title':title,'number':number,'level':1 if row['x']<=chapter_x+10 else 2,'_size':row['s']}
        if pending:
            units.append({'kind':'toc_entry','title':pending['title'],'number':pending.get('number',''),
                          'page':'','level':pending['level'],'entry_type':'unpaged'})
    for unit in units:
        unit.pop('_size',None);unit.pop('_x',None)
    return units


def literal(text):
    if re.fullmatch(r'[\dXx\s.,′’:/()—–-]+',text):return True
    return bool(re.match(r'^[A-Z]{1,5}\d',text) or re.fullmatch(r'(?i)p\.\s*cm\.',text)
                or re.search(r'(?i)\bdc\d+\b',text) and len(text.split())<8)


def poor_legacy_front(page,text):
    """只对有旧 OCR 字体的高度乱码前置页请求本地重扫。"""
    if not any(('invisibleocr' in f[3].casefold() or 'glyphless' in f[3].casefold()) for f in page.get_fonts()):return False
    tokens=text.split()
    if len(tokens)<15:return False
    broken=sum(bool(re.search(r'[A-Za-z][^\w’\x27-][A-Za-z]|[a-z][A-Z][a-z]',t))
               or sum(c.isalpha() for c in t)<3 for t in tokens)
    return broken/len(tokens)>.43


def reconcile_toc(native,scanned,*,prefer_scanned_page=False,max_page=None):
    """保留原生目录条目与页码，用同位置 OCR 补回粘词空格、漏扫页码和漏掉的章号。"""
    left=[r for col in toc_lines(native) for r in col];right=[r for col in toc_lines(scanned) for r in col];used=set();out=[]
    for row in left:
        choices=[(SequenceMatcher(None,key(row['t']),key(other['t'])).ratio(),i,other)
                 for i,other in enumerate(right) if i not in used and abs(row['y']-other['y'])<max(row['s'],other['s'])*1.2]
        score,i,other=max(choices,default=(0,-1,None),key=lambda v:v[0])
        value=dict(row)
        if score>=.72:
            used.add(i)
            if literal(row['t']) or ISBN.fullmatch(row['t']):out.append(value);continue
            old_title,old_page=locator(row['t'], max_page=max_page);new_title,new_page=locator(other['t'], max_page=max_page)
            if old_page and not new_page:
                if old_page.isdigit():
                    new_title=re.sub(re.escape(old_page)+r'$','',new_title).rstrip()
                else:
                    last=new_title.split()[-1] if new_title.split() else ''
                    roman_key=lambda s:s.casefold().replace('l','i').replace('1','i')
                    if re.fullmatch(r'[ivxlcdmIl1]+',last,re.I) and SequenceMatcher(None,roman_key(last),roman_key(old_page)).ratio()>.6:
                        new_title=new_title[:-len(last)].rstrip()
            old_number=numbered_title(old_title);new_number=numbered_title(new_title)
            prefix=''
            if old_number:
                p,n,old_title=old_number.groups();prefix=(p+' ' if p else '')+n
            if new_number:
                p,n,new_title=new_number.groups()
                if not prefix:prefix=(p+' ' if p else '')+n
            if new_title.startswith(('（','(')) and not old_title.startswith(('（','(')):
                new_title=new_title.lstrip('（( ')
            if '©' in old_title and '©' not in new_title:new_title='©'+new_title
            if len(new_title.split()) < len(old_title.split()):
                new_title=restore_spacing(old_title,new_title)
            leading=re.match(r'^[.·…⋯ ]{2,}',old_title)
            if leading:new_title=leading[0]+new_title.lstrip(' .·…⋯')
            chosen_page = (new_page or old_page) if prefer_scanned_page else (old_page or new_page)
            value['t']=(prefix+' ' if prefix else '')+new_title+(' '+chosen_page if chosen_page else '')
            value['x']=min(row['x'],other['x'])
        out.append(value)
    return out


def restore_spacing(original,recognized):
    """OCR 改善字形却粘词时，按字符对齐复用原文字层的空格边界。"""
    def parts(text):
        chars=[];spaces=set()
        for ch in text:
            if ch.isspace():spaces.add(len(chars))
            else:chars.append(ch)
        return chars,spaces
    old,old_spaces=parts(original);new,new_spaces=parts(recognized)
    matching=SequenceMatcher(None,[c.casefold() for c in old],[c.casefold() for c in new]).get_opcodes()
    for position in old_spaces:
        for tag,a,b,c,d in matching:
            if a<position<=b:
                target=c+position-a if tag=='equal' else d if position==b else c+round((position-a)*(d-c)/max(1,b-a))
                new_spaces.add(target);break
    return ''.join((' ' if i in new_spaces else '')+ch for i,ch in enumerate(new)).strip()


def recover_toc_numbers(page,rows):
    """相邻章号有缺口时，只接受左侧局部图像中高置信度读到的编号。"""
    if not rows or not page.get_images():return rows,0
    parsed=[numbered_title(locator(row['t'])[0]) for row in rows]
    numbered=[(i,int(m[2])) for i,m in enumerate(parsed) if m and m[2].isdigit()]
    if len(numbered)<2:return rows,0
    chapter_x=median(rows[i]['x'] for i,n in numbered)
    size=median(rows[i]['s'] for i,n in numbered)
    recovered=0
    for index,row in enumerate(rows):
        if parsed[index] or not locator(row['t'])[1] or row['s']<size*.94 or row['x']<=chapter_x+10:continue
        previous=[(i,n) for i,n in numbered if i<index]
        following=[(i,n) for i,n in numbered if i>index]
        if not previous or not following or following[0][1]!=previous[-1][1]+2:continue
        expected=str(previous[-1][1]+1)
        right=min(row['x']-2,chapter_x+24)
        if right<=chapter_x:continue
        import pymupdf
        import numpy as np
        from pdf_extract import _ocr_full
        rect=pymupdf.Rect(max(0,chapter_x-3),max(0,row['y']-3),right,row['y']+row['s']*1.55)
        pix=page.get_pixmap(dpi=400,alpha=False,clip=rect)
        image=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,pix.n)
        result,_=_ocr_full()[1](image,use_det=False,use_cls=False,use_rec=True)
        if result and str(result[0][0]).strip()==expected and result[0][1]>=.9:
            row['t']=expected+' '+row['t'];row['x']=chapter_x;recovered+=1
    return rows,recovered


def _collapse_spaced_label(text):
    s = text.strip()
    if re.fullmatch(r'[A-Za-z](?:[ \t]+[A-Za-z]){3,24}', s):
        return re.sub(r'[ \t]+', '', s)
    return s


def _is_substantive_prose_page(rows):
    """判断页面是否包含实质性连续叙述正文（如导言、译者序、丛书序），避免误删。"""
    if not rows:
        return False
    texts = [r['t'].strip() for r in rows if r.get('t', '').strip()]
    total_chars = sum(len(t) for t in texts)
    if total_chars < 400:
        return False
    long_lines = sum(1 for t in texts if len(t) >= 42 and not re.search(r'[.·…⋯]{4,}|\.\s+\.\s+\.', t))
    return long_lines >= 5


def find_contents(inspected, *, max_page=None):
    """Use the same column and locator rules to recognize and parse the contents."""
    tables = {}
    active = None
    for index, rows in inspected.items():
        heading = ''
        for r in rows:
            if r['y'] < .32 * r['ph']:
                cand = _collapse_spaced_label(r['t'])
                if TOC_HEADING.fullmatch(cand) or LIST_HEADING.fullmatch(cand):
                    heading = cand
                    break
        kind = ('figures' if LIST_HEADING.fullmatch(heading) else 'toc') if heading else active
        lines = [r for column in toc_lines(rows) for r in column] if (kind or index < 20) else []
        if not kind and index < 20:
            located = [r for r in lines if locator(r['t'], max_page=max_page)[1]]
            dotted = sum(1 for r in located if re.search(r'[.·…⋯]{3,}|\.\s+\.\s+\.', r['t']))
            prose_lines = sum(1 for r in lines if len(r['t']) > 110 and not re.search(r'[.·…⋯]{3,}|\.\s+\.\s+\.', r['t']))
            if len(located) >= 6 and (dotted >= 4 or prose_lines <= 1):
                kind = 'toc'
        count = sum(bool(locator(r['t'], max_page=max_page)[1]) for r in lines) if kind else 0
        non_head = [r for r in lines if not (TOC_HEADING.fullmatch(_collapse_spaced_label(r['t'])) or LIST_HEADING.fullmatch(_collapse_spaced_label(r['t'])))]
        prose_cnt = sum(1 for r in non_head if len(r['t']) > 105)
        # 扫描书旧隐藏文字层常漏掉整列右侧页码，但页面顶部明确标有 Contents / Illustrations 且满页短目录行
        unpaged_explicit_toc = bool(heading and len(non_head) >= 5 and prose_cnt <= 1)
        active = kind if (count >= (3 if heading else 4) or unpaged_explicit_toc) else None
        if active:
            tables[index] = (active, heading)
    return tables


def book_title_match(rows, entry, *, anywhere=False):
    """Match a contents title against consecutive lines in the opening header (or in-page section break)."""
    title=key(' '.join((entry['title'],entry.get('subtitle',''))))
    number=key(entry.get('number',''))
    keys={title}
    if number:
        keys.update((number+title,'chapter'+number+title))
        if (short:=re.search(r'\d+$',number)):
            keys.add(short[0]+title)
    y_max = .88 if anywhere else .31
    for start,row in enumerate(rows):
        if not .07*row['ph']<=row['y']<y_max*row['ph']:continue
        text=''
        for end in range(start,min(start+4,len(rows))):
            line=rows[end]
            if line['y']>=y_max*line['ph'] or (end>start and line['y']-rows[end-1]['y']>65):break
            text+=key(line['t'])
            if text in keys:return start,end+1
            if not any(value.startswith(text) for value in keys):break
    return None


def aligned_book_contents(inspected, tables, *, max_page=None):
    """Confirm the relation between printed locators and PDF page indices."""
    from collections import Counter
    from document_policy import ACK, FRONT

    entries = [entry for i,(kind,_) in tables.items() if kind=='toc' for entry in parse_toc(inspected[i], max_page=max_page)
               if entry['page'].isdigit() and not (ACK.fullmatch(entry['title']) or FRONT.fullmatch(entry['title']))]
    matches = set()
    for index, rows in inspected.items():
        if index in tables or index<=min(tables,default=-1):
            continue
        for entry in entries:
            if book_title_match(rows,entry):
                matches.add((index,index+1-int(entry['page'])))
    offsets=Counter(offset for _,offset in matches)
    best=offsets.most_common(2)
    if not best or best[0][1]<2 or len(best)>1 and best[0][1]==best[1][1]:
        return {}
    offset=best[0][0]
    return {int(entry['page'])+offset-1:entry for entry in entries}


def apply_book_title(rows, entry):
    match=book_title_match(rows,entry,anywhere=entry.get('level',1)>=2)
    if not match:
        return False
    start,end=match
    group=rows[start:end]
    printed=key(' '.join(row['t'] for row in group))
    number=entry.get('number','')
    title=entry['title']
    if entry.get('subtitle'):
        title+=' '+entry['subtitle']
    if number and printed!=key(title):
        title=number.rstrip('.')+'. '+title if number.isdigit() else number+' '+title
    level=min(6,2+max(0,entry['level']-1))
    first=dict(group[0],t=title,heading=level,separate_heading=True,
               y1=group[-1].get('y1',group[-1]['y']+group[-1]['s']))
    first.pop('byline',None)
    first.pop('heading_group',None)
    rows[start:end]=[first]
    if start+1<len(rows) and key(rows[start+1]['t'])==key(entry.get('author','')):
        credit=rows[start+1]
        credit.pop('heading',None)
        credit['byline']=True
    return True


def prepare_book_pages(path,pages,page_indices=None):
    """Assign PDF pages to the contents, an excluded front section, or body flow."""
    import pymupdf
    from pdf_extract import native_page_rows, ocr_pages
    from document_policy import publication_pages
    with pymupdf.open(path) as doc:
        selected=list(page_indices) if page_indices is not None else list(range(len(doc)))
        ordinary=dict(zip(selected,pages))
        publication=publication_pages(pages,selected)
        outline_chapters={p-1 for _,title,p in doc.get_toc() if p>1 and CHAPTER_ONE.match(title)}
        extracted_chapters={i for i,rows in ordinary.items()
                            if any(CHAPTER_ONE.match(r['t'].strip()) and r['y']<.35*r['ph'] for r in rows)}
        hints=outline_chapters|extracted_chapters
        inspection_limit=min(len(doc),max(64,min(hints,default=-1)+1))
        inspected={}
        for index in range(inspection_limit):
            rows=native_page_rows(doc[index],index)
            if len(' '.join(r['t'] for r in rows))<80 and any(r.get('ocr') for r in ordinary.get(index,())):
                rows=ordinary[index]
            inspected[index]=rows

        max_page = len(doc)
        tables=find_contents(inspected, max_page=max_page)
        # 在对齐正文起点前，先对漏扫右侧页码或含劣质隐藏 OCR 层的目录页进行本地 RapidOCR 补扫
        rescanned={}
        for i in sorted(tables):
            rows=inspected[i]
            page=doc[i]
            content=' '.join(r['t'] for r in rows)
            lines=[r for col in toc_lines(rows) for r in col if not (TOC_HEADING.fullmatch(_collapse_spaced_label(r['t'])) or LIST_HEADING.fullmatch(_collapse_spaced_label(r['t'])))]
            paged_cnt=sum(bool(locator(r['t'], max_page=max_page)[1]) for r in lines)
            has_legacy_ocr=any(('invisibleocr' in f[3].casefold() or 'glyphless' in f[3].casefold()) for f in page.get_fonts())
            if poor_legacy_front(page,content):
                rescanned[i]='replace'
            elif page.get_images() and lines and (paged_cnt < max(3, .45 * len(lines)) or (has_legacy_ocr and paged_cnt < .65 * len(lines))):
                rescanned[i]='merge_pages'
            elif page.get_images() and len(re.findall(r'\b[a-z]+[A-Z][a-z]+|\bof[A-Z]',content))>=2:
                rescanned[i]='merge'
        if rescanned:
            fresh,_,_=ocr_pages(Path(path),list(rescanned))
            for i,rows in zip(rescanned,fresh):
                if rows:
                    if rescanned[i]=='replace':
                        inspected[i]=rows
                    elif rescanned[i]=='merge_pages':
                        reconciled=reconcile_toc(inspected[i],rows,prefer_scanned_page=True,max_page=max_page)
                        rec_lines=[r for col in toc_lines(reconciled) for r in col]
                        fresh_lines=[r for col in toc_lines(rows) for r in col]
                        rec_paged=sum(bool(locator(r['t'], max_page=max_page)[1]) for r in rec_lines)
                        fresh_paged=sum(bool(locator(r['t'], max_page=max_page)[1]) for r in fresh_lines)
                        inspected[i]=reconciled if rec_paged >= max(3, int(fresh_paged * .8)) else rows
                    else:
                        inspected[i]=reconcile_toc(inspected[i],rows,max_page=max_page)
            # 目录首尾页补扫后再确认一次连续跨页插图目录（如 Page 10 补扫出页码后接续无表头的 Page 11-12）
            tables=find_contents(inspected, max_page=max_page)

        explicit_chapters=(hints|{i for i,rows in inspected.items()
            if any(CHAPTER_ONE.match(r['t'].strip()) and r['y']<.35*r['ph'] for r in rows)})-tables.keys()
        has_publication=bool(publication or publication_pages(inspected.values(),inspected.keys()))
        # 若前 64 页仅包含第 1 章，按已识别目录页码定向补检后续章首页以确认精确页码偏移
        if tables:
            toc_pages = [
                int(e['page']) for ti, (tk, _) in tables.items() if tk == 'toc'
                for e in parse_toc(inspected[ti], max_page=max_page)
                if e['page'].isdigit() and e.get('level', 1) <= 1
            ]
            for tp in toc_pages[:8]:
                for cand_idx in range(max(0, tp - 1), min(len(doc), tp + 36)):
                    if cand_idx not in inspected:
                        inspected[cand_idx] = ordinary.get(cand_idx) if cand_idx in ordinary else native_page_rows(doc[cand_idx], cand_idx)
        aligned=aligned_book_contents(inspected,tables,max_page=max_page) if tables else {}
        confirmed=[i for i,entry in aligned.items() if i in inspected and book_title_match(inspected[i],entry,anywhere=entry.get('level',1)>=2)]
        opening=(min((*confirmed,*explicit_chapters),default=None) if tables or has_publication and len(doc)>=20 else None)
        special={i:[] for i in publication}
        first_table=min(tables) if tables else None
        if first_table is not None:
            special.update((i,[]) for i in selected if i<first_table)
        if opening is not None:
            tables={i:table for i,table in tables.items() if i<opening}
            for i in selected:
                if i<opening and i not in tables and i not in special:
                    if first_table is None or i<first_table or not _is_substantive_prose_page(inspected.get(i, ordinary.get(i, []))):
                        special[i]=[]
        for i,rows in ordinary.items():
            if rows and all(re.fullmatch(r'(?i)this page intentionally left blank[.\s]*',r['t'].strip()) for r in rows):
                special[i]=[]
            if i in aligned and i not in special:
                apply_book_title(rows,aligned[i])

        table_pages=[i for i in selected if i in tables]
        recovered=0
        late_rescanned=[i for i in table_pages if i not in rescanned and doc[i].get_images()
                        and any(('invisibleocr' in f[3].casefold() or 'glyphless' in f[3].casefold()) for f in doc[i].get_fonts())]
        if late_rescanned:
            fresh,_,_=ocr_pages(Path(path),late_rescanned)
            for i,rows in zip(late_rescanned,fresh):
                if rows:
                    inspected[i]=reconcile_toc(inspected[i],rows,prefer_scanned_page=True,max_page=max_page)
                    rescanned[i]='merge_pages'

        for i in table_pages:
            kind,heading=tables[i]
            columns=toc_lines(inspected[i])
            if kind=='toc':
                repaired=[recover_toc_numbers(doc[i],column) for column in columns]
                columns=[column for column,_ in repaired]
                recovered+=sum(count for _,count in repaired)
            heading=heading or ('Contents' if kind=='toc' else 'List of Figures')
            heading=re.sub(r'(?i)^(?:[ivxlcdm]+|\d+)\s+|\s+[ivxlcdm\d]+$','',heading)
            units=[] if i-1 in table_pages and tables[i-1][0]==kind else [{'kind':'toc_heading','text':heading}]
            units+=parse_toc(inspected[i],figures=kind=='figures',columns=columns,max_page=max_page)
            special[i]=units

    excluded=sum(not units for units in special.values())
    engine=f'+前置目录和材料筛选（目录{len(table_pages)}页，跳过{excluded}页）' if special else ''
    if rescanned:
        engine+=f'+目录重扫（{len(rescanned)}页）'
    if recovered:
        engine+=f'+目录章号复扫（{recovered}处）'
    return [ordinary[i] if i not in special else [] for i in selected],special,engine


def merge_front_pages(md,mapping,special):
    from markdown_blocks import split_blocks
    blocks=split_blocks(md);out=[];mapped=[];pending=sorted(special)
    if len(blocks)!=len(mapping):raise ValueError('前置页结构化的段落与页码映射不一致。')
    def emit(page):
        for unit in special[page]:out.append(pack(unit));mapped.append({page})
    for block,pg in zip(blocks,mapping):
        while pending and pg and pending[0]<min(pg):emit(pending.pop(0))
        out.append(block);mapped.append(pg)
    for page in pending:emit(page)
    return '\n\n'.join(out),mapped


def fields(unit):
    names={'toc_entry':('title','subtitle','author'),'toc_heading':('text',),'front_heading':('text',),
           'field':('text',),'identifier':('description',)}.get(unit['kind'],())
    values=[(name,unit[name]) for name in names if unit.get(name) and not unit.get('fixed')]
    if unit['kind']=='toc_entry' and unit.get('subtitle'):
        values=[(name,text+'\n'+unit['subtitle'] if name=='title' else text) for name,text in values if name!='subtitle']
    return values


def translate_field(client,text,terms,translator,heading=False):
    # The existing model service already protects [[...]] tokens. No identifier reaches the model as editable text.
    values=[]
    def replace(match):values.append(match[0]);return f'[[BOOKFRONT{len(values)-1}]]'
    protected=re.sub(r'\b[A-Z]{1,8}\d[\w.′’—–/:-]*|(?<!\w)\d+(?:[./′’—–-]\d+)*',replace,text)
    result=translator(client,('# ' if heading else '')+protected,terms)
    if heading:result=re.sub(r'^\s*#{1,6}\s+','',result).strip()
    for i,value in enumerate(values):
        token=f'[[BOOKFRONT{i}]]'
        if result.count(token)!=1:raise ValueError('前置信息中的编号或年份未完整保留。')
        result=result.replace(token,value)
    if re.search(r'\[\[BOOKFRONT\d+\]\]',result):raise ValueError('前置信息含多余编号占位符。')
    return result


def cell(text):
    return str(text).replace('|','\\|').replace('\n','<br/>')


def render_toc(entries,output_format='bilingual'):
    author=any(unit.get('author') for unit,zh in entries)
    columns=['目录项（原文）','中文'] if output_format=='bilingual' else ['目录项' if output_format=='original' else '中文目录']
    if author:columns.append('作者')
    columns.append('原书页码')
    rows=['| '+' | '.join(columns)+' |','| '+' | '.join(['---']*(len(columns)-1)+['---:'])+' |']
    for unit,zh in entries:
        indent='　'*unit.get('level',1)
        number=unit.get('number','')
        title=(number+' ' if number else '')+unit['title']
        translated_number=re.sub(r'(?i)^(?:chapter|chapitre|kapitel)\s+(.+)$',r'第\1章',number)
        translated_number=re.sub(r'(?i)^appendix\s+(.+)$',r'附录 \1',translated_number)
        translated=(translated_number+' ' if number else '')+zh.get('title','') if zh.get('title') else zh.get('_status','')
        if unit.get('subtitle'):
            title+='<br/>'+unit['subtitle'];translated+=('<br/>'+zh.get('subtitle','')) if zh.get('subtitle') else ''
        if unit.get('entry_type')=='part':title='**'+title+'**';translated='**'+translated+'**' if translated else ''
        original=indent+cell(title);translated=indent+cell(translated) if translated else ''
        credit=unit.get('author','')
        if output_format=='chinese' and zh.get('author'):credit=zh['author']
        elif zh.get('author') and zh['author']!=credit:credit+='<br/>'+zh['author']
        texts=[original,translated] if output_format=='bilingual' else [original if output_format=='original' else translated or original]
        if author:texts.append(cell(credit))
        texts.append(cell(unit.get('page','')))
        rows.append('| '+' | '.join(texts)+' |')
    return '\n'.join(rows)


def render_unit(unit,zh,output_format='bilingual'):
    kind=unit['kind'];text=unit.get('text','');translation=zh.get('text','')
    if output_format=='chinese' and translation:text=translation;translation=''
    if kind in ('toc_heading','front_heading'):
        return '#' * unit.get('level',2)+' '+text+(' · '+translation if translation and translation!=text else '')
    if kind=='identifier':
        description=unit.get('description','');translated=zh.get('description','')
        return '**'+unit['label']+'：** `'+unit['code']+'`'+(' '+description if description else '')+(' / '+translated if translated and translated!=description else '')
    if kind=='literal':return text
    if kind=='blank':return text+'\n\n（此页有意留白。）'
    labels={'title':'书名','author':'作者','publisher':'出版','credit':'出版地／题名说明'}
    if unit.get('role') in labels:
        return '**'+labels[unit['role']]+'：** '+text+('\n\n'+translation if translation else '')
    prefix='> ' if unit.get('role') in ('epigraph','attribution') else ''
    return prefix+text+('\n\n'+prefix+translation if translation else '')


def render_prepared(md,output_format='bilingual'):
    """未开始翻译的首次检查点也使用可阅读的版式，不显示内部记录。"""
    from markdown_blocks import split_blocks
    out=[];toc=[]
    def flush():
        if toc:out.append(render_toc(toc,output_format));toc.clear()
    for block in split_blocks(md):
        unit=unpack(block)
        if unit and unit['kind']=='toc_entry':toc.append((unit,{'_status':'等待翻译'}))
        else:
            flush();out.append(render_unit(unit,{}) if unit else block)
    flush()
    return '\n\n'.join(out)


def source_text(unit):
    return ' '.join(str(unit.get(name,'')) for name in ('number','title','subtitle','author','text','label','code','description','page')).strip()
