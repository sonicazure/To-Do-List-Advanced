# -*- coding: utf-8 -*-
"""交互式单文档指定范围翻译，与普通入口共用提取、脚注和翻译流程。"""
import os
import sys
import subprocess
from app_config import ADVANCED_DIR, load_glossary
from translation_service import make_client
from translate import process_document, output_path, run_session
from translation_progress import PartialTranslationError
from document_readers import read_epub_chapters
from selection import parse_selection, compact_selection


def open_document(path):
    """交给系统默认阅读器，文件名作为路径传递，不拼接 shell 命令。"""
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError('书目文件不存在。')
    if sys.platform == 'win32':
        os.startfile(str(path))
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])


def try_open_document(path):
    try:
        open_document(path)
        print('已请求系统默认程序打开书目；查看后回到此窗口选择范围。')
    except Exception as e:
        print(f'无法打开书目：{e}。请检查默认阅读器设置，仍可继续选择范围。')


def main(default_action=None):
    ADVANCED_DIR.mkdir(parents=True,exist_ok=True)
    files = sorted((p for p in ADVANCED_DIR.iterdir() if p.is_file() and p.suffix.lower() in ('.pdf', '.epub')),
                   key=lambda p: p.name.casefold())
    if not files:
        print('「待译自定义文档」里没有 PDF 或 EPUB 文档。')
        return
    print('可选文档：')
    for i, path in enumerate(files, 1):
        print(f'  {i}. {path.name}')
    while True:
        answer = input('\n选择文档编号：').strip()
        if answer.lower() == 'q':
            return False
        if answer.isdigit() and 1 <= int(answer) <= len(files):
            path = files[int(answer)-1]
            break
        print('请输入列表内的一个文档编号。')
    print(f'\n已选择：{path.name}')
    while True:
        answer = input('输入 o 用默认程序打开书目；回车选择范围；q 退出：').strip().lower()
        if answer == 'q':
            return False
        if answer == 'o':
            try_open_document(path)
        elif not answer:
            break
        else:
            print('请输入 o、q 或直接回车。')
    chapters = None
    if path.suffix.lower() == '.pdf':
        import pymupdf
        with pymupdf.open(str(path)) as doc:
            total = len(doc)
            if doc.needs_pass:
                raise ValueError('PDF 已加密，请先解密。')
        print(f'\nPDF 共 {total} 页。使用文件页序：第 1 页就是 PDF 的第一张页面，含封面。')
        print('请勿使用正文印刷页码／罗马数字页码。例：1-3,7,10-12。')
        unit = 'pages'
    else:
        chapters = read_epub_chapters(path)
        total = len(chapters)
        print('\nEPUB 章节（按原书阅读顺序；同一文件内的目录锚点也单独列出）：')
        for i, chapter in enumerate(chapters, 1):
            print(f'  {i}. {"  "*chapter.depth}{chapter.title}')
        print('父目录只包含到下一个目录项前的文字；需要子章节请一并选中。')
        unit = 'chapters'
    while True:
        answer = input('\n选择范围（如 1,3-5；all 全部；o 打开书目；q 退出）：').strip()
        if answer.lower() == 'q':
            return False
        if answer.lower() == 'o':
            try_open_document(path)
            continue
        try:
            selected = parse_selection(answer, total)
            break
        except ValueError as e:
            print(e)
    scope = compact_selection(selected)
    label = unit+'-'+scope.replace(',', '_')
    description = ('PDF 文件页序 ' if chapters is None else 'EPUB 章节编号 ')+scope
    if chapters is not None:
        description += '（'+'；'.join(chapters[i].title for i in selected)+'）'
    action = default_action
    while action not in ('1', '2'):
        action = input('\n执行选项：1 自定义翻译（默认）；2 OCR 归档原文为 MD；q 退出：').strip() or '1'
        if action.lower() == 'q':
            return False
    if action == '2':
        if chapters is not None:
            print('OCR 原文归档仅支持 PDF，请重新选择 PDF。')
            return
        from ocr_archive import archive_pdf
        while True:
            language = input('原文语言：1 自动识别（默认）；2 中文／中英混排；3 英文；q 退出：').strip() or '1'
            if language.lower() == 'q':
                return False
            if language in ('1', '2', '3'):
                break
        repair = False
        if language == '3':
            while True:
                answer = input('英文扫描件使用原有 AI 文本修复？需密钥及联网，y 开启，回车本地处理，q 退出：').strip().lower()
                if answer == 'q':
                    return False
                if answer in ('', 'y', 'n'):
                    repair = answer == 'y'
                    break
        print(f'\n将归档原文：{description}')
        target = archive_pdf(path, selected, language={'1':'auto', '2':'zh', '3':'en'}[language],
                             repair_english=repair)
        print(f'\n[完成] {target}\n原文归档不执行翻译，不登记为整本文档已翻译。')
        return
    print(f'\n将按原文顺序合并翻译：{description}')
    print(f'输出：{output_path(path, label).name}')
    try:
        target = process_document(path, make_client(), load_glossary(),
                                  page_indices=selected if chapters is None else None,
                                  chapters=[chapters[i] for i in selected] if chapters is not None else None,
                                  range_label=label, range_description=description)
    except PartialTranslationError:
        raise
    except Exception as e:
        raise RuntimeError(f'{path.name}（{description}）：{e}') from e
    print(f'\n[完成] {target}\n自定义翻译不登记为整本文档已完成，可随时选择其他范围。')


if __name__ == '__main__':
    from task_console import run
    run('custom')
