"""Editorial task list and amber controls, painted at native device resolution.

性能优化：
- 全量缓存系统字体族、高 DPI 检测、QFont 模板、颜色 RGB 解析与 Editorial 色板；
- ClassicIcon / ClassicSwitch / ClassicCard 全部接入高刷帧同步动画 SmoothAnimation；
- ClassicCard 缓存圆角路径与文本基准 Y，并原生绘制卡片淡出透明度（零 QGraphicsOpacityEffect 离屏拷屏）；
- AlphaNotice 支持离屏快照单次 blit 淡入淡出，彻底消灭通知栏动画时的 CPU 软件混合开销。
"""
import math
from bisect import bisect_left
from functools import lru_cache
from PySide6.QtCore import Qt, QRectF, QTimer, QEasingCurve, QEvent, QSignalBlocker, QPoint, QPointF
from PySide6.QtGui import (QPainter, QColor, QPen, QFont, QFontMetrics, QFontMetricsF, QTextDocument,
                           QAbstractTextDocumentLayout, QPalette, QPainterPath, QFontDatabase, QPixmap, QRegion)
from PySide6.QtWidgets import QWidget, QAbstractButton, QTextEdit, QApplication, QLabel, QSizePolicy, QFrame
from .icons import paint_icon
from .classic_metrics import CARD_PADDING_Y, CARD_GAP, TITLE_SIZE, TRANSLATION_HEADER_HEIGHT, CARD_CIRCLE_LEFT
from .motion_engine import SmoothAnimation
from .task_typography import prepare_task_document, layout_task

SELECTION_BLUE = '#0078D7'
CARD_RIGHT_SPACE = 22


@lru_cache(maxsize=1)
def _available_families():
    return set(QFontDatabase.families())


@lru_cache(maxsize=1)
def _is_high_dpi():
    app = QApplication.instance()
    if app is None:
        return True
    try:
        screens = app.screens()
        if screens:
            return max(screen.devicePixelRatio() for screen in screens) > 1.05
    except Exception:
        pass
    return True


@lru_cache(maxsize=1)
def _bold_cjk_family():
    families = _available_families()
    for candidate in ('Noto Serif SC', 'Source Han Serif SC', 'STZhongsong', 'DengXian'):
        if candidate in families:
            return candidate
    return 'DengXian'


@lru_cache(maxsize=64)
def _cached_bold_ui_font(size_key, hinting):
    family = _bold_cjk_family()
    font = QFont(family)
    if isinstance(size_key, float):
        font.setPointSizeF(size_key)
    else:
        font.setPointSize(size_key)
    font.setWeight(QFont.Weight.DemiBold if family == 'STZhongsong' else QFont.Weight.Bold)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    if hinting is None:
        hinting = (QFont.HintingPreference.PreferNoHinting if _is_high_dpi()
                   else QFont.HintingPreference.PreferVerticalHinting)
    font.setHintingPreference(hinting)
    return font


def bold_ui_font(size, *, hinting=None):
    return QFont(_cached_bold_ui_font(size, hinting))


@lru_cache(maxsize=128)
def _cached_native_font(family, size_key, bold, hinting, weight):
    is_dedicated_latin = family in ('Bodoni MT', 'Sitka Banner', 'Georgia') or family.startswith('Segoe UI Variable')
    wants_bold = bool(bold) or (weight is not None and weight >= QFont.Weight.DemiBold)
    if wants_bold and not is_dedicated_latin:
        return _cached_bold_ui_font(size_key, hinting)
    font = QFont(family)
    if isinstance(size_key, float):
        font.setPointSizeF(size_key)
    else:
        font.setPointSize(size_key)
    if weight is not None:
        font.setWeight(weight)
    else:
        font.setBold(bool(bold))
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    if hinting is None:
        hinting = (QFont.HintingPreference.PreferNoHinting if _is_high_dpi()
                   else QFont.HintingPreference.PreferVerticalHinting)
    font.setHintingPreference(hinting)
    return font


def native_font(family, size, bold=False, *, hinting=None, weight=None):
    return QFont(_cached_native_font(family, size, bool(bold), hinting, weight))


@lru_cache(maxsize=1)
def _title_family():
    families = _available_families()
    for candidate in ('Bodoni MT', 'Sitka Banner', 'Georgia', 'Times New Roman'):
        if candidate in families:
            return candidate
    return 'Bodoni MT'


