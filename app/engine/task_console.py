"""Compatibility console entry, using the same persistent jobs as the GUI."""
from pathlib import Path
import os

from app_config import SRC_DIR, ADVANCED_DIR, OUT_DIR, SUPPORTED_FORMATS, load_glossary
from document_readers import read_epub_chapters
from task_store import Tasks
from task_worker import start_worker, worker_running
from selection import parse_selection


def display(tasks):
    if not worker_running(tasks):
        tasks.recover()
    rows = tasks.list()
    for i, row in enumerate(rows, 1):
        print(f"{i}. {Path(row['source']).name} | {row['status']} | {row['spec']['description'] or '全文'}")
        print('   '+row['output'])
        if row['error']:
            print('   '+row['error'])
    return rows


def add_tasks(tasks, mode):
    folder = SRC_DIR if mode=='batch' else ADVANCED_DIR
    folder.mkdir(parents=True,exist_ok=True)
    formats = SUPPORTED_FORMATS if mode=='batch' else {'.pdf','.epub'}
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in formats)
    if not files:
        print('请将文档放入：'+str(folder))
        return
    action, language, repair, selection = 'translate','auto',False,'all'
    if mode!='batch':
        for i,path in enumerate(files,1):
            print(f'{i}. {path.name}')
        answer = input('选择文档编号（q 返回）：').strip()
        if answer.lower()=='q':
            return
        files = [files[int(answer)-1]] if answer.isdigit() and 1<=int(answer)<=len(files) else []
        if not files:
            raise ValueError('编号不在列表内。')
        path = files[0]
        if path.suffix.lower()=='.pdf':
            import pymupdf
            with pymupdf.open(path) as document:
                print(f'PDF 共 {len(document)} 页；页码为含封面的文件页序。')
        else:
            for i,chapter in enumerate(read_epub_chapters(path),1):
                print(f'{i}. {"  "*chapter.depth}{chapter.title}')
            print('父项不自动包含子章节。')
        while True:
            selection = input('范围（all 全部；1-3,7；o 打开原文；q 返回）：').strip() or 'all'
            if selection.lower()=='q':
                return
            if selection.lower()=='o':
                from translate_advanced import try_open_document
                try_open_document(path)
            else:
                break
        action = 'archive' if mode=='archive' else ('archive' if input('1 翻译（默认）；2 原文归档：').strip()=='2' else 'translate')
        if action=='archive':
            language = {'1':'auto','2':'zh','3':'en','4':'other'}.get(input('原文语言：1 自动；2 中文；3 英文；4 其他外文：').strip() or '1')
            if language is None:
                raise ValueError('无效语言选项。')
            repair = language in ('en','other') and input('AI 修复需联网及费用；输入 y 开启：').strip().lower()=='y'
    output = OUT_DIR if action=='translate' else OUT_DIR.parent/'original'
    output.mkdir(parents=True,exist_ok=True)
    for path in files:
        try:
            row, added = tasks.submit(path,mode=action,selection=selection,language=language,
                                      repair=repair,terms=load_glossary(),output_dir=output)
            print(('已加入：' if added else '已有任务：')+path.name+' | '+row['status'])
        except Exception as error:
            print(path.name+'：'+str(error))
    start_worker(tasks)


def run(mode='batch'):
    tasks = Tasks()
    print('文档翻译：逐阶段续跑、输出版本保护；退出窗口后后台任务继续。')
    try:
        while True:
            try:
                add_tasks(tasks,mode)
            except Exception as error:
                print(str(error))
            while True:
                rows = display(tasks)
                answer = input('\n回车重新扫描；s 刷新；p 编号 暂停；r 编号 继续；q 退出：').strip().lower()
                if not answer:
                    break
                if answer=='q':
                    return
                if answer=='s':
                    continue
                try:
                    action,number = answer.split()
                    row=rows[int(number)-1]
                    if action=='p':
                        tasks.pause(row['id'])
                    elif action=='r':
                        tasks.resume(row['id'])
                        start_worker(tasks)
                except (ValueError, IndexError):
                    print('请输入有效指令。')
    except (KeyboardInterrupt,EOFError):
        print('已关闭入口；已提交任务继续运行。')
