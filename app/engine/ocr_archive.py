"""PDF 原文归档：本地中英文 OCR、中文版式优化，不调用翻译服务。"""
import re
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median

from app_config import ROOT, APP_DIR
from pdf_extract import extract_pages, ocr_pages
from pdf_document import prepare_pdf_blocks
from translation_service import restore_ocr_md, make_client
from output_files import make_output_path
from selection import compact_selection
from execution_context import check, report

ARCHIVE_DIR = ROOT/'output/original'
REVIEW_DIR = ROOT/'reviews'
CJK = r'\u3400-\u4dbf\u4e00-\u9fff'


def review_identity(path):
    """与 OCR 缓存一样按完整路径、大小、修改时间隔离文档版本。"""
    from execution_context import source_review_identity
    identity = source_review_identity()
    if identity:
        return identity
    identity = f'{path.resolve()}:{path.stat().st_size}:{path.stat().st_mtime_ns}'
    return hashlib.sha256(identity.encode()).hexdigest()


def apply_reviewed_lines(path, pages):
    """应用已对照原图的逐行校对；原文行不再匹配时提示，不做模糊替换。"""
    identity = review_identity(path)
    file = REVIEW_DIR / (identity+'.json')
    if not file.exists():
        return pages, 0
    review = json.loads(file.read_text(encoding='utf-8'))
    if review.get('version') != 1 or review.get('identity') != identity:
        print('    校对记录版本或文档标识不匹配，已跳过。')
        return pages, 0
    copied = [[dict(r) for r in rows] for rows in pages]
    selected = {r['p'] for rows in copied for r in rows}
    count = 0
    for item in review.get('corrections', []):
        page = item['page']-1
        if page not in selected:
            continue
        matches = [r for rows in copied for r in rows if r['p'] == page and r['t'] == item['before']]
        if len(matches) == 1:
            matches[0]['t'] = item['after']
            count += 1
        else:
            print(f'    第 {page+1} 页的一条校对记录与当前 OCR 不一致，已保留当前识别，请复核。')
    return copied, count


def clean_chinese_spaces(text):
    # 只处理横向空白，保留段落、Markdown 缩进和英文词间空格。
    text = re.sub(fr'(?<=[{CJK}])[ \t]+(?=[{CJK}，。；：！？、）》」』“‘])', '', text)
    text = re.sub(fr'(?<=[，。；：！？、（《「『”’])[ \t]+(?=[{CJK}])', '', text)
    # 仅恢复两侧都是数字的小数空白，不把英文句点当作中文段末。
    return re.sub(r'(?<=\d)\.[ \t]+(?=\d)', '.', text)


def merge_chinese_lines(rows):
    """同一视觉行的碎块先合并，再判断缩进与字号；不能把碎块当段首。"""
    merged = []
    for source in sorted(rows, key=lambda r: (r['y'], r['x'])):
        r = dict(source)
        r.pop('heading', None)
        if merged:
            prev = merged[-1]
            same_band = abs(r['y']-prev['y']) <= .35*min(r['s'], prev['s'])
            gap = r['x']-prev.get('x1', r['x'])
            if same_band and 'x1' in prev and gap <= 1.5*min(r['s'], prev['s']):
                if r['t'] != prev['t']:
                    prev['t'] += ' '+r['t']
                prev['x1'] = max(prev['x1'], r.get('x1', r['x']))
                prev['s'] = min(prev['s'], r['s'])
                continue
        merged.append(r)
    return merged


def chinese_layout(pages):
    """在共用脚注归位之前标注段首；不改变原始缓存。"""
    pages = [merge_chinese_lines(rows) for rows in pages]
    counts = Counter()
    for rows in pages:
        counts.update({re.sub(r'\s+', '', r['t']) for r in rows
                       if r['y'] < .10*r['ph'] or r['y'] > .92*r['ph']})
    repeated = {s for s, n in counts.items() if 2 <= len(s) <= 40
                and re.search(fr'[{CJK}]', s) and n >= max(2, len(pages)*.4)}
    result = []
    for rows in pages:
        clean = []
        for r in rows:
            edge = r['y'] < .10*r['ph'] or r['y'] > .92*r['ph']
            if edge and (re.sub(r'\s+', '', r['t']) in repeated
                         or re.fullmatch(r'\s*[-—·]?\s*第?\s*\d+\s*页?\s*[-—·]?\s*', r['t'])):
                continue
            r['t'] = clean_chinese_spaces(r['t'])
            r['t'] = re.sub('[①-⑳]', lambda m: '⟦'+str(ord(m[0])-ord('①')+1)+'⟧', r['t'])
            # 页底脚注的中文注号格式；正文中的普通数字不主动当作注号。
            if r['y'] > .5*r['ph']:
                r['t'] = re.sub(r'^\s*(\d{1,3})[、．]\s*', r'⟦\1⟧', r['t'])
            clean.append(r)
        result.append(clean)
    return result