@lru_cache(maxsize=1)
def _cached_classic_title_font():
    family = _title_family()
    size = 15.5 if family == 'Bodoni MT' else float(TITLE_SIZE)
    weight = QFont.Weight.DemiBold if family in ('Bodoni MT', 'Sitka Banner') else QFont.Weight.Bold
    font = native_font(family, size, hinting=QFont.HintingPreference.PreferNoHinting, weight=weight)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 101.0)
    return font


def classic_title_font():
    return QFont(_cached_classic_title_font())


@lru_cache(maxsize=32)
def _cached_title_left(char, font_key):
    font = QFont()
    font.fromString(font_key)
    return CARD_CIRCLE_LEFT - QFontMetricsF(font).leftBearing(char)


def classic_title_left(text, font=None):
    """Align the visible title edge with the todo completion circles."""
    f = font or _cached_classic_title_font()
    return _cached_title_left(text[:1] or 'T', f.toString())


@lru_cache(maxsize=256)
def _parse_rgb_tuple(value):
    c = QColor(value)
    return (c.red(), c.green(), c.blue(), c.alpha())


def _color_rgba_tuple(value):
    if isinstance(value, str):
        return _parse_rgb_tuple(value)
    if isinstance(value, QColor):
        return (value.red(), value.green(), value.blue(), value.alpha())
    c = QColor(value)
    return (c.red(), c.green(), c.blue(), c.alpha())


def blend_color(start, end, factor):
    t = max(0.0, min(1.0, float(factor)))
    if t <= 0.0:
        return QColor(start)
    if t >= 1.0:
        return QColor(end)
    ar, ag, ab, aa = _color_rgba_tuple(start)
    br, bg, bb, ba = _color_rgba_tuple(end)
    return QColor(
        round(ar + (br - ar) * t),
        round(ag + (bg - ag) * t),
        round(ab + (bb - ab) * t),
        round(aa + (ba - aa) * t),
    )


def rgba(value, opacity):
    a = round(max(0.0, min(1.0, float(opacity))) * 255)
    r, g, b, _ = _color_rgba_tuple(value)
    return QColor(r, g, b, a)


class ClassicModuleTitle(QLabel):
    """Use the main title's exact font and align the visible letter edges."""
    def __init__(self, text, host):
        super().__init__(text)
        self.host = host
        self.setFont(classic_title_font())
        self.setFixedHeight(TRANSLATION_HEADER_HEIGHT)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self._cached_left = None
        self._cached_key = None

    def text_left(self):
        key = (self.text(), self.font().toString())
        if key != self._cached_key:
            self._cached_key = key
            self._cached_left = classic_title_left(self.text(), self.font())
        return self._cached_left

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.fillRect(QRectF(0, 0, self.width(), 1), rgba(self.host.theme['border'], 100 / 255))
        painter.setFont(self.font())
        painter.setPen(QColor(self.host.theme['header_fg']))
        left = self.text_left()
        avail_w = max(0.0, self.width() - left - 32.0)
        fm = QFontMetricsF(self.font())
        cap_h = fm.capHeight() if fm.capHeight() > 0 else fm.ascent() * 0.72
        # Place the optical cap-height midline halfway between the 1px top divider
        # and the PaperStack top edge (height + 6px layout spacing), matching the eye icon.
        optical_center_y = (1.0 + self.height() + 6.0) / 2.0
        baseline_y = optical_center_y + cap_h / 2.0
        painter.save()
        painter.setClipRect(QRectF(left, 1.0, avail_w, float(self.height()) - 1.0))
        painter.drawText(QPointF(left, baseline_y), self.text())
        painter.restore()


def text_button_style(theme, flat=False):
    hover = 'transparent' if flat else theme['hover']
    pressed = 'transparent' if flat else theme['border']
    return f"""QPushButton {{color:{theme.get('accent_text', theme['accent'])};background:transparent;border:none;border-radius:4px;padding:3px 5px;}}
        QPushButton:hover {{color:{theme['fg']};background:{hover};}}
        QPushButton:pressed {{color:{theme['accent']};background:{pressed};}}"""


