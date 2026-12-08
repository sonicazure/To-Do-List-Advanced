"""文档翻译流程与批量入口。文本规则、PDF 读取、模型服务各由独立模块负责。"""
import re
import sys
import time
import json
import hashlib
from pathlib import Path
from collections import Counter
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from app_config import (APP_DIR, SRC_DIR, OUT_DIR, RECORD_FILE, SUPPORTED_FORMATS, MODEL, WORKERS, load_glossary)
from reference_rules import SECTION_BREAK, reference_mask
from epigraph_rules import split_epigraph_blocks
from markdown_blocks import split_blocks, front_matter, FRONT_MATTER_LABELS
from pdf_extract import extract_pages, ocr_block_indices
from pdf_document import prepare_pdf_blocks
from translation_rules import translatable,index_mask
from footnote_rules import normalize_footnotes
from book_frontmatter import (unpack as front_unit, fields as front_fields, source_text as front_source,
                             render_toc, render_unit, render_prepared, translate_field)
from translation_service import translate_block, restore_ocr_md, make_client
from output_files import make_output_path
from translation_progress import TranslationProgress, PartialTranslationError, atomic_text
from execution_context import check, report, cache_path, run_tasks, CONTROL_ERRORS
from document_policy import final_format,FINAL_FORMATS,filter_material,filter_chapters,completion_check

