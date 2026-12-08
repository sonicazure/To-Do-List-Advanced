"""Equal spine tabs with smooth sub-pixel slide, soft bookmark corners and refined typography."""
import math
from functools import lru_cache
from PySide6.QtCore import Qt, QRectF, QEasingCurve, QTimer, QPointF, QSignalBlocker
from PySide6.QtGui import QPainter, QPen, QColor, QFontMetrics, QFont, QCursor, QFontDatabase, QDropEvent, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget, QAbstractButton
from .classic_widgets import native_font, rgba, blend_color
from .motion_engine import SmoothAnimation

RAIL_WIDTH = 22
HIT_SLOP = 14
HIT_WIDTH = RAIL_WIDTH + HIT_SLOP
RETRACTED_OFFSET = RAIL_WIDTH // 2
TAB_GAP = 1
HOVER_OPEN_MS = 80
HOVER_CLOSE_MS = 90


@lru_cache(maxsize=1)
def tab_family():
    families = set(QFontDatabase.families())
    for candidate in ('Segoe UI Variable Small', 'Segoe UI Variable Text', 'Segoe UI'):
        if candidate in families:
            return candidate
    return 'Segoe UI'


@lru_cache(maxsize=16)
def _cached_tab_font(font_size, active=False):
    weight = QFont.Weight.DemiBold if active else QFont.Weight.Medium
    font = native_font(tab_family(), min(9.5, max(8.5, font_size - 2.0)),
                       hinting=QFont.HintingPreference.PreferNoHinting, weight=weight)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
    while font.pointSizeF() > 7.0 and (QFontMetrics(font).horizontalAdvance('TRANSLATOR') > 112
                                       or QFontMetrics(font).height() > RAIL_WIDTH - 5):
        font.setPointSizeF(font.pointSizeF() - 0.5)
    return font


def tab_font(host, active=False):
    return _cached_tab_font(host.font_size, active)