class ClassicIcon(QAbstractButton):
    def __init__(self, name, label, host, *, compact=False):
        super().__init__(host)
        self.host, self.name = host, name
        self.compact = compact
        self._hovered = False
        self._hover_t = 0.0
        self._hover_anim = SmoothAnimation(self)
        self._hover_anim.setDuration(100)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover_t)
        self.setFixedSize(24, 24)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.pressed.connect(self.update)
        self.released.connect(self.update)

    def _set_hover_t(self, value):
        self._hover_t = float(value)
        self.update()

    def _animate_hover(self, target):
        target = float(target)
        if abs(target - self._hover_t) < 0.001 and self._hover_anim.state() != SmoothAnimation.State.Running:
            return
        self._hover_anim.stop()
        with QSignalBlocker(self._hover_anim):
            self._hover_anim.setDuration(max(30, round(100 * abs(target - self._hover_t))))
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(target)
            self._hover_anim.setCurrentTime(0)
        self._hover_anim.start()

    def event(self, event):
        if hasattr(self, '_hovered'):
            if event.type() in (QEvent.Enter, QEvent.HoverEnter, QEvent.HoverMove):
                hovered = self.isEnabled()
                if hovered != self._hovered:
                    self._hovered = hovered
                    self._animate_hover(1.0 if hovered else 0.0)
            elif event.type() in (QEvent.Leave, QEvent.HoverLeave, QEvent.EnabledChange):
                self._hovered = False
                self._animate_hover(0.0)
                self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
                self.update()
        return super().event(event)

    def mouseMoveEvent(self, event):
        hovered = self.isEnabled() and self.rect().contains(event.position().toPoint())
        if hovered != self._hovered:
            self._hovered = hovered
            self._animate_hover(1.0 if hovered else 0.0)
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        th = self.host.theme
        if self.isEnabled():
            if self.isDown():
                p.setPen(Qt.NoPen)
                p.setBrush(rgba(th['accent'], .18))
                p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
                p.translate(0, 1)
            elif self._hover_t > 0.01:
                p.setPen(Qt.NoPen)
                p.setBrush(rgba(th['fg'], .07 * self._hover_t))
                p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        if not self.isEnabled():
            color = QColor(th['sub'])
        elif self.isDown():
            color = QColor(th['accent'])
        else:
            color = blend_color(th['header_fg'], th['accent'], self._hover_t)
        if self.compact:
            if self.isEnabled() and not self.isDown() and self.name != 'plus':
                color = blend_color(th['tool'], th['accent'], self._hover_t)
            size = 18 if self.name == 'plus' else 16
            inset = (24 - size) / 2
            paint_icon(p, self.name, QRectF(inset, inset, size, size), color, 1.18)
        else:
            paint_icon(p, self.name, QRectF(3, 3, 18, 18), color, 1.35)


class ProgressLine(QWidget):
    """A quiet separator, with progress also expressed in the footer text."""
    def __init__(self, host):
        super().__init__(host.todo_footer)
        self.host = host
        self.fraction = 0.

    def set_counts(self, completed, pending):
        total = completed + pending
        self.fraction = completed / total if total else 0.
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        th = self.host.theme
        p.fillRect(QRectF(0, .5, self.width(), 1), rgba(th['track'], .8 * self.host.opacity / 100))
        if self.fraction:
            p.fillRect(QRectF(0, .25, self.width() * self.fraction, 1.5), QColor(th['ring']))


_EDITORIAL_DARK = dict(
    bg='#1F2227', surface='#282C33', tint='#24282F',
    border='#3A404B', soft='#2E343E', fg='#EDEAE3', sub='#9398A2',
    ink_bg='#EDEAE3', ink_fg='#1F2227', ink_hover='#FFFFFF',
    switch_on='#EDEAE3', switch_off='#3B414D', switch_knob_on='#1F2227', switch_knob_off='#D5D2CA',
    amber='#F2A32B', amber_soft='#3A3122',
    ok='#58B87E', ok_soft='#213328',
    err='#E06B60', err_soft='#3A2424',
)
_EDITORIAL_LIGHT = dict(
    bg='#FAF8F3', surface='#FFFFFF', tint='#F2EFE8',
    border='#DED9CE', soft='#EAE5DC', fg='#2B2925', sub='#777166',
    ink_bg='#2B2925', ink_fg='#FAF8F3', ink_hover='#3E3B35',
    switch_on='#2B2925', switch_off='#D5D0C6', switch_knob_on='#FFFFFF', switch_knob_off='#FFFFFF',
    amber='#DF8F17', amber_soft='#FDF2DF',
    ok='#3E9E63', ok_soft='#EBF5EF',
    err='#C34C41', err_soft='#FCECEB',
)


