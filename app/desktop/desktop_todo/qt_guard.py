"""Qt event-loop adapter for the existing, tested Windows desktop policy.

优化：使用单一复用的 QTimer 驱动轮询，彻底消除每秒新建/销毁 50 个临时 QTimer 对象，
同时 100% 保留原版桌面附着、遮挡检测、Popup 与模态弹窗层级保护策略。
"""
import os
from types import SimpleNamespace

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication

from .dockguard import DesktopGuard, IS_WIN
from . import dockguard as native
from .motion_engine import is_any_animation_running


class TimerHost:
    """用单一复用单次 QTimer 实现 after/after_cancel，零高频对象分配。"""

    def __init__(self, window):
        self.window = window
        self._timer = QTimer(window)
        self._timer.setSingleShot(True)
        self._callback = None
        self._token = 0
        self._timer.timeout.connect(self._fire)

    def _fire(self):
        callback = self._callback
        self._callback = None
        if callback is not None:
            callback()

    def update_idletasks(self):
        pass

    def after(self, milliseconds, callback):
        self._token += 1
        self._callback = callback
        self._timer.start(max(0, int(milliseconds)))
        return self._token

    def after_cancel(self, token):
        if token == self._token:
            self._timer.stop()
            self._callback = None


class QtDesktopGuard(DesktopGuard):
    def __init__(self, window):
        self.window = window
        # Native Qt controls can activate and act on the same click.
        self.consume_activation_click = False
        super().__init__(SimpleNamespace(root=TimerHost(window), topmost=window.topmost), interval=30)

    def _is_animating(self):
        return (
            is_any_animation_running()
            or getattr(self.window, '_resize_origin', None) is not None
            or getattr(self.window, '_drag_origin', None) is not None
            or getattr(self.window, 'dragging_task', False)
        )

    def start(self):
        if os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
            return
        super().start()

    def _handles(self):
        # Main HWND stays included when Show Desktop temporarily hides it.
        handles = [int(self.window.winId())]
        for widget in QApplication.topLevelWidgets():
            if widget is self.window or not widget.isVisible():
                continue
            if widget.property('animationGhost'):
                continue
            if widget.property('settingsPopup'):
                continue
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
        if getattr(self.window, '_closing', False):
            return
        # Qt owns a combo popup's focus and stacking. Repositioning its owner
        # every native polling tick can hide/repaint the list repeatedly.
        if QApplication.activePopupWidget() is not None or any(
            w.isVisible() and w.property('settingsPopup') for w in QApplication.topLevelWidgets()
        ):
            return
        modal = QApplication.activeModalWidget()
        owned_dialog_open = any(
            d is not None and d.isVisible()
            for d in (
                getattr(self.window, 'settings', None),
                getattr(self.window, 'add_dialog', None),
                getattr(self.window, 'translation_settings', None),
            )
        )
        if owned_dialog_open or (modal is not None and modal.parentWidget() is self.window):
            # Desktop pinning belongs to the main window, not the active editor.
            dialog_handles = [h for h in handles if h != int(self.window.winId())]
            super()._apply(handles[:1])
            for hwnd in dialog_handles:
                if not native._get_long(hwnd, native.EXSTYLE) & 8:
                    native._position(hwnd, native.TOPMOST)
            return
        super()._apply(handles)

    def set_always_on_top(self, enabled):
        if IS_WIN and os.environ.get('QT_QPA_PLATFORM') != 'offscreen':
            super().set_always_on_top(enabled)
