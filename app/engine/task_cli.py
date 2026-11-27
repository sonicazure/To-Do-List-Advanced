"""Stable JSON interface used by both the desktop panel and command line."""
import argparse
import json
from pathlib import Path
import sys

from app_config import load_glossary
from task_store import Tasks
from task_worker import start_worker, worker_running


def main(argv=None):
    parser = argparse.ArgumentParser(description='文档翻译任务接口')
    parser.add_argument('--runtime')
    sub = parser.add_subparsers(dest='command', required=True)
    add = sub.add_parser('submit')
    add.add_argument('files', nargs='+')
    add.add_argument('--mode', choices=['translate','archive'], default='translate')
    add.add_argument('--final-format',choices=['original','chinese','bilingual'])
    add.add_argument('--selection', default='all')
    add.add_argument('--output-dir')
    add.add_argument('--language', choices=['auto','zh','en','other'], default='auto')
    add.add_argument('--repair', action='store_true')
    add.add_argument('--no-ocr-repair', action='store_true', help='翻译扫描 PDF 时关闭 AI OCR 修复')
    add.add_argument('--force', action='store_true')
    add.add_argument('--keep-task-data',action='store_true',help='成功后仍保留源快照、缓存和日志')
    sub.add_parser('list')
    for name in ('pause','resume','delete'):
        command = sub.add_parser(name)
        command.add_argument('ids', nargs='+')
    inspect = sub.add_parser('inspect')
    inspect.add_argument('file')
    options = parser.parse_args(argv)
    if options.command == 'inspect':
        path = Path(options.file)
        if path.suffix.lower() == '.epub':
            from document_readers import read_epub_chapters
            return {'chapters':[{'number':i+1,'title':c.title,'depth':c.depth} for i,c in enumerate(read_epub_chapters(path))]}
        if path.suffix.lower() == '.pdf':
            import pymupdf
            with pymupdf.open(path) as document:
                if document.needs_pass:
                    raise ValueError('PDF 已加密，请先解密。')
                return {'pages':len(document)}
        return {'whole_only':True}
    tasks = Tasks(options.runtime)
    if options.command == 'submit':
        result = []
        terms = load_glossary()
        for source in options.files:
            try:
                row, added = tasks.submit(source, mode=options.mode, selection=options.selection,
                        output_dir=options.output_dir, language=options.language,
                        repair=options.repair, terms=terms, force=options.force,
                        ocr_repair=not options.no_ocr_repair,cleanup_success=not options.keep_task_data,output_format=options.final_format)
                result.append({'id':row['id'], 'added':added, 'status':row['status'], 'source':row['source']})
            except Exception as error:
                result.append({'source':source, 'error':str(error)})
        if any(row['status'] == 'queued' for row in tasks.list()):
            start_worker(tasks)
        return {'tasks':result}
    if options.command == 'list':
        running = worker_running(tasks)
        if not running:
            tasks.recover()
        return {'tasks':tasks.list(), 'worker_running':running}
    if not worker_running(tasks):
        tasks.recover()
    for task_id in options.ids:
        if options.command == 'pause':
            tasks.pause(task_id)
        elif options.command == 'delete':
            tasks.delete_record(task_id)
        else:
            tasks.resume(task_id)
    if options.command == 'resume':
        start_worker(tasks)
    return {'ok':True}


if __name__ == '__main__':
    from windows_background import install
    install()
    from headless_stdio import restore_streams
    restore_streams()
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        result = main()
    except Exception as error:
        print(json.dumps({'error':str(error)}, ensure_ascii=False))
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False))