def editorial_palette(theme_name):
    return _EDITORIAL_DARK if theme_name == '暗色' else _EDITORIAL_LIGHT


class ClassicSwitch(QAbstractButton):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self._knob = 0.0
        self._knob_anim = SmoothAnimation(self)
        self._knob_anim.setDuration(120)
        self._knob_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._knob_anim.valueChanged.connect(self._set_knob)
        self.setCheckable(True)
        self.setFixedSize(34, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggled.connect(self._animate_knob)

    def _set_knob(self, value):
        self._knob = float(value)
        self.update()

    def _animate_knob(self, checked):
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._knob_anim.stop()
            self._knob = target
            self.update()
            return
        self._knob_anim.stop()
        with QSignalBlocker(self._knob_anim):
            self._knob_anim.setDuration(max(30, round(120 * abs(target - self._knob))))
            self._knob_anim.setStartValue(self._knob)
            self._knob_anim.setEndValue(target)
            self._knob_anim.setCurrentTime(0)
        self._knob_anim.start()

    def setChecked(self, checked):
        super().setChecked(checked)
        if not self.isVisible():
            self._knob_anim.stop()
            self._knob = 1.0 if checked else 0.0
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = editorial_palette(self.host.theme_name)
        track = blend_color(pal['switch_off'], pal['switch_on'], self._knob)
        knob = blend_color(pal['switch_knob_off'], pal['switch_knob_on'], self._knob)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 9.0, 9.0)
        p.setBrush(knob)
        diameter = self.height() - 6.0
        travel = self.width() - diameter - 6.0
        x = 3.0 + travel * self._knob
        p.drawEllipse(QRectF(x, 3.0, diameter, diameter))


class AlphaNotice(QWidget):
    """原生支持离屏快照单次 blit 淡入淡出的通知条，零 QGraphicsOpacityEffect 开销。"""
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self._fade_opacity = 1.0
        self._snapshot = None

    def begin_fade_snapshot(self):
        if self.width() <= 0 or self.height() <= 0:
            self._snapshot = None
            return
        if self.layout():
            self.layout().activate()
        dpr = max(1.0, self.devicePixelRatioF())
        pix = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        self._snapshot = None
        saved_op = self._fade_opacity
        self._fade_opacity = 1.0
        p = QPainter(pix)
        self._paint_chrome(p)
        self.render(p, QPoint(), QRegion(), QWidget.DrawChildren)
        p.end()
        self._fade_opacity = saved_op
        self._snapshot = pix
        for child in self.findChildren(QWidget):
            if child.parentWidget() is self:
                child.setProperty('_notice_was_visible', not child.isHidden())
                child.hide()

    def end_fade_snapshot(self, keep_visible=True):
        had_snap = self._snapshot is not None
        self._snapshot = None
        if had_snap and keep_visible:
            for child in self.findChildren(QWidget):
                if child.parentWidget() is self and child.property('_notice_was_visible'):
                    child.show()
        self.update()

    def set_fade_opacity(self, value):
        self._fade_opacity = max(0.0, min(1.0, float(value)))
        self.update()

    def _paint_chrome(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillPath(path, rgba(self.host.theme['panel'], min(1, self.host.opacity / 100 + .2)))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(rgba(self.host.theme['border'], min(1, self.host.opacity / 100 + .2) * 0.8), 1))
        painter.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), 4, 4)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._snapshot is not None:
            painter.setOpacity(self._fade_opacity)
            painter.drawPixmap(0, 0, self._snapshot)
            return
        self._paint_chrome(painter)