def translate_md(md: str, client, terms: list, pages_of: list = None, audit=None, detect_frontmatter=True, translator=None, on_update=None, failures=None,output_format='bilingual') -> str:
    translator = translator or translate_block
    failures = failures if failures is not None else []
    errors = {}
    blocks = split_blocks(md, merge_wrapped_headings=pages_of is None)
    if pages_of is None:
        blocks = split_epigraph_blocks(blocks)
    blocks, pages_of, note_indices = normalize_footnotes(blocks, pages_of)
    book_units={i:unit for i,b in enumerate(blocks) if (unit:=front_unit(b)) is not None}
    book_values={i:{} for i in book_units}
    book_todo=[(i,name,text) for i,unit in book_units.items() for name,text in front_fields(unit) if translatable(text)]
    book_keys={i:{name for j,name,_ in book_todo if j==i} for i in book_units}
    isolated=set(note_indices)|set(book_units)
    items, drops = front_matter(blocks, pages_of, isolated) if pages_of and detect_frontmatter else ({}, set())
    results, skip = [None] * len(blocks), reference_mask(blocks, isolated)
    indexed=index_mask(blocks)
    skip=[(a or b) and not re.match(r'^#{1,6}\s+',block) for a,b,block in zip(skip,indexed,blocks)]
    # 书目保护优先于首页题录启发式，选中书目首页时也不能将条目当作作者/来源送去翻译。
    items = {i: values for i, values in items.items() if not skip[i]}
    drops = {i for i in drops if not skip[i]}
    todo = [(i, b) for i, b in enumerate(blocks)
            if i not in book_units and translatable(b) and not skip[i] and i not in items and i not in drops]
    done = 0
    total = len(todo) + len(book_todo) + sum(1 for it in items.values() for r, t in it
                            if r not in ("doi", "link") and translatable(t))
    item_zh = {}
    pending_indices = {i for i, _ in todo}
    def render():
        out, fm, toc = [], [], []
    
        def flush_fm():
            if fm:
                out.append("\n".join(fm))  # 题录整体一个段落：行尾两空格 = Obsidian 硬换行
                fm.clear()

        def flush_toc():
            if toc:
                out.append(render_toc(toc,output_format));toc.clear()
    
        for i, b in enumerate(blocks):
            if i in book_units:
                flush_fm()
                unit=book_units[i];values=dict(book_values[i])
                if i in errors:values['_status']='翻译失败，保留原文'
                elif not book_keys[i]<=values.keys():values['_status']='等待翻译'
                if unit['kind']=='toc_entry':toc.append((unit,values))
                else:
                    flush_toc();out.append(render_unit(unit,values,output_format))
                continue
            flush_toc()
            if i in errors or (i in pending_indices and not results[i] and i not in items):
                flush_fm()
                pages = sorted(p+1 for p in pages_of[i]) if pages_of and i < len(pages_of) else []
                state = '翻译失败，保留原文' if i in errors else '等待翻译'
                out.append(f'> [!warning] 第 {i+1} 段，PDF 文件页序 {pages}：{state}')
            if b == SECTION_BREAK:
                flush_fm()
                out.append('---')
                continue
            if i in drops:
                continue
            if i in items:
                for role, text in items[i]:
                    zh_lbl, en_lbl = FRONT_MATTER_LABELS[role]
                    lbl = zh_lbl if zh_lbl == en_lbl else f"{zh_lbl} {en_lbl}"
                    zh = item_zh.get((i, role))
                    if output_format!='chinese' or not zh:fm.append(f"**{lbl}：**{text}  ")
                    if zh:
                        fm.append(f"**{zh_lbl}：**{zh}  ")
                continue
            flush_fm()
            if b.startswith('> [!'):
                lines = b.splitlines()
                anchors = [line for line in lines if re.match(r'^>\s*\^', line)]
                lines = [line for line in lines if line not in anchors]
                # Obsidian 的引用／callout 块 ID 必须独占引用块外的一行。
                rendered = '' if output_format=='chinese' and results[i] else '\n'.join(lines).rstrip('>\n')
                if results[i]:
                    rendered += ('\n>\n' if rendered else '') + results[i]
                if anchors:
                    rendered += '\n\n' + '\n'.join(re.sub(r'^>\s*', '', a) for a in anchors)
                out.append(rendered)
                continue
            if results[i] and re.match(r'^#{1,6}\s+',b):
                out.append(results[i])
                if output_format=='bilingual':
                    out.append(re.sub(r'^#{1,6}\s+','',b))
                continue
            if output_format!='chinese' or not results[i]:out.append(b.strip())
            if results[i]:
                out.append(results[i])
        flush_fm()
        flush_toc()
        if audit is not None:
            audit.clear()
            for i,b in enumerate(blocks):
                if i in book_units:
                    state=('failed' if i in errors else 'pending' if not book_keys[i]<=book_values[i].keys()
                           else 'translated' if book_keys[i] else 'nontranslatable')
                    audit.append({'index':i+1,'pages':sorted(p+1 for p in pages_of[i]) if pages_of and i<len(pages_of) else [],
                                  'status':state,'source':front_source(book_units[i]),
                                  'translation':'\n'.join(book_values[i].values()) or None,
                                  'structure':book_units[i]['kind'],'error':errors.get(i)})
                    continue
                status = ('failed' if i in errors else 'pending' if i in pending_indices and not results[i] and i not in items else 'section_boundary' if b == SECTION_BREAK else 'translated' if results[i] else 'metadata' if i in items else
                          'filtered_metadata' if i in drops else 'reference' if skip[i] else 'nontranslatable')
                audit.append({'index':i+1,'pages':sorted(p+1 for p in pages_of[i]) if pages_of and i<len(pages_of) else [],
                              'status':status,'source':b,'translation':results[i], 'error':errors.get(i)})
        return "\n\n".join(out) + "\n"
    if on_update:
        on_update(render())
    # 注号由程序附回，模型只翻译注释正文，避免生成 Markdown 脚注或改动注号。
    tasks = [(("b", i), b[len(note_indices[i])+3:] if i in note_indices else b) for i, b in todo]
    tasks += [(("f",(i,name)),('front',text,name in ('title','subtitle') or book_units[i].get('role')=='title' or book_units[i]['kind'] in ('toc_heading','front_heading')))
              for i,name,text in book_todo]
    for i, itlist in items.items():
        for role, text in itlist:
            if role not in ("doi", "link") and translatable(text):
                tasks.append((("i", (i, role)), text))
    def perform_task(value):
        if isinstance(value,tuple) and value[0]=='front':
            return translate_field(client,value[1],terms,translator,heading=value[2])
        return translator(client,value,terms)
    for (kind, key), value, error in run_tasks(tasks, perform_task, WORKERS):
            try:
                if error and kind=='i' and key[1] in ('author','source'):
                    report('verify',warning='作者或出版来源保留原文；正文翻译不受影响。')
                    error=None;value=None
                if error:
                    raise error
                if kind == "b":
                    results[key] = f'[{note_indices[key]}] {value}' if key in note_indices else value
                elif kind == 'f':
                    index,name=key;book_values[index][name]=value
                else:
                    item_zh[key] = value
            except Exception as e:
                idx = key if kind == 'b' else key[0]
                pages = sorted(p+1 for p in pages_of[idx]) if pages_of and idx<len(pages_of) else []
                location = f'，PDF 文件页序 {pages}' if pages else ''
                message = f'第 {idx+1} 段{location}：{e}'
                errors[idx] = message
                failures.append(message)
                print(f'    [保留原文，继续] {message}', flush=True)
            if on_update:
                on_update(render())
            done += 1
            report('translate', done=done, total=total, failed=len(failures))
            if done % 10 == 0 or done == total:
                print(f"    段落进度 {done}/{total}", flush=True)
    return render()


