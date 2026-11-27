"""Qt event-loop adapter for the existing, tested Windows desktop policy."""
from types import SimpleNamespace

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication

from .dockguard import DesktopGuard, IS_WIN
from . import dockguard as native


class TimerHost:
    def __init__(self, window):
        self.window = window
        self.timers = set()

    def update_idletasks(self):
        pass

    def after(self, milliseconds, callback):
        timer = QTimer(self.window)
        timer.setSingleShot(True)

        def run():
            self.timers.discard(timer)
            timer.deleteLater()
            callback()
        timer.timeout.connect(run)
        self.timers.add(timer)
        timer.start(milliseconds)
        return timer

    def after_cancel(self, timer):
        timer.stop()
        self.timers.discard(timer)
        timer.deleteLater()


class QtDesktopGuard(DesktopGuard):
    def __init__(self, window):
        self.window = window
        # Native Qt controls can activate and act on the same click.
        self.consume_activation_click = False
        super().__init__(SimpleNamespace(root=TimerHost(window), topmost=window.topmost))

    def _handles(self):
        # Main HWND stays included when Show Desktop temporarily hides it.
        handles = [int(self.window.winId())]
        for widget in QApplication.topLevelWidgets():
            if widget is self.window or not widget.isVisible():
                continue
            if widget.property('animationGhost'):continue
            if widget.property('settingsPopup'):continue
            if widget.windowType() == Qt.Popup:
                continue
            parent = widget.parentWidget()
            while parent is not None and parent is not self.window:
                parent = parent.parentWidget()
            if parent is self.window:
                hwnd = int(widget.winId())
                if hwnd not in handles:
                    handles.append(hwnd)
        return handles

    def _apply(self, handles):
        if getattr(self.window,'_closing',False):return
        # Qt owns a combo popup's focus and stacking. Repositioning its owner
        # every native polling tick can hide/repaint the list repeatedly.
        if QApplication.activePopupWidget() is not None or any(w.isVisible() and w.property('settingsPopup') for w in QApplication.topLevelWidgets()):
            return
        modal = QApplication.activeModalWidget()
        owned_dialog_open = any(d is not None and d.isVisible() for d in
                                (getattr(self.window, 'settings', None), getattr(self.window, 'add_dialog', None),
                                 getattr(self.window,'translation_settings',None)))
        if owned_dialog_open or (modal is not None and modal.parentWidget() is self.window):
            # Desktop pinning belongs to the main window, not the active editor.
            dialog_handles = [h for h in handles if h != int(self.window.winId())]
            super()._apply(handles[:1])
            for hwnd in dialog_handles:
                if not native._get_long(hwnd,native.EXSTYLE) & 8:
                    native._position(hwnd, native.TOPMOST)
            return
        super()._apply(handles)

    def set_always_on_top(self, enabled):
        if IS_WIN:
            super().set_always_on_top(enabled)
