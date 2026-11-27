"""Slide two paper snapshots vertically with gentle depth fade and OutQuart easing."""
from PySide6.QtCore import Qt, QVariantAnimation, QEasingCurve, QSignalBlocker, QRectF, QPoint
from PySide6.QtGui import QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QWidget
from .classic_widgets import rgba


class WorkspaceMotion(QWidget):
    def __init__(self, host):
        super().__init__(host.body)
        self.host = host
        self.enabled = not host.testing
        self.frames = None
        self.progress = float(host.active_workspace == 'translator')
        self._direction = 1
        self.animation = QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.animation.valueChanged.connect(self.set_progress)
        self.animation.finished.connect(self.finish)
        self.setCursor(Qt.ArrowCursor)
        self.hide()

    @property
    def running(self):
        return self.frames is not None

    def capture(self):
        frames = []
        dpr = self.host.devicePixelRatioF()
        for panel, board in ((self.host.picture_board, self.host.picture_board.canvas),
                             (self.host.translation_panel, self.host.translation_panel.board)):
            panel.ensurePolished()
            if panel.layout():
                panel.layout().activate()
            pixmap = QPixmap(round(panel.width() * dpr), round(panel.height() * dpr))
            pixmap.setDevicePixelRatio(dpr)
            for _ in range(2):
                pixmap.fill(Qt.transparent)
                painter = QPainter(pixmap)
                painter.fillRect(panel.rect(), rgba(self.host.theme['bg'], max(1 / 255, self.host.opacity / 100)))
                panel.render(painter, QPoint(), QRegion(), QWidget.DrawChildren)
                painter.end()
                if not board.restore_pending_positions():
                    break
            frames.append(pixmap)
        return frames

    def start(self, name):
        if not self.enabled:
            return False
        if not self.running:
            self.progress = float(self.host.active_workspace == 'translator')
            self.frames = self.capture()
            if any(frame.isNull() for frame in self.frames):
                self.frames = None
                return False
        self.animation.stop()
        target = float(name == 'translator')
        self._direction = 1 if target > self.progress else -1
        with QSignalBlocker(self.animation):
            self.animation.setDuration(max(80, round(260 * abs(target - self.progress))))
            self.animation.setEasingCurve(QEasingCurve.Type.OutQuart)
            self.animation.setStartValue(self.progress)
            self.animation.setEndValue(target)
            self.animation.setCurrentTime(0)
        self.animation.start()
        return True

    def set_progress(self, value):
        self.progress = float(value)
        self.update()
        self.host.update(self.geometry().translated(self.host.body.pos()))

    def finish(self, notify=True):
        self.animation.stop()
        self.progress = float(self.host.active_workspace == 'translator')
        self.frames = None
        self.hide()
        if notify and getattr(self.host, '_ready', False):
            self.host.position_widgets()

    def paintEvent(self, event):
        if not self.frames:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        split = self.height() * (1.0 - self.progress)
        # Outgoing panel softens gently (1.0 -> 0.84); incoming rises (0.86 -> 1.0).
        p = self.progress
        if self._direction > 0:
            opacities = (1.0 - 0.16 * p, 0.86 + 0.14 * p)
        else:
            opacities = (0.86 + 0.14 * (1.0 - p), 1.0 - 0.16 * (1.0 - p))
        clips = (
            QRectF(0.0, 0.0, float(self.width()), max(0.0, split)),
            QRectF(0.0, max(0.0, split), float(self.width()), max(0.0, self.height() - split)),
        )
        tops = (split - self.height(), split)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        for pixmap, top, clip, opacity in zip(self.frames, tops, clips, opacities):
            if clip.height() <= 0.0:
                continue
            painter.save()
            painter.setClipRect(clip)
            painter.setOpacity(opacity)
            painter.drawPixmap(QRectF(0.0, top, float(self.width()), float(self.height())),
                               pixmap, QRectF(pixmap.rect()))
            painter.restore()

    def mousePressEvent(self, event): event.accept()
    def mouseMoveEvent(self, event): event.accept()
    def mouseReleaseEvent(self, event): event.accept()
    def wheelEvent(self, event): event.accept()
    def contextMenuEvent(self, event): event.accept()
