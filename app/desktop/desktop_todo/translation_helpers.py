"""Shared helpers for translation subprocess dispatch, progress formatting, and glossary access."""
import json
import os
from pathlib import Path
from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices
from shiboken6 import isValid


def resolve_translation_interpreter(product_root, config_root):
    paths = json.loads((config_root / 'runtime.json').read_text(encoding='utf-8'))
    interpreter = str((product_root / paths['translation_python']).resolve())
    if not Path(interpreter).is_file():
        raise ValueError('翻译运行环境不存在，请检查 config/runtime.json。')
    if os.name == 'nt':
        interpreter = str(Path(interpreter).with_name('pythonw.exe'))
        if not Path(interpreter).is_file():
            raise ValueError('翻译环境缺少后台启动程序 pythonw.exe。')
    return interpreter


def run_task_cli(owner, engine_root, state_dir, product_root, config_root, arguments, callback):
    if owner._shutting_down:
        return None
    try:
        interpreter = resolve_translation_interpreter(product_root, config_root)
    except (OSError, ValueError, KeyError) as error:
        owner.message.setText(str(error))
        return None
    process = QProcess(owner)
    owner.processes.add(process)
    environment = QProcessEnvironment.systemEnvironment()
    environment.insert('PYTHONUTF8', '1')
    environment.insert('PYTHONDONTWRITEBYTECODE', '1')
    process.setProcessEnvironment(environment)
    process.setWorkingDirectory(str(engine_root))
    completed = False

    def finish(*_):
        nonlocal completed
        if completed:
            return
        completed = True
        owner.processes.discard(process)
        if not isValid(owner) or not isValid(process):
            return
        if owner._shutting_down:
            process.deleteLater()
            return
        output = bytes(process.readAllStandardOutput()).decode('utf-8', 'replace')
        try:
            response = json.loads(output)
        except ValueError:
            stderr = bytes(process.readAllStandardError()).decode('utf-8', 'replace')[-400:]
            response = {'error': '任务接口未正常返回：' + (stderr or process.errorString())}
        process.deleteLater()
        callback(response)

    process.finished.connect(finish)
    process.errorOccurred.connect(lambda error: finish() if error == QProcess.FailedToStart else None)
    process.start(interpreter, ['-B', '-X', 'utf8', str(engine_root / 'task_cli.py'), '--runtime', str(state_dir), *arguments])
    return process


def compute_task_progress(row, status_map, stage_map):
    details = row.get('details') or {}
    done = int(details.get('done') or 0)
    total = int(details.get('total') or 0)
    ratio = max(0.0, min(1.0, done / total)) if total > 0 else None
    status_label = '正在保存并暂停' if row['status'] == 'running' and row.get('pause') else status_map.get(row['status'], row['status'])
    stage_label = stage_map.get(row.get('stage', ''), row.get('stage', ''))
    if ratio is not None:
        pct = round(ratio * 100)
        summary = f'{status_label} · {stage_label} {done}/{total} ({pct}%)'
    elif stage_label and row['status'] in ('queued', 'running', 'paused'):
        summary = f'{status_label} · {stage_label}'
    else:
        summary = status_label
    return ratio, summary


def open_glossary_file(config_root):
    path = Path(config_root) / 'glossary.tsv'
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# 原文\t译文\n', encoding='utf-8')
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def open_translation_output(row):
    target = Path(row['output'])
    partial = target.with_name(target.stem + '-未完成.md')
    path = target if target.is_file() else partial if partial.is_file() else target.parent
    if path.exists():
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    return False
