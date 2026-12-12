"""GUI entry used by the small native Windows launcher."""
import sys, os, traceback, json
from atomic_io import atomic_write_text, sha256_file
from product_paths import DATA_ROOT, PRODUCT_ROOT


def _app_version():
    try:
        data = json.loads((PRODUCT_ROOT / 'product.json').read_text(encoding='utf-8'))
        if isinstance(data, dict) and data.get('version'):
            return str(data['version'])
    except (OSError, ValueError):
        pass
    return '2.3.4'


def main():
    # A diagnostic run validates imports without creating personal state.
    if '--diagnose' in sys.argv:
        from PySide6.QtCore import qVersion
        import openai, pymupdf, onnxruntime, rapidocr_onnxruntime
        from model_settings import catalog
        from pdf_extract import LATIN_MODEL, LATIN_MODEL_SHA256
        if not LATIN_MODEL.is_file() or sha256_file(LATIN_MODEL) != LATIN_MODEL_SHA256:
            raise ValueError(f'拉丁语系 OCR 模型缺失或校验失败：{LATIN_MODEL}')
        destination = DATA_ROOT / 'logs/diagnostics.json'
        payload = {
            'status': 'ok',
            'version': _app_version(),
            'python': sys.version.split()[0],
            'qt': qVersion(),
            'providers': len(catalog()),
            'latin_model_verified': True,
        }
        atomic_write_text(destination, json.dumps(payload, ensure_ascii=False, indent=2), backup=False, fsync=True)
        return 0
    if '--tasks' in sys.argv:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QIcon
        from desktop_todo.translation_panel import TranslationPanel
        from product_paths import RESOURCES
        app=QApplication(sys.argv);app.setStyle('Fusion');app.setWindowIcon(QIcon(str(RESOURCES/'app.ico')))
        preset='batch' if '--batch' in sys.argv else 'custom' if '--custom' in sys.argv else None
        panel=TranslationPanel(preset=preset);panel.show()
        return app.exec()
    from desktop_todo.classic_app import run
    return run()

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception:
        directory=DATA_ROOT/'logs';directory.mkdir(parents=True,exist_ok=True)
        (directory/'startup.log').write_text(traceback.format_exc(),encoding='utf-8')
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,'启动失败。详情见 data/logs/startup.log。','桌面待办与翻译',16)
        raise SystemExit(1)
