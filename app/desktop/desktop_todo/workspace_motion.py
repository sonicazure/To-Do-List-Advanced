"""Slide two paper snapshots vertically with zero alpha-shift and pixel-aligned blits.

核心优化：
- Porter-Duff CompositionMode_Source 一致性合成：
  快照预烘焙唯一一层主窗底色 rgba(bg, opacity)，子控件内部的 CompositionMode_Source 精确覆写各自区域，
  绘制层同样以 CompositionMode_Source 整块覆写，彻底根治半透明模式下展开/收起或切换工作区时
  “整个界面颜色变深一下再弹回”的光学双层叠底失真（ΔRGBA = 0）；
- 整数物理像素对齐单次 drawPixmap（消除浮点重采样与 setOpacity 乘法混合），每帧纯 SIMD memcpy 级拷贝；
- RevealSurface 支持双层零重影合成（静态待办快照 + 滑移工作区快照），仅标脏移动窄带。
"""
from PySide6.QtCore import Qt, QEasingCurve, QSignalBlocker, QRect, QPoint
from PySide6.QtGui import QPainter, QPixmap, QRegion, QPen
from PySide6.QtWidgets import QWidget
from .classic_widgets import rgba
from .motion_engine import SmoothAnimation


def capture_composited_snapshot(host, widget):
    """单次高 DPI 离屏渲染子控件为含唯一底色的精确合成 QPixmap（与主窗静态绘制 100% 同色同透明度）。"""
    w, h = widget.width(), widget.height()
    if w <= 0 or h <= 0:
        return QPixmap()
    dpr = max(1.0, host.devicePixelRatioF())
    pixmap = QPixmap(round(w * dpr), round(h * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(QRect(0, 0, w, h), rgba(host.theme['bg'], max(1 / 255, host.opacity / 100)))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    widget.render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    painter.end()
    return pixmap


def capture_panel_snapshot(host, panel, board):
    """单次高 DPI 离屏渲染工作区面板为精确合成 QPixmap（零双层叠底、零多余循环）。"""
    w, h = panel.width(), panel.height()
    if w <= 0 or h <= 0:
        return QPixmap()
    panel.ensurePolished()
    if panel.layout():
        panel.layout().activate()
    board.restore_pending_positions()
    pixmap = capture_composited_snapshot(host, panel)
    if board.restore_pending_positions():
        pixmap = capture_composited_snapshot(host, panel)
    return pixmap


class RevealSurface(QWidget):
    """眼睛按钮展开/收起工作区期间的双层零误差高速合成层（CompositionMode_Source 零闪深）。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.todo_pixmap = None
        self.panel_pixmap = None
        self.split_y = 0
        self.panel_visible_h = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAutoFillBackground(False)
        self.hide()

    @property
    def has_panel(self):
        return self.panel_pixmap is not None and not self.panel_pixmap.isNull()

    @property
    def has_todo(self):
        return self.todo_pixmap is not None and not self.todo_pixmap.isNull()

    def set_snapshots(self, panel_pixmap, todo_pixmap=None):
        self.panel_pixmap = panel_pixmap if (panel_pixmap is not None and not panel_pixmap.isNull()) else None
        self.todo_pixmap = todo_pixmap if (todo_pixmap is not None and not todo_pixmap.isNull()) else None
        self.split_y = 0
        self.panel_visible_h = 0
        if self.has_panel:
            self.update()

    def set_split(self, split_y, panel_visible_h):
        prev_split = self.split_y
        prev_end = self.split_y + self.panel_visible_h
        new_split = max(0, int(split_y))
        new_vis = max(0, int(panel_visible_h))
        if new_split == prev_split and new_vis == self.panel_visible_h:
            return
        self.split_y = new_split
        self.panel_visible_h = new_vis
        # 只标脏实际发生像素变更的垂直条带（上方未动待办区 0 像素重绘）
        if self.has_todo:
            dirty_top = max(0, min(prev_split, new_split) - 2)
            dirty_bot = min(self.height(), max(prev_end, new_split + new_vis) + 2)
            if dirty_bot > dirty_top:
                self.update(QRect(0, dirty_top, self.width(), dirty_bot - dirty_top))
        else:
            self.update()

    def clear_snapshot(self):
        self.panel_pixmap = None
        self.todo_pixmap = None
        self.split_y = 0
        self.panel_visible_h = 0
        self.hide()

    def paintEvent(self, event):
        if not self.has_panel:
            return
        clip = event.rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.setClipRect(clip)
        # 关键：使用 CompositionMode_Source 覆写底层主窗底色，彻底杜绝半透明双层叠加变深！
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if self.has_todo:
            if self.split_y > 0 and clip.top() < self.split_y:
                todo_h = min(self.split_y, self.height())
                if todo_h > 0:
                    todo_rect = QRect(0, 0, self.width(), todo_h).intersected(clip)
                    if not todo_rect.isEmpty():
                        painter.save()
                        painter.setClipRect(todo_rect)
                        painter.drawPixmap(0, 0, self.todo_pixmap)
                        painter.restore()
            if self.panel_visible_h > 0 and clip.bottom() >= self.split_y:
                panel_rect = QRect(0, self.split_y, self.width(), self.panel_visible_h).intersected(clip)
                if not panel_rect.isEmpty():
                    painter.save()
                    painter.setClipRect(panel_rect)
                    painter.drawPixmap(0, self.split_y, self.panel_pixmap)
                    painter.restore()
        else:
            painter.drawPixmap(0, 0, self.panel_pixmap)


class WorkspaceMotion(QWidget):
    def __init__(self, host):
        super().__init__(host.body)
        self.host = host
        self.enabled = not host.testing
        self.frames = None
        self.progress = float(host.active_workspace == 'translator')
        self._direction = 1
        self._last_split_px = -1
        self._snapshot_cache = {}
        self.animation = SmoothAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.animation.valueChanged.connect(self.set_progress)
        self.animation.finished.connect(self.finish)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hide()

    @property
    def running(self):
        return self.frames is not None

    def invalidate_cache(self):
        self._snapshot_cache.clear()

    def _panel_cache_key(self, name, panel, board):
        dpr = round(max(1.0, self.host.devicePixelRatioF()), 3)
        entry_count = len(getattr(board, 'entries', ()))
        extra = getattr(self.host.picture_board, '_progress_text', '') if name == 'images' else ''
        return (name, panel.width(), panel.height(), dpr, self.host.theme_name,
                self.host.opacity, self.host.font_family, self.host.font_size, entry_count, extra)

    def warm_cache(self):
        """在应用启动空闲预热阶段同时预热双工作区离屏快照缓存。"""
        panels = [('images', self.host.picture_board, self.host.picture_board.canvas)]
        if self.host.translation_panel is not None:
            panels.append(('translator', self.host.translation_panel, self.host.translation_panel.board))
        for name, panel, board in panels:
            if panel.width() <= 0 or panel.height() <= 0:
                continue
            pixmap = capture_panel_snapshot(self.host, panel, board)
            if not pixmap.isNull():
                self._snapshot_cache[name] = (self._panel_cache_key(name, panel, board), pixmap)

    def capture(self):
        frames = []
        active = self.host.active_workspace
        for name, panel, board in (
            ('images', self.host.picture_board, self.host.picture_board.canvas),
            ('translator', self.host.translation_panel, self.host.translation_panel.board),
        ):
            key = self._panel_cache_key(name, panel, board)
            cached = self._snapshot_cache.get(name)
            # 隐藏侧未变动直接复用缓存；当前可见侧或脏缓存即时抓拍保证零陈旧
            if name != active and cached is not None and cached[0] == key and not cached[1].isNull():
                pixmap = cached[1]
            else:
                pixmap = capture_panel_snapshot(self.host, panel, board)
                if not pixmap.isNull():
                    self._snapshot_cache[name] = (key, pixmap)
            frames.append(pixmap)
        return frames

    def capture_active(self, *, allow_cache=False):
        """供眼睛按钮展开/收起动画抓取当前活动工作区单张快照；面板隐藏且缓存未脏时可直接零耗时复用。"""
        if self.host.active_workspace == 'translator' and self.host.translation_panel is not None:
            panel, board = self.host.translation_panel, self.host.translation_panel.board
            name = 'translator'
        else:
            panel, board = self.host.picture_board, self.host.picture_board.canvas
            name = 'images'
        key = self._panel_cache_key(name, panel, board)
        if allow_cache:
            cached = self._snapshot_cache.get(name)
            if cached is not None and cached[0] == key and not cached[1].isNull():
                return cached[1]
        pixmap = capture_panel_snapshot(self.host, panel, board)
        if not pixmap.isNull():
            self._snapshot_cache[name] = (key, pixmap)
        return pixmap

    def prepare(self, name):
        if not self.enabled:
            return False
        if not self.running:
            self.progress = float(self.host.active_workspace == 'translator')
            self.frames = self.capture()
            if any(frame.isNull() for frame in self.frames):
                self.frames = None
                return False
        self.animation.stop()
        self._last_split_px = -1
        target = float(name == 'translator')
        self._direction = 1 if target > self.progress else -1
        with QSignalBlocker(self.animation):
            self.animation.setDuration(max(80, round(210 * abs(target - self.progress))))
            self.animation.setEasingCurve(QEasingCurve.Type.OutQuart)
            self.animation.setStartValue(self.progress)
            self.animation.setEndValue(target)
            self.animation.setCurrentTime(0)
        return True

    def play(self):
        if self.running:
            self.animation.start()

    def start(self, name):
        if not self.prepare(name):
            return False
        self.play()
        return True

    def set_progress(self, value):
        self.progress = float(value)
        h = self.height()
        split_px = round(h * (1.0 - self.progress))
        if split_px != self._last_split_px:
            self._last_split_px = split_px
            self.update()

    def finish(self, notify=True):
        self.animation.stop()
        self.progress = float(self.host.active_workspace == 'translator')
        self.frames = None
        self._last_split_px = -1
        self.hide()
        if notify and getattr(self.host, '_ready', False):
            self.host.position_widgets()

    def paintEvent(self, event):
        if not self.frames:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        w = self.width()
        h = self.height()
        split = max(0, min(h, round(h * (1.0 - self.progress))))
        # 整数像素对齐 + CompositionMode_Source 直接覆写：零重采样、零 alpha 叠加闪深、SIMD memcpy 极速拷贝
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if split > 0:
            painter.save()
            painter.setClipRect(0, 0, w, split)
            painter.drawPixmap(0, split - h, self.frames[0])
            painter.restore()
        if split < h:
            painter.save()
            painter.setClipRect(0, split, w, h - split)
            painter.drawPixmap(0, split, self.frames[1])
            painter.restore()
        if 1 <= split < h:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(rgba(self.host.theme['border'], min(1.0, self.host.opacity / 100 + 0.15)), 1))
            painter.drawLine(0, split, w - 1, split)

    def mousePressEvent(self, event): event.accept()
    def mouseMoveEvent(self, event): event.accept()
    def mouseReleaseEvent(self, event): event.accept()
    def wheelEvent(self, event): event.accept()
    def contextMenuEvent(self, event): event.accept()