def prepare_document(path, client, page_indices=None, chapters=None, ocr_repair=True):
    check()
    cached = cache_path('prepared.json')
    if cached and cached.exists():
        data = json.loads(cached.read_text(encoding='utf-8'))
        report('prepare', reused_preparation=True)
        return data['md'], [set(p) for p in data['mapping']] if data['mapping'] is not None else None, data['engine']
    report('prepare', done=0, total=0)
    if ocr_repair:
        md, mapping, engine = _prepare_document(path, client, page_indices, chapters)
    else:
        md, mapping, engine = _prepare_document(path, client, page_indices, chapters, ocr_repair=False)
    if cached:
        atomic_text(cached, json.dumps(dict(md=md, mapping=[sorted(p) for p in mapping] if mapping is not None else None, engine=engine), ensure_ascii=False))
    return md, mapping, engine


def _prepare_document(path, client, page_indices=None, chapters=None, ocr_repair=True):
    if path.suffix.lower() != '.pdf':
        from document_readers import read_document,read_epub_chapters
        if path.suffix.lower()=='.epub':
            chapters=filter_chapters(chapters if chapters is not None else read_epub_chapters(path))
            md=f"\n\n{SECTION_BREAK}\n\n".join(c.markdown for c in chapters)
            engine='EPUB章节结构'
        else:md, engine = read_document(path)
        md,_,excluded=filter_material(md)
        if not md.strip() and (excluded or path.suffix.lower()=='.epub' and not chapters):
            md='（所选范围仅包含按规则跳过的前置材料或致谢内容。）'
        return md,None,engine+f'+跳过出版与致谢材料（{len(excluded)}段）'
    pages, engine, _, do_fn = extract_pages(path, page_indices)
    md, mapping, pages, structure_engine = prepare_pdf_blocks(path, pages, page_indices, do_fn)
    engine += structure_engine
    if ocr_repair and (repair_indices:=ocr_block_indices(pages,mapping)):
        md = restore_ocr_md(md, client, repair_indices=repair_indices)
        engine += '+AI文本修复'
    return md, mapping, engine


def output_path(path, range_label=''):
    return make_output_path(path, OUT_DIR, range_label)


def output_header(path, metadata, title_zh='', author_zh='', range_description='', date=None,output_format='bilingual'):
    """成稿仅展示标题、作者、来源和翻译任务记录。"""
    title = metadata.get('title') or path.stem
    lines = ['# ' + (title_zh or title)]
    if title_zh and title_zh != title and output_format=='bilingual':
        lines.append('**原标题：**' + title)
    author = metadata.get('author')
    if author:
        value = (author_zh if output_format=='chinese' else f'{author_zh}（{author}）') if author_zh and author_zh != author else author
        label = '编者' if metadata.get('author_role')=='editor' else '作者'
        lines.append(f'**{label}：**' + value)
    source = metadata.get('source') or path.name
    url = metadata.get('url', '')
    if re.match(r'^https?://', url):
        source = f'[{source}](<{url}>)'
    lines.append('**来源：**' + source)
    scope = f' ｜ 范围：{range_description}' if range_description else ''
    stamp = date or datetime.now().strftime('%Y-%m-%d')
    lines.append(f'> 翻译记录：{stamp}')
    from execution_context import service_profile
    from model_settings import active_profile
    model=(service_profile() or active_profile())['model'] if output_format!='original' else '原文提取'
    lines[-1] += f' ｜ {model} ｜ {FINAL_FORMATS[output_format]}{scope}'
    return '\n\n'.join(lines) + '\n\n---\n\n'


