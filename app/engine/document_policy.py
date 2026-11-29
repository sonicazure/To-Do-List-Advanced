"""定稿方式、前置材料筛选与逐块完整性核验。"""
import re
from reference_rules import SECTION_BREAK,heading_text
from markdown_blocks import split_blocks
from book_frontmatter import unpack,CHAPTER_ONE,TOC_HEADING,LIST_HEADING

FINAL_FORMATS={'original':'原文提取','chinese':'中文译文','bilingual':'中外对照'}
ACK=re.compile(r'(?i)^(?:acknowledg(?:e)?ments?|致谢|致謝|鸣谢|鳴謝|remerciements|danksagung)\s*[:：.]?$')
FRONT=re.compile(r'(?i)^(?:copyright(?:\s+page)?|title(?:\s+page)?|half[ -]title|cover|dedication|'
                 r'preface|foreword|about the author|also by|'
                 r'版权(?:页|信息)?|版權頁|扉页|封面|献辞|献词|前言|序言|序篇|作者简介|编者说明)$')


def final_format(value=None,mode='translate'):
    value=value or ('original' if mode=='archive' else 'bilingual')
    if value not in FINAL_FORMATS:raise ValueError('无效的定稿方式。')
    return value


def publication_pages(pages,indices):
    """只去掉独立出版页；正文页脚的一句版权声明不能使整页被丢弃。"""
    excluded=set()
    for i,rows in zip(indices,pages):
        lines=[r['t'].strip() for r in rows if r['t'].strip()]
        text=' '.join(lines)
        strong=sum(bool(re.search(pattern,text,re.I)) for pattern in (
            r'copyright\s*(?:©\s*)?\d{4}|©\s*\d{4}',r'all rights reserved',r'ISBN',r'cataloging.in.publication',
            r'without.*permission',r'published by',r'版权所有'))
        body=any(re.match(r'(?i)^(?:abstract|introduction|摘要|引言|第[一1]章|chapter\s+(?:1|one))\b',s) for s in lines)
        top_notice=any(re.match(r'(?i)^(?:copyright|©\s*\d|ISBN|library of congress catalog|版权所有)',r['t'].strip())
                       and r.get('y',0)<.6*r.get('ph',700) for r in rows)
        if strong>=3 and len(text)<3500 and not body and top_notice:excluded.add(i)
    return excluded


def filter_material(md,mapping=None):
    """移除明确的致谢／版权章节；有第一章边界的书籍只保留前置目录。"""
    blocks=split_blocks(md);keep=[];mapped=[];excluded=[]
    first_chapter=None if mapping is not None else next(
        (i for i,b in enumerate(blocks) if CHAPTER_ONE.match(heading_text(b.splitlines()[0]))),None)
    has_toc=first_chapter is not None and any(TOC_HEADING.fullmatch(heading_text(b.splitlines()[0])) for b in blocks)
    skipping=None;in_toc=False
    for i,block in enumerate(blocks):
        unit=unpack(block);first=block.splitlines()[0];title=heading_text(first)
        heading=re.match(r'^\s*(#{1,6})\s+',first)
        level=len(heading[1]) if heading else 2
        standalone=len(block.splitlines())==1 and len(title)<100
        if block==SECTION_BREAK:skipping=None;in_toc=False
        toc=bool(TOC_HEADING.fullmatch(title) or LIST_HEADING.fullmatch(title))
        if heading and not toc:in_toc=False
        if toc:in_toc=True;skipping=None
        reason=''
        if unit:
            if unit['kind'] not in ('toc_heading','toc_entry'):reason='前置出版材料'
        elif standalone and (ACK.fullmatch(title) or mapping is None and FRONT.fullmatch(title)):
            skipping=level;in_toc=False;reason='致谢或前置出版材料'
        elif skipping is not None:
            if heading and (level<=skipping or re.match(r'(?i)^(?:introduction|prologue|chapter\b|part\b|book\b|第[一1]章)', title)):
                skipping=None
            elif block!=SECTION_BREAK:reason='致谢或前置出版材料'
        # Raw text/Word books with a clear chapter-one boundary use the same rule.
        if (not reason and not unit and first_chapter is not None and has_toc and i<first_chapter
                and not in_toc and block!=SECTION_BREAK):reason='正文前非目录材料'
        if reason:
            excluded.append({'index':i+1,'reason':reason,'pages':sorted(mapping[i]) if mapping is not None else []})
        else:
            keep.append(block)
            if mapping is not None:mapped.append(mapping[i])
    return '\n\n'.join(keep),mapped if mapping is not None else None,excluded


def filter_chapters(chapters):
    first=next((i for i,c in enumerate(chapters) if CHAPTER_ONE.match(c.title) or
                any(CHAPTER_ONE.match(heading_text(line)) for line in c.markdown.splitlines()[:6])),None)
    result=[]
    for i,c in enumerate(chapters):
        title=heading_text(c.title)
        if ACK.fullmatch(title) or FRONT.fullmatch(title):continue
        if first is not None and i<first and not (TOC_HEADING.fullmatch(title) or LIST_HEADING.fullmatch(title)):continue
        result.append(c)
    return result


def completion_check(audit,expected,extra_failures=()):
    """依据准备后应处理的段落逐条检查；不能用完成百分比掩盖漏译。"""
    missing=[];retained=[]
    if len(audit)!=expected:missing.append('段落记录数量与准备结果不一致')
    indices={b['index'] for b in audit}
    if len(indices)!=len(audit):missing.append('段落记录重复')
    if indices!=set(range(1,expected+1)):missing.append('段落记录缺号或超出准备范围')
    for b in audit:
        if b['status'] in ('failed','pending'):
            missing.append(f"第 {b['index']} 段仍未完成")
        elif b['status'] in ('retained','reference','nontranslatable'):
            retained.append(b['index'])
    missing.extend(extra_failures)
    return {'complete':not missing,'expected_blocks':expected,'checked_blocks':len(audit),
            'translated_blocks':sum(b['status'] in ('translated','metadata') for b in audit),
            'retained_blocks':retained,'blocking':missing}
