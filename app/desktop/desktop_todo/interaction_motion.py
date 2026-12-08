"""Short native fades; closing snapshots never keep interactive windows alive.

已接入高刷帧同步引擎 SmoothAnimation，并过滤冗余整数位移与量化透明度系统调用。
"""
from PySide6.QtCore import Qt, QEasingCurve, QEvent, QObject, QSignalBlocker, QPoint, QRect
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QWidget, QComboBox, QLineEdit, QPushButton, QPlainTextEdit, QAbstractItemView
from .classic_widgets import native_font
from .motion_engine import SmoothAnimation


def spaced(value):
    import math
    return math.ceil(value * 1.25)


def field_font(host):
    return native_font(host.font_family, max(1, host.font_size - 1))


def field_height(host):
    from PySide6.QtGui import QFontMetrics
    return max(22, QFontMetrics(field_font(host)).height() + 8)


def compact_fields(body, host):
    font = field_font(host)
    for control in body.findChildren(QWidget):
        if isinstance(control, (QLineEdit, QComboBox, QPlainTextEdit, QAbstractItemView)) or (isinstance(control, QPushButton) and control.isCheckable()):
            control.setFont(font)
        if isinstance(control, (QLineEdit, QComboBox)) or (isinstance(control, QPushButton) and control.isCheckable()):
            control.setFixedHeight(field_height(host))


def native_fades():
    return QApplication.platformName() not in ('offscreen', 'minimal')


class MainWindowMotion(QObject):
    """Move a few pixels at native size; persist the resting position only."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.enabled = native_fades() and not window.testing
        self.phase = None
        self.anchor = None
        self._on_closed = None
        self._last_pos = None
        self._last_alpha_q = -1
        self.animation = SmoothAnimation(self)
        self.animation.valueChanged.connect(self.frame)
        self.animation.finished.connect(self.finished)

    def saved_geometry(self):
        position = self.anchor if self.phase and self.anchor is not None else self.window.pos()
        return QRect(position, self.window.size())

    def offset(self, pixels):
        area = self.window.screen().availableGeometry()
        rect = self.saved_geometry()
        if rect.bottom() + pixels <= area.bottom():
            return QPoint(0, pixels)
        if rect.top() - pixels >= area.top():
            return QPoint(0, -pixels)
        return QPoint()

    def prepare_open(self):
        if not self.enabled:
            return
        self.window.save_timer.stop()
        self.phase = 'preparing'
        self.anchor = QPoint(self.window.pos())
        # Set alpha before the first native show/desktop attachment.
        self.window.setWindowOpacity(0.)

    def open(self):
        if not self.enabled:
            return
        self.anchor = QPoint(self.window.pos())
        self.phase = 'opening'
        self._start_pos = self.anchor + self.offset(10)
        self._end_pos = QPoint(self.anchor)
        self._start_alpha = 0.
        self._end_alpha = 1.
        self.play(200, QEasingCurve.Type.OutQuart)

    def close(self, finished):
        if not self.enabled or not self.window.isVisible():
            return False
        self.anchor = QPoint(self.saved_geometry().topLeft())
        self.animation.stop()
        self.phase = 'closing'
        self._on_closed = finished
        self._start_pos = QPoint(self.window.pos())
        self._end_pos = self.anchor + self.offset(6)
        self._start_alpha = self.window.windowOpacity()
        self._end_alpha = 0.
        self.play(max(60, round(140 * self._start_alpha)), QEasingCurve.Type.InCubic)
        return True

    def play(self, duration, easing):
        self.animation.stop()
        self._last_pos = None
        self._last_alpha_q = -1
        with QSignalBlocker(self.animation):
            self.animation.setDuration(duration)
            self.animation.setEasingCurve(easing)
            self.animation.setStartValue(0.)
            self.animation.setEndValue(1.)
            self.animation.setCurrentTime(0)
        self.frame(0.)
        self.animation.start()

    def frame(self, value):
        if self.phase not in ('opening', 'closing'):
            return
        progress = float(value)
        delta = self._end_pos - self._start_pos
        new_pos = self._start_pos + QPoint(round(delta.x() * progress), round(delta.y() * progress))
        if new_pos != self._last_pos:
            self._last_pos = new_pos
            self.window.move(new_pos)
        alpha = max(0.0, min(1.0, self._start_alpha + (self._end_alpha - self._start_alpha) * progress))
        alpha_q = round(alpha * 255)
        if alpha_q != self._last_alpha_q:
            self._last_alpha_q = alpha_q
            self.window.setWindowOpacity(alpha)

    def finish_open(self):
        if self.phase not in ('preparing', 'opening'):
            return
        self.animation.stop()
        if self.anchor is not None:
            self.window.move(self.anchor)
        self.window.setWindowOpacity(1.)
        self.phase = None
        self.anchor = None

    def finished(self):
        if self.phase == 'opening':
            self.finish_open()
        elif self.phase == 'closing' and self._on_closed is not None:
            callback = self._on_closed
            self._on_closed = None
            callback()

    def reset_hidden(self):
        # Called from hideEvent, after the HWND is actually hidden. Restoring
        # alpha in closeEvent would expose one full-opacity frame at the end.
        self.animation.stop()
        self.window.setWindowOpacity(1.)
        self.phase = None
        self.anchor = None
        self._on_closed = None


class SnapshotFade(QWidget):
    def __init__(self, source, owner, duration=100):
        super().__init__(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setProperty('animationGhost', True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.snapshot = source.grab()
        self.setGeometry(source.geometry())
        start_alpha = max(.01, source.windowOpacity())
        self.setWindowOpacity(start_alpha)
        self.fade = SmoothAnimation(self, target=self, prop=b'windowOpacity')
        self.fade.setDuration(duration)
        self.fade.setStartValue(start_alpha)
        self.fade.setEndValue(0.)
        self.fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self.fade.finished.connect(self.close)
        self.show()
        self.fade.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.snapshot)


def closing_snapshot(source, owner, duration=100):
    host = getattr(owner, 'host', owner)
    if not native_fades() or getattr(host, '_closing', False) or not owner.isVisible():
        return None
    return SnapshotFade(source, owner, duration)


def clear_snapshots(owner):
    for widget in owner.findChildren(QWidget):
        if widget.property('animationGhost'):
            widget.fade.stop()
            widget.close()


class NoHelpTips(QObject):
    def eventFilter(self, watched, event):
        return event.type() == QEvent.ToolTip


def remove_help_tips(body, except_widget=None):
    guard = getattr(body, '_no_help_tips', None)
    if guard is None:
        guard = NoHelpTips(body)
        body._no_help_tips = guard
    for widget in [body, *body.findChildren(QWidget)]:
        if except_widget is not None and (widget is except_widget or except_widget.isAncestorOf(widget)):
            continue
        widget.setToolTip('')
        widget.installEventFilter(guard)