class InlineEdit(QTextEdit):
    """Frameless auto-wrapping inline editor: Enter saves, Shift+Enter inserts newline."""
    def __init__(self, card):
        super().__init__(card)
        self.card = card
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setAcceptRichText(False)
        self._layout_key = None
        self._in_layout = False

    def load_task(self, text):
        prepare_task_document(self.document(), self.font(), text)
        self.textChanged.connect(self.card.on_editor_text_changed)

    def content_height(self, width):
        doc = self.document()
        key = (width, doc.revision())
        if not self._in_layout and key != self._layout_key:
            self._in_layout = True
            try:
                layout_task(doc, width)
                self._layout_key = key
            finally:
                self._in_layout = False
        return math.ceil(doc.size().height()) - self.card.leading

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.card.finish_edit(cancel=True)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.textCursor().insertBlock()
            else:
                self.card.finish_edit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        # A queued focus-out from the previous edit must not close a reopened row.
        if self.card.editor is self:
            QTimer.singleShot(0, self, self._finish_if_current)

    def _finish_if_current(self):
        if self.card.editor is self and not self.hasFocus():
            self.card.finish_edit()


class TaskListSurface(QWidget):
    """Paint only the visible gaps, leaving the continuous window background intact."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.rows = ()
        self.gaps = []

    def set_rows(self, rows):
        self.rows = tuple(rows)
        self.gaps = [row.y() - CARD_GAP / 2 for row in self.rows[1:]]
        self.update()

    def paintEvent(self, event):
        host = self.host
        if not self.gaps or host.opacity <= 40 or host.dragging_task:
            return
        t = (host.opacity - 40) / 60
        strength = (.16 if host.theme_name == '暗色' else .15) * t * t * (3 - 2 * t)
        clip = event.rect()
        p = QPainter(self)
        dpr = self.devicePixelRatioF()
        rule_px = max(1, round(dpr))
        for i in range(bisect_left(self.gaps, clip.top()), len(self.gaps)):
            y = self.gaps[i]
            if y >= clip.bottom() + 1:
                break
            a, b = self.rows[i:i + 2]
            if (a.editor or b.editor or a.motion.state() == SmoothAnimation.State.Running
                    or b.motion.state() == SmoothAnimation.State.Running):
                continue
            alpha = strength * (1 - max(a._hover_t, b._hover_t)) * min(a._card_opacity, b._card_opacity)
            if alpha > 0:
                left = a.text_left + a.hang
                width = a.width() - CARD_RIGHT_SPACE - left
                top = round(y * dpr - rule_px / 2) / dpr
                p.fillRect(QRectF(left, top, width, rule_px / dpr),
                           rgba(host.theme['fg'], alpha))
        p.end()


class ClassicCard(QWidget):
    def __init__(self, task, host):
        super().__init__(host.content)
        self.host, self.task = host, task
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.doc = QTextDocument(self)
        self.editor = None
        self.hover = False
        self.delete_hover = False
        self._hover_t = 0.0
        self._card_opacity = 1.0
        self._cached_origin_key = None
        self._cached_origin_y = float(CARD_PADDING_Y)
        self._cached_path_size = None
        self._cached_rounded_path = None
        self._text_pixmap = None
        self._text_pixmap_key = None
        self._hover_anim = SmoothAnimation(self)
        self._hover_anim.setDuration(90)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover_t)
        self.flash_strength = 0.0
        self.flash = SmoothAnimation(self)
        self.flash.setDuration(850)
        self.flash.setStartValue(0.0)
        self.flash.setKeyValueAt(.18, 1.0)
        self.flash.setEndValue(0.0)
        self.flash.valueChanged.connect(self.set_flash_strength)
        self.pressed = False
        self.press_circle = False
        self.drop_after = False
        self.motion = SmoothAnimation(self, target=self, prop=b'pos')
        self.motion.setDuration(190)
        self.motion.finished.connect(self._update_gaps)
        self.motion.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.timeout.connect(lambda: self.host.toggle_task(self.task['id']))
        self.hold_timer = QTimer(self)
        self.hold_timer.setSingleShot(True)
        self.hold_timer.timeout.connect(self.begin_drag)
        self.refresh()

    def _update_gaps(self):
        surface = self.host.content
        surface.update(0, self.y() - CARD_GAP, self.width(), CARD_GAP)
        surface.update(0, self.y() + self.height(), self.width(), CARD_GAP)

    def set_card_opacity(self, value):
        self._card_opacity = max(0.0, min(1.0, float(value)))
        self._update_gaps()
        self.update()

    def _set_hover_t(self, value):
        self._hover_t = float(value)
        self._update_gaps()
        self.update()

    def _animate_hover(self, target):
        target = float(target)
        if not self.isVisible():
            self._hover_anim.stop()
            self._hover_t = target
            return
        self._hover_anim.stop()
        with QSignalBlocker(self._hover_anim):
            self._hover_anim.setDuration(max(25, round(90 * abs(target - self._hover_t))))
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(target)
            self._hover_anim.setCurrentTime(0)
        self._hover_anim.start()

    def refresh(self):
        self.layout_revision = getattr(self, 'layout_revision', 0) + 1
        self._cached_origin_key = None
        self._text_pixmap = None
        self._text_pixmap_key = None
        font = native_font(self.host.font_family, self.host.font_size, self.host.font_bold)
        font.setStrikeOut(bool(self.task['done']))
        # Reordering and theme changes should not reshape every paragraph.
        key = (font.key(), self.devicePixelRatioF(), self.task['text'])
        if key != getattr(self, '_document_key', None):
            self.hang, self.leading = prepare_task_document(self.doc, font, self.task['text'])
            self._document_key = key
            self._height_width = None
        self.setAccessibleName(self.task['text'])
        fm = QFontMetricsF(font)
        self.first_line_height = fm.height()
        # Optical center of first-line glyphs (CJK + Latin) relative to text top.
        self.first_line_center = fm.ascent() - (fm.capHeight() * 0.48 if fm.capHeight() > 0 else fm.ascent() * 0.38)
        self.check_size = max(16, round((self.host.font_size + 10) * .75))
        self.circle_left = CARD_CIRCLE_LEFT
        self.circle_diameter = self.check_size - 5
        self.text_left = round(2 * self.circle_left + self.circle_diameter) - self.hang
        self.update()

    def height_for_width(self, width):
        if self.editor is not None:
            text_width = max(40, width - self.text_left - CARD_RIGHT_SPACE)
            editor_height = self.editor.content_height(text_width)
            return math.ceil(max(editor_height, self.check_size)) + 2 * CARD_PADDING_Y
        if self._height_width == width:
            return self._cached_height
        layout_task(self.doc, max(40, width - self.text_left - CARD_RIGHT_SPACE))
        self._height_width = width
        self._cached_origin_key = None
        self._cached_height = math.ceil(max(self.doc.size().height() - self.leading, self.check_size)) + 2 * CARD_PADDING_Y
        return self._cached_height

    def _text_origin_y(self):
        if self.editor is not None:
            text_width = max(40, self.width() - self.text_left - CARD_RIGHT_SPACE)
            content_h = self.editor.content_height(text_width)
            if content_h <= self.first_line_height + 2.0:
                return (self.height() - content_h) / 2.0
            return float(CARD_PADDING_Y)
        key = (self.width(), self.height(), self.layout_revision)
        if key != self._cached_origin_key:
            content_h = self.doc.size().height() - self.leading
            self._cached_origin_y = (
                (self.height() - content_h) / 2.0
                if content_h <= self.first_line_height + 2.0
                else float(CARD_PADDING_Y)
            )
            self._cached_origin_key = key
        return self._cached_origin_y

    def circle_rect(self):
        # Strictly center the amber circle with the optical midline of the first line of text.
        center_y = self._text_origin_y() + self.first_line_center
        return QRectF(self.circle_left, center_y - self.circle_diameter / 2.0,
                      self.circle_diameter, self.circle_diameter)

    def circle_hit_rect(self):
        return QRectF(0, 0, max(24.0, self.text_left - 2.0), float(self.height()))

    def delete_rect(self):
        # Keep a stable, square target outside the document in both display modes.
        return QRectF(self.width() - CARD_RIGHT_SPACE, (self.height() - CARD_RIGHT_SPACE) / 2,
                      CARD_RIGHT_SPACE, CARD_RIGHT_SPACE)

    def set_flash_strength(self, value):
        self.flash_strength = float(value)
        self.update()

    def flash_created(self):
        self.flash.stop()
        self.flash.start()

    def _rounded_path(self):
        sz = (self.width(), self.height())
        if sz != self._cached_path_size or self._cached_rounded_path is None:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 7, 7)
            self._cached_rounded_path = path
            self._cached_path_size = sz
        return self._cached_rounded_path

    def _get_text_pixmap(self, color_hex):
        dpr = max(1.0, self.devicePixelRatioF())
        key = (self.width(), self.layout_revision, color_hex, round(dpr * 100))
        if self._text_pixmap is not None and self._text_pixmap_key == key:
            return self._text_pixmap
        sz = self.doc.size()
        w = max(1, math.ceil(sz.width()) + 2)
        h = max(1, math.ceil(sz.height()) + 2)
        pm = QPixmap(math.ceil(w * dpr), math.ceil(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        tp = QPainter(pm)
        tp.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette.setColor(QPalette.ColorRole.Text, QColor(color_hex))
        self.doc.documentLayout().draw(tp, context)
        tp.end()
        self._text_pixmap = pm
        self._text_pixmap_key = key
        return pm

    def paintEvent(self, event):
        if self._card_opacity <= 0.001:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        th, alpha = self.host.theme, self.host.opacity / 100
        card_op = self._card_opacity
        dragging = self.host.card_drag.card is self
        hover = 1.0 if dragging or self.editor else self._hover_t
        # The parent owns the sheet. Never erase it, including during deletion.
        # Replace just the highlight with the target alpha so translucent rows
        # don't stack two layers of background, even on a fractional-DPI edge.
        if hover or self.flash_strength or self.motion.state() == SmoothAnimation.State.Running:
            surface = blend_color(th['bg'], th['hover'], hover * card_op)
            surface = blend_color(surface, th['accent'], .24 * self.flash_strength * card_op)
            extra = max(.12 * hover, .2 * self.flash_strength, .35 if dragging else 0.)
            opacity = max(1 / 255, min(1., alpha + extra * card_op))
            p.setCompositionMode(QPainter.CompositionMode_Source)
            p.fillPath(self._rounded_path(), rgba(surface, opacity))
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(card_op)
        if dragging:
            p.setPen(QPen(rgba(th['ring'], .75), 1))
            p.drawPath(self._rounded_path())
        circle = self.circle_rect()
        ink = blend_color(th['ring'], th['accent'], hover)
        if self.task['done']:
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            p.drawEllipse(circle.adjusted(-.6, -.6, .6, .6))
            paint_icon(p, 'check', circle, th['on_accent'], 2)
        else:
            p.setPen(QPen(ink, 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(circle)

        if self.editor is None:
            text_color = th['sub'] if self.task['done'] else th['fg']
            top = round(self._text_origin_y())
            # A pasted document can span many screens. Paint only the visible
            # portion instead of allocating one screen-width bitmap per line.
            if self.height() * self.devicePixelRatioF() > 4096:
                p.save()
                p.translate(self.text_left, top)
                ctx = QAbstractTextDocumentLayout.PaintContext()
                ctx.clip = QRectF(event.rect()).translated(-self.text_left, -top)
                ctx.palette.setColor(QPalette.Text, QColor(text_color))
                self.doc.documentLayout().draw(p, ctx)
                p.restore()
            else:
                pm = self._get_text_pixmap(text_color)
                p.drawPixmap(self.text_left, top, pm)
        if self._hover_t > 0.02 and not dragging and self.editor is None:
            p.save()
            p.setOpacity(self._hover_t * card_op)
            target = self.delete_rect()
            if self.delete_hover:
                p.setPen(Qt.NoPen)
                p.setBrush(rgba(th['accent'], .13))
                p.drawEllipse(target.adjusted(2, 2, -2, -2))
            paint_icon(p, 'close', target.adjusted(5, 5, -5, -5),
                       th['accent'] if self.delete_hover else th['sub'], 1.65)
            p.restore()

    def enterEvent(self, event):
        self.hover = True
        self._animate_hover(1.0)
        self.delete_hover = self.delete_rect().contains(event.position())
        self.update()

    def leaveEvent(self, event):
        self.hover = False
        self._animate_hover(0.0)
        self.delete_hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.host.editing and self.host.editing is not self:
            self.host.editing.finish_edit()
            return
        if self.editor:
            return
        self.host.todo_scroll.setFocus(Qt.MouseFocusReason)
        self.pressed = True
        self.press_point = event.position().toPoint()
        self.press_global = event.globalPosition().toPoint()
        self.press_delete = self.delete_rect().contains(event.position())
        if self.press_delete and self._hover_t <= .02:
            self.pressed = False
            return
        self.press_circle = (not self.press_delete) and self.circle_hit_rect().contains(event.position())
        if not self.press_delete and not self.press_circle:
            self.hold_timer.start(450)

    def mouseMoveEvent(self, event):
        inside = self.rect().contains(event.position().toPoint())
        if self.hover != inside:
            self.hover = inside
            self._animate_hover(1.0 if inside else 0.0)
        delete_hover = self.delete_rect().contains(event.position())
        if delete_hover != self.delete_hover:
            self.delete_hover = delete_hover
            self.update()
        if self.pressed and not self.press_delete and not self.editor:
            if self.host.card_drag.card is None and (event.globalPosition().toPoint() - self.press_global).manhattanLength() >= QApplication.startDragDistance():
                self.begin_drag()
            if self.host.card_drag.card is self:
                self.host.card_drag.update(event.globalPosition().toPoint())

    def mouseReleaseEvent(self, event):
        if self.host.card_drag.card is self:
            self.host.card_drag.finish()
            return
        self.hold_timer.stop()
        if event.button() != Qt.MouseButton.LeftButton or not self.pressed:
            return
        self.pressed = False
        point = event.position().toPoint()
        if not self.rect().contains(point) or (point - self.press_point).manhattanLength() > QApplication.startDragDistance():
            return
        if self.press_delete and self.delete_rect().contains(event.position()):
            self.click_timer.stop()
            self.host.delete_task(self.task['id'])
        elif self.press_circle and self.circle_hit_rect().contains(event.position()):
            # Zero-latency completion toggle on the circle target.
            self.click_timer.stop()
            self.host.toggle_task(self.task['id'])
        elif not self.press_delete and not self.delete_rect().contains(event.position()):
            self.click_timer.start(250)

    def mouseDoubleClickEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.delete_rect().contains(event.position())
                and not self.circle_hit_rect().contains(event.position())):
            self.pressed = False
            self.click_timer.stop()
            self.hold_timer.stop()
            self.start_edit()

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            return
        if event.key() == Qt.Key.Key_Escape and self.host.card_drag.card is self:
            self.host.card_drag.finish(cancel=True)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_F2):
            self.start_edit()
        elif event.key() == Qt.Key.Key_Space:
            self.host.toggle_task(self.task['id'])
        else:
            super().keyPressEvent(event)

    def start_edit(self):
        if self.editor:
            return
        if self.host.editing:
            self.host.editing.finish_edit()
        self.host.editing = self
        self.editor = InlineEdit(self)
        self.editor.setFont(native_font(self.host.font_family, self.host.font_size, self.host.font_bold))
        th = self.host.theme
        self.editor.setStyleSheet(
            f"QTextEdit {{background:transparent;color:{th['fg']};border:none;"
            f"selection-background-color:{SELECTION_BLUE};selection-color:#FFFFFF;padding:0;}}"
        )
        self.editor.load_task(self.task['text'])
        self.place_editor()
        self.editor.show()
        self.editor.selectAll()
        self.editor.setFocus()
        self.layout_revision = getattr(self, 'layout_revision', 0) + 1
        self.host.fit_content()
        self.update()

    def on_editor_text_changed(self):
        if self.editor is None or self.editor._in_layout:
            return
        wanted = self.height_for_width(self.width())
        if wanted != self.height():
            self.layout_revision = getattr(self, 'layout_revision', 0) + 1
            self.host.fit_content()
        self.place_editor()

    def place_editor(self):
        if self.editor:
            text_width = max(40, self.width() - self.text_left - CARD_RIGHT_SPACE)
            editor_height = max(math.ceil(self.first_line_height), self.editor.content_height(text_width)) + 2
            top = max(0, round(self._text_origin_y()))
            self.editor.setGeometry(self.text_left, top, text_width, editor_height + self.leading)

    def resizeEvent(self, event):
        self.place_editor()

    def finish_edit(self, cancel=False):
        if not self.editor:
            return
        editor = self.editor
        text = editor.toPlainText().rstrip()
        if not cancel and text.strip() and text != self.task['text']:
            if not self.host.change(lambda: self.host.store.save(text, self.task['id']), reflow=False):
                editor.setFocus()
                return
        self.editor = None
        self.host.editing = None
        editor.hide()
        editor.deleteLater()
        self.host.rebuild()

    def begin_drag(self):
        if self.pressed and not self.press_delete:
            self.host.card_drag.begin(self)