def process_document(path, client, terms, page_indices=None, chapters=None, range_label='', range_description='', save_audit=True, target_path=None, ocr_repair=True,output_format='bilingual'):
    output_format=final_format(output_format)
    if ocr_repair:
        md, mapping, engine = prepare_document(path, client, page_indices, chapters)
    else:
        md, mapping, engine = prepare_document(path, client, page_indices, chapters, ocr_repair=False)
    from output_files import document_metadata
    metadata = document_metadata(path)
    if path.suffix.lower() == '.md':
        from document_readers import clean_markdown_frontmatter
        md, _ = clean_markdown_frontmatter(md)
    if not md.strip():
        raise ValueError('未提取到可翻译的文字。')
    audit, failures = [], []
    target = Path(target_path) if target_path is not None else output_path(path, range_label)
    if path.suffix.lower()=='.epub':
        from epub_links import resolve_subset_links
        md=resolve_subset_links(md)
    partial = target.with_name(target.stem + '-未完成.md')
    progress = TranslationProgress(path, [page_indices, range_label, range_description, md,output_format], terms) if output_format!='original' else None
    title_zh = author_zh = ''
    translated = md
    checkpoint_state = {'dirty': 0, 'last_flush': time.monotonic(), 'pending_body': None}

    def checkpoint(body, *, force=False):
        checkpoint_state['pending_body'] = body
        checkpoint_state['dirty'] += 1
        now = time.monotonic()
        if not force and checkpoint_state['dirty'] < 8 and (now - checkpoint_state['last_flush']) < 2.5:
            return
        header = output_header(path, metadata, title_zh, author_zh, range_description, output_format=output_format)
        banner = '> [!warning] 未完成译稿：已完成译文已保存；未译或失败段落保留原文。\n\n'
        atomic_text(partial, banner + header + body, fsync=force)
        checkpoint_state['dirty'] = 0
        checkpoint_state['last_flush'] = now
        checkpoint_state['pending_body'] = None

    def cached_translate(client, text, terms):
        return progress.translate(client, text, terms, translate_block)

    checkpoint(render_prepared(md), force=True)
    finished = False
    try:
        if output_format=='original':
            original_blocks,original_mapping,_=normalize_footnotes(split_blocks(md),mapping)
            translated=render_prepared('\n\n'.join(original_blocks),'original')
            audit.extend({'index':i+1,'pages':sorted(p+1 for p in original_mapping[i]) if original_mapping else [],
                          'source':b,'status':'retained','translation':None} for i,b in enumerate(original_blocks))
        else:translated = translate_md(md, client, terms, mapping, audit=audit,
                                  detect_frontmatter=page_indices is None or 0 in page_indices,
                                  translator=cached_translate, on_update=checkpoint, failures=failures,output_format=output_format)
        title = metadata.get('title') or path.stem
        author = metadata.get('author', '')
        for role, text in [('标题', title), ('作者', author)]:
            if output_format=='original' or not translatable(text):
                continue
            try:
                check()
                value = cached_translate(client, text, terms)
                if role == '标题':
                    title_zh = value
                else:
                    author_zh = value
            except CONTROL_ERRORS:
                raise
            except Exception as e:
                report('verify',warning=f'{role}保留原文；正文完整性单独检查。')
        checkpoint(translated, force=True)
        expected=split_blocks(md,merge_wrapped_headings=mapping is None and output_format!='original')
        if mapping is None and output_format!='original':expected=split_epigraph_blocks(expected)
        expected,_,_=normalize_footnotes(expected,mapping)
        review=completion_check(audit,len(expected),failures)
        review_file=cache_path('completion.json')
        if review_file:atomic_text(review_file,json.dumps(review,ensure_ascii=False,indent=2))
        report('verify',coverage_checked=review['checked_blocks'],coverage_expected=review['expected_blocks'],coverage_complete=review['complete'])
        if not review['complete'] and not failures:failures.extend(review['blocking'])
        finished = True
    except CONTROL_ERRORS:
        raise
    except Exception as e:
        raise RuntimeError(f'处理异常：{e}；当前进度已保留：{partial}') from e
    finally:
        if progress is not None:
            try:
                progress.flush(force=True)
            except OSError:
                pass
        if checkpoint_state['pending_body'] is not None:
            try:
                checkpoint(checkpoint_state['pending_body'], force=True)
            except OSError:
                pass
        if save_audit:
            audit_file = cache_path('audit.json') or RECORD_FILE.parent / 'legacy-cache/audit' / (hashlib.sha256(str(target).encode()).hexdigest()[:20]+'.json')
            atomic_text(audit_file, json.dumps({'source':str(path.resolve()),
                'output':str((target if finished and not failures else partial).resolve()),
                'complete':finished and not failures, 'engine':engine, 'range':range_description,
                'created':datetime.now().isoformat(), 'blocks':audit, 'failures':failures},
                ensure_ascii=False, indent=2))
    print(f'    已复用 {progress.reused if progress else 0} 个已完成翻译片段。', flush=True)
    counts = Counter(b['status'] for b in audit)
    print(f"    分段检查：已译 {counts['translated']}，题录 {counts['metadata']}，"
          f"参考文献保留 {counts['reference']}，无需翻译 {counts['nontranslatable']}，"
          f"失败 {counts['failed']}，待译 {counts['pending']}。", flush=True)
    if failures:
        atomic_text(partial, partial.read_text(encoding='utf-8') +
                    '\n\n## 未完成项目\n\n' + '\n'.join('- '+e.replace('\n', ' ') for e in failures))
        raise PartialTranslationError(partial, len(failures))
    check()
    report('export', reused=progress.reused if progress else 0)
    if target_path is not None:
        from translation_progress import publish_text
        publish_text(target, output_header(path, metadata, title_zh, author_zh, range_description,output_format=output_format) + translated)
    else:
        atomic_text(target, output_header(path, metadata, title_zh, author_zh, range_description,output_format=output_format) + translated)
    partial.unlink(missing_ok=True)
    return target


