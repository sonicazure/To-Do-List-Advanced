"""Standalone task panel; shares the same backend with the Sticky extension."""
import sys
from PySide6.QtWidgets import QApplication
from desktop_todo.translation_panel import TranslationPanel


if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    panel = TranslationPanel(preset=sys.argv[1] if len(sys.argv)>1 else None)
    panel.show()
    raise SystemExit(app.exec())