@lru_cache(maxsize=64)
def _cached_tab_text_pixmap(label_upper: str, font_size: int, active: bool, rgba_int: int, height: int, dpr100: int):
    dpr = max(1.0, dpr100 / 100.0)
    pm = QPixmap(math.ceil(RAIL_WIDTH * dpr), math.ceil(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    tp = QPainter(pm)
    tp.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    text_center_x = RAIL_WIDTH / 2.0 + (0.6 if active else 0.0)
    tp.translate(text_center_x, height / 2.0)
    tp.rotate(-90)
    tp.setFont(_cached_tab_font(font_size, active))
    tp.setPen(QColor.fromRgba(rgba_int))
    tp.drawText(QRectF(-height / 2.0, -RAIL_WIDTH / 2.0, float(height), float(RAIL_WIDTH)),
                Qt.AlignmentFlag.AlignCenter, label_upper)
    tp.end()
    return pm


@lru_cache(maxsize=32)
def _cached_left_rounded_path(w, h, inset, radius):
    rect = QRectF(inset, inset, max(0.0, w - 2.0 * inset), max(0.0, h - 2.0 * inset))
    r = min(radius, rect.width() / 2.0, rect.height() / 2.0)
    path = QPainterPath()
    path.moveTo(rect.right(), rect.top())
    path.lineTo(rect.left() + r, rect.top())
    path.quadTo(rect.left(), rect.top(), rect.left(), rect.top() + r)
    path.lineTo(rect.left(), rect.bottom() - r)
    path.quadTo(rect.left(), rect.bottom(), rect.left() + r, rect.bottom())
    path.lineTo(rect.right(), rect.bottom())
    path.closeSubpath()
    return path


def _left_rounded_path(rect, radius=4.0):
    return _cached_left_rounded_path(round(rect.width(), 2), round(rect.height(), 2), round(rect.left(), 2), radius)


class WorkspaceTab(QAbstractButton):
    def __init__(self, host, key, label, parent):
        super().__init__(parent)
        self.host, self.key, self.label = host, key, label
        self._offset = 0.0
        self._target = None
        self._hovered = False
        self._candidate = False
        self._keyboard_focus = False
        self._active = None
        self._accent_t = 1.0 if host.active_workspace == key else 0.0
        self.motion = SmoothAnimation(self)
        self.motion.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.motion.valueChanged.connect(self.set_offset)
        self.accent_motion = SmoothAnimation(self)
        self.accent_motion.setDuration(170)
        self.accent_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.accent_motion.valueChanged.connect(self._set_accent_t)
        self.open_timer = QTimer(self)
        self.open_timer.setSingleShot(True)
        self.open_timer.setInterval(HOVER_OPEN_MS)
        self.open_timer.timeout.connect(self.confirm_hover)
        self.close_timer = QTimer(self)
        self.close_timer.setSingleShot(True)
        self.close_timer.setInterval(HOVER_CLOSE_MS)
        self.close_timer.timeout.connect(self.end_hover)
        self.setCheckable(True)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName('切换到 ' + label)
        self.clicked.connect(lambda: host.select_workspace(key))

    def _set_accent_t(self, value):
        self._accent_t = float(value)
        self.update()

    def set_offset(self, value):
        self._offset = float(value)
        self.update()

    def sync(self, animate=True):
        active = self.host.active_workspace == self.key
        self.setChecked(active)
        if active != self._active and not self._candidate:
            self._hovered = False
            self.close_timer.stop()
        active_changed = (active != self._active)
        self._active = active
        if active_changed:
            accent_target = 1.0 if active else 0.0
            self.accent_motion.stop()
            if not animate or not self.isVisible():
                self._accent_t = accent_target
            else:
                with QSignalBlocker(self.accent_motion):
                    self.accent_motion.setStartValue(self._accent_t)
                    self.accent_motion.setEndValue(accent_target)
                    self.accent_motion.setCurrentTime(0)
                self.accent_motion.start()

        target = 0.0 if active or self._hovered or (self.hasFocus() and self._keyboard_focus) else float(RETRACTED_OFFSET)
        if target == self._target:
            self.update()
            return
        initial = self._target is None
        self._target = target
        self.motion.stop()
        if initial or not animate:
            self.set_offset(target)
        else:
            expanding = target < self._offset
            base_ms = 220 if expanding else 200
            duration = max(70, round(base_ms * abs(target - self._offset) / RETRACTED_OFFSET))
            with QSignalBlocker(self.motion):
                self.motion.setDuration(duration)
                self.motion.setEasingCurve(QEasingCurve.Type.OutQuart if expanding else QEasingCurve.Type.OutCubic)
                self.motion.setStartValue(self._offset)
                self.motion.setEndValue(target)
                self.motion.setCurrentTime(0)
            self.motion.start()
        self.update()

    def enterEvent(self, event):
        point = event.position().toPoint() if hasattr(event, 'position') else self.mapFromGlobal(QCursor.pos())
        self.consider_hover(point)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._candidate = False
        self.open_timer.stop()
        if self._hovered:
            self.close_timer.start()
        super().leaveEvent(event)

    def hitButton(self, point):
        return self.rect().contains(point) and point.x() >= round(self._offset)

    def consider_hover(self, point):
        self._candidate = self.hitButton(point)
        self.setCursor(Qt.PointingHandCursor if self._candidate else Qt.ArrowCursor)
        if self._candidate:
            self.close_timer.stop()
            if not self._hovered and not self.open_timer.isActive():
                self.open_timer.start()
        else:
            self.open_timer.stop()
            if self._hovered and not self.close_timer.isActive():
                self.close_timer.start()

    def confirm_hover(self):
        if self._candidate and self.isVisible() and self.isEnabled():
            self._hovered = True
            self.sync()

    def end_hover(self):
        if not self._candidate:
            self._hovered = False
            self.sync()

    def mouseMoveEvent(self, event):
        self.consider_hover(event.position().toPoint())
        super().mouseMoveEvent(event)

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        self.sync()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._keyboard_focus = False
        self.sync()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self.open_timer.stop()
        self.close_timer.stop()
        self._candidate = False
        self._hovered = False
        self.motion.stop()
        self.accent_motion.stop()
        self._target = None
        self.sync(animate=False)
        super().hideEvent(event)

    def paintEvent(self, event):
        theme = self.host.theme
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        alpha = min(1.0, self.host.opacity / 100 + 0.2)
        bounds = QRectF(0, 0, RAIL_WIDTH, self.height())
        p.setClipRect(bounds)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(bounds, Qt.transparent)

        # Sub-pixel smooth slide (no round() stepping).
        reveal_scale = getattr(self, '_reveal_scale', 1.0)
        reveal = max(0.0, min(1.0, 1.0 - self._offset / max(1.0, float(RETRACTED_OFFSET))))
        emphasis = max(self._accent_t, reveal * 0.78)
        p.save()
        p.translate(self._offset + (1.0 - reveal_scale) * RAIL_WIDTH, 0.0)

        tab_rect = QRectF(0.0, 0.0, RAIL_WIDTH, float(self.height()))
        tab_path = _left_rounded_path(tab_rect, 4.0)
        paper_bg = blend_color(theme['paper_middle'], theme['paper'], emphasis)
        p.fillPath(tab_path, rgba(paper_bg, alpha))

        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        border_path = _left_rounded_path(tab_rect.adjusted(0.5, 0.5, -0.5, -0.5), 3.5)
        p.setPen(QPen(rgba(theme['paper_edge'], alpha), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(border_path)

        # Subtle 2px amber spine accent on the active tab.
        if self._accent_t > 0.02:
            bar_h = max(12.0, self.height() - 14.0)
            bar_y = (self.height() - bar_h) / 2.0
            p.setPen(Qt.NoPen)
            p.setBrush(rgba(theme['accent'], self._accent_t * min(1.0, alpha + 0.1)))
            p.drawRoundedRect(QRectF(1.0, bar_y, 2.0, bar_h), 1.0, 1.0)

        if self.hasFocus() and self._keyboard_focus:
            p.setPen(QPen(rgba(theme['fg'], .45), 1, Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(tab_rect.adjusted(3.5, 3.5, -3.5, -3.5), 2.0, 2.0)

        ink = blend_color(theme['sub'], theme['fg'], emphasis)
        dpr = max(1.0, self.devicePixelRatioF())
        text_pm = _cached_tab_text_pixmap(
            self.label.upper(),
            self.host.font_size,
            self._accent_t >= 0.5,
            ink.rgba(),
            self.height(),
            round(dpr * 100),
        )
        p.drawPixmap(0, 0, text_pm)
        p.restore()

        # Main-window spine join remains crisp even while retracted, fading out cleanly during reveal collapse.
        if reveal_scale > 0.02:
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.fillRect(QRectF(RAIL_WIDTH - 1, 0, 1, self.height()),
                       rgba(theme['paper_edge'], max(0.6, alpha) * reveal_scale))


class WorkspaceTabs(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.images = WorkspaceTab(host, 'images', 'Images', self)
        self.translator = WorkspaceTab(host, 'translator', 'Translator', self)
        self._full_height = 200
        self._clip_height = None
        self.setAcceptDrops(True)

    @property
    def full_height(self):
        return self._full_height

    def set_reveal_clip(self, avail_h, reveal_scale=1.0):
        """展开/收起期间按功能区实际露出高度同步裁切并同步缩回脊柱，绝不残留悬空侧边栏。"""
        scale = max(0.0, min(1.0, float(reveal_scale)))
        for tab in (self.images, self.translator):
            if getattr(tab, '_reveal_scale', 1.0) != scale:
                tab._reveal_scale = scale
                tab.update()
        if avail_h is None:
            target_h = self._full_height
            self._clip_height = None
        else:
            target_h = max(0, min(self._full_height, int(avail_h)))
            self._clip_height = target_h
        if target_h > 0 and self.height() != target_h:
            self.resize(HIT_WIDTH, target_h)
        return target_h

    def refresh(self):
        font = tab_font(self.host, active=True)
        key = font.toString()
        if key != getattr(self, '_layout_key', None):
            metrics = QFontMetrics(font)
            length = min(123, max(94, metrics.horizontalAdvance('TRANSLATOR') + 20))
            self.images.setGeometry(0, 0, HIT_WIDTH, length)
            self.translator.setGeometry(0, length + TAB_GAP, HIT_WIDTH, length)
            self._full_height = 2 * length + TAB_GAP
            if self._clip_height is None:
                self.resize(HIT_WIDTH, self._full_height)
            self._layout_key = key
        for tab in (self.images, self.translator):
            tab.sync(animate=self.isVisible())
            tab.update()

    def drop_board(self):
        return self.host.picture_board.canvas if self.host.active_workspace == 'images' else self.host.translation_panel.board

    def dragEnterEvent(self, event):
        if event.position().x() >= RAIL_WIDTH:
            self.drop_board().dragEnterEvent(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        if event.position().x() < RAIL_WIDTH:
            event.ignore()
            return
        board = self.drop_board()
        point = board.mapFrom(self, event.position().toPoint())
        forwarded = QDropEvent(QPointF(point), event.proposedAction(), event.mimeData(), event.buttons(), event.modifiers())
        board.dropEvent(forwarded)
        if forwarded.isAccepted():
            event.acceptProposedAction()
        else:
            event.ignore()