def ask_next_task(source_name='待译文档'):
    """每轮结束后由用户决定是否重新扫描输入目录。"""
    while True:
        answer = input(f'\n如有新的翻译任务，请放入「{source_name}」，然后按回车重新扫描；输入 q 退出：').strip().lower()
        if not answer:
            return True
        if answer == 'q':
            return False
        print('请直接按回车继续，或输入 q 退出。')


def run_session(task, source_name='待译文档'):
    """两个命令行入口共用的任务循环和顶层错误反馈。"""
    print(f'程序版本：标题层级规则修订版 2026-10-21 ｜ {APP_DIR}', flush=True)
    try:
        while True:
            try:
                if task() is False:
                    break
            except Exception as e:
                label = '部分完成' if isinstance(e, PartialTranslationError) else '失败'
                print(f'\n[{label}] 本轮任务：{type(e).__name__}：{e}')
            if not ask_next_task(source_name):
                break
    except (KeyboardInterrupt, EOFError):
        pass
    print('\n已退出。')


def main():
    SRC_DIR.mkdir(parents=True,exist_ok=True)
    only = {a for a in sys.argv[1:] if not a.startswith('--')}
    files = sorted((p for p in SRC_DIR.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_FORMATS
                    and not p.stem.endswith(('-mono', '-dual'))), key=lambda p:p.name.casefold())
    if only:
        files = [p for p in files if p.name in only]
    if not files:
        print('「待译文档」里没有支持的文档（PDF、MD、TXT、DOC、DOCX、EPUB）。')
        return
    done_set = set(RECORD_FILE.read_text(encoding='utf-8').splitlines()) if RECORD_FILE.exists() else set()
    pending = [p for p in files if p.name not in done_set]
    if not pending:
        print('所有文档均已在翻译记录中登记，无需重复翻译。')
        return
    client, terms = make_client(), load_glossary()
    ok, fail, partial = [], [], []
    print(f'发现 {len(files)} 个文档，已登记 {len(files)-len(pending)} 个，待处理 {len(pending)} 个。')
    for i,path in enumerate(pending, 1):
        print(f'[{i}/{len(pending)}] {path.name}', flush=True)
        t0 = time.time()
        try:
            target = process_document(path, client, terms)
            with RECORD_FILE.open('a', encoding='utf-8') as f:
                f.write(path.name+'\n')
            ok.append(path.name)
            print(f'    [完成] 用时 {(time.time()-t0)/60:.1f} 分钟 -> {target.name}')
        except PartialTranslationError as e:
            partial.append((path.name, str(e)))
            print(f'    [部分完成] {e}')
        except Exception as e:
            fail.append((path.name, str(e)))
            print(f'    [失败] {e}')
    print(f'成功 {len(ok)} 个，部分完成 {len(partial)} 个，失败 {len(fail)} 个；结果保存在：{OUT_DIR}')
    for name, reason in partial + fail:
        print(f'  - {name}：{reason}')


if __name__ == '__main__':
    from task_console import run
    run('batch')