def mark_chinese_paragraphs(body):
    # 脚注已移开，避免小字脚注干扰字号及缩进统计。
    for rows in body:
        prose = [r for r in rows if len(r['t']) >= 18 and re.search(fr'[{CJK}]', r['t'])]
        if not prose:
            continue
        size = median(r['s'] for r in prose)
        # 行框高度与汉字宽度并不相等；缩进用字宽衡量，页内重新估计左右边界。
        widths = [(r['x1']-r['x']) / len(r['t']) for r in prose if r.get('x1', 0) > r['x']]
        char_width = median(widths) if widths else size
        # 字符串长度可能包含英文或注号；将字宽限制在合理范围。
        char_width = min(size*1.25, max(size*.7, char_width))
        left = median(sorted(r['x'] for r in prose)[:max(1, len(prose)//2)])
        right = max(r.get('x1', 0) for r in prose)
        gaps = [b['y']-a['y'] for a, b in zip(rows, rows[1:]) if size*.8 < b['y']-a['y'] < size*3]
        leading = median(gaps) if gaps else size*1.6
        for i, r in enumerate(rows):
            st = r['t']
            r['chinese_layout'] = True
            r.pop('heading', None)
            prev = rows[i-1] if i else None
            before = r['y']-prev['y'] if prev else float('inf')
            after = rows[i+1]['y']-r['y'] if i+1<len(rows) else float('inf')
            isolated = before > leading*1.5 and after > leading*1.5
            numbered = re.match(r'^(?:第[一二三四五六七八九十百零〇\d]+[章节篇部]|[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[）)])', st)
            center = (r['x']+r.get('x1', r['x']))/2
            centered = abs(center-(left+right)/2) < char_width*2
            right_byline = isolated and len(st) < 12 and r['x'] > left+.6*(right-left)
            if right_byline:
                r['standalone'] = True
            elif (len(st) <= 36 and not re.search(r'[。！？；]$', st)
                    and (numbered or st in ('序', '前言', '后记', '摘要', '关键词', '引言', '结语', '结论', '参考文献')
                         or (isolated and (centered or r['s'] >= size*1.3)))):
                r['heading'] = 2
                r['separate_heading'] = True
            elif isolated and len(st) < 18:
                # 如标题下的右对齐作者名，保留独立块而不冒充小标题。
                r['standalone'] = True
            if i and not r.get('heading'):
                indented = char_width*1.35 <= r['x']-left <= char_width*3.2
                end = re.search(r'[。！？；][”’」』）)]?(?:⟦[^⟧]+⟧)?$', prev['t'])
                short = (prev.get('x1', 0) > prev['x'] and
                         prev['x1'] < right-char_width*2)
                if indented or (end and (short or r['y']-prev['y'] > leading*1.45)):
                    r['break_before'] = True
            elif i == 0 and char_width*1.35 <= r['x']-left <= char_width*3.2:
                # 页首仍有两字缩进，是新段；顶格页首则接续前页未完段落。
                r['break_before'] = True
    return body


def _is_chinese_document(pages):
    """按全书 CJK 字符数量与占比判定中文文档，避免英文书因偶发误识汉字被切入中文排版。"""
    cjk_count = 0
    alpha_count = 0
    for rows in pages:
        for r in rows:
            t = r.get('t', '')
            if not t:
                continue
            cjk_count += len(re.findall(fr'[{CJK}]', t))
            alpha_count += len(re.findall(r'[A-Za-z\u00C0-\u024F]', t))
    total = cjk_count + alpha_count
    if total == 0:
        return False
    return cjk_count >= 30 and (cjk_count / total) >= 0.15


def archive_pdf(path, page_indices=None, language='auto', repair_english=False, target_path=None):
    """输出选页原文；显式开启外文 AI 修复时使用 API，保留原语言。"""
    import pymupdf
    check()
    report('prepare', done=0, total=0)
    path = Path(path)
    if path.suffix.lower() != '.pdf':
        raise ValueError('OCR 原文归档目前仅支持 PDF。')
    if language not in ('auto', 'zh', 'en','other'):
        raise ValueError('语言应为 auto、zh、en 或 other。')
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError('PDF 已加密，请先解密。')
        selected = sorted(set(page_indices if page_indices is not None else range(len(doc))))
        if not selected or any(i < 0 or i >= len(doc) for i in selected):
            raise ValueError('所选页数为空或超出 PDF 范围。')
    pages, engine, _, do_fn = (extract_pages(path,selected,ocr_language='latin') if language=='other'
                               else extract_pages(path,selected))
    chinese = language == 'zh' or (language == 'auto' and _is_chinese_document(pages))
    if chinese:
        # GlyphLessFont 隐藏层来自旧 OCR，错误文字与虚拟字号都不能作为中文归档依据。
        hidden = [i for i, rows in zip(selected, pages) if any(r.get('ocr_layer') for r in rows)]
        if hidden:
            print(f'    中文扫描件旧文字层：重新识别 {len(hidden)} 页（可复用图像 OCR 缓存）', flush=True)
            fresh, _, _ = ocr_pages(path, hidden)
            from pdf_layout import analyze_pages
            replacements = dict(zip(hidden, analyze_pages(fresh)))
            pages = [replacements.get(i, rows) for i, rows in zip(selected, pages)]
            engine += f'+中文图像重识别（{len(hidden)}页）'
    pages, reviewed = apply_reviewed_lines(path, pages)
    if reviewed:
        engine += f'+原图校对（{reviewed}行）'
    if chinese:
        pages = chinese_layout(pages)
    from book_frontmatter import render_prepared
    from pdf_extract import ocr_block_indices
    from footnote_rules import normalize_footnotes
    from markdown_blocks import split_blocks
    md, mapping, pages, structure_engine = prepare_pdf_blocks(
        path, pages, selected, do_fn, body_layout=mark_chinese_paragraphs if chinese else None)
    engine += structure_engine
    if chinese:
        md = clean_chinese_spaces(md)
    elif repair_english and (repair_indices:=ocr_block_indices(pages,mapping)):
        repair_client = make_client()
        try:
            md = restore_ocr_md(md, repair_client, repair_indices=repair_indices)
        finally:
            closer = getattr(repair_client, 'close', None)
            if callable(closer):
                closer()
        engine += '+AI外文修复' if language=='other' else '+AI英文修复'
    if not md.strip():
        raise ValueError('所选页面未提取到文字，未写入归档。')
    blocks,_,_=normalize_footnotes(split_blocks(md),mapping)
    md=render_prepared('\n\n'.join(blocks),'original')
    from document_policy import completion_check
    from execution_context import cache_path
    from translation_progress import atomic_text
    import json
    review=completion_check([{'index':i+1,'status':'retained'} for i in range(len(blocks))],len(blocks))
    review_path=cache_path('completion.json')
    if review_path:atomic_text(review_path,json.dumps(review,ensure_ascii=False,indent=2))
    report('verify',coverage_expected=len(blocks),coverage_checked=len(blocks),coverage_complete=True)
    # 共用组装器的脚注锚点原在引用块内；归档直接输出，需移到块外。
    md = re.sub(r'\n>\n> (\^fn-[\w-]+)', r'\n\n\1', md)
    scope = compact_selection(selected)
    target = Path(target_path) if target_path is not None else make_output_path(path, ARCHIVE_DIR, 'pages-'+scope.replace(',', '_'), kind='original')
    header = (f'# {path.stem}\n\n**来源：** {path.name}\n\n'
              f'> 原文归档：{datetime.now():%Y-%m-%d} ｜ PDF 文件页序 {scope} ｜ {engine}\n\n---\n\n')
    check()
    report('export')
    if target_path is not None:
        from translation_progress import publish_text
        publish_text(target, header+md+'\n')
        return target
    ARCHIVE_DIR.mkdir(parents=True,exist_ok=True)
    temp = target.with_suffix('.md.partial')
    temp.write_text(header+md+'\n', encoding='utf-8')
    temp.replace(target)
    return target


if __name__ == '__main__':
    from task_console import run
    run('archive')
