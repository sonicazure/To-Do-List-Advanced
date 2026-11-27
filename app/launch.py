"""GUI entry used by the small native Windows launcher."""
import sys,os,traceback,json
from product_paths import DATA_ROOT,PRODUCT_ROOT

def main():
    # A diagnostic run validates imports without creating personal state.
    if '--diagnose' in sys.argv:
        from PySide6.QtCore import qVersion
        import openai,pymupdf,onnxruntime,rapidocr_onnxruntime
        from model_settings import catalog
        from pdf_extract import LATIN_MODEL,LATIN_MODEL_SHA256
        import hashlib
        assert hashlib.sha256(LATIN_MODEL.read_bytes()).hexdigest()==LATIN_MODEL_SHA256
        destination=DATA_ROOT/'logs/diagnostics.json';destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_text(json.dumps({'status':'ok','version':'2.0.5','python':sys.version.split()[0],'qt':qVersion(),'providers':len(catalog())},ensure_ascii=False,indent=2),encoding='utf-8')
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
