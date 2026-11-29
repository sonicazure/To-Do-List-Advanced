"""Original square cards and amber controls, painted at native device resolution."""
import math
from functools import lru_cache
from PySide6.QtCore import Qt, QRectF, QTimer, QPropertyAnimation, QEasingCurve, QVariantAnimation, QEvent, QSignalBlocker
from PySide6.QtGui import (QPainter, QColor, QPen, QFont, QFontMetrics, QFontMetricsF, QTextDocument,
                           QTextOption, QAbstractTextDocumentLayout, QPalette, QPainterPath, QFontDatabase)
from PySide6.QtWidgets import QWidget, QAbstractButton, QPlainTextEdit, QApplication, QLabel, QSizePolicy, QFrame
from .icons import paint_icon
from .classic_metrics import CARD_PADDING_Y, TITLE_SIZE, TRANSLATION_HEADER_HEIGHT, CARD_CIRCLE_LEFT

SELECTION_BLUE = '#0078D7'
CARD_RIGHT_SPACE = 28


@lru_cache(maxsize=1)
def _available_families():
    return set(QFontDatabase.families())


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


def bold_ui_font(size, *, hinting=None):
    family = _bold_cjk_family()
    font = QFont(family)
    if isinstance(size, float):
        font.setPointSizeF(size)
    else:
        font.setPointSize(size)
    font.setWeight(QFont.Weight.DemiBold if family == 'STZhongsong' else QFont.Weight.Bold)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    if hinting is None:
        hinting = (QFont.HintingPreference.PreferNoHinting if _is_high_dpi()
                   else QFont.HintingPreference.PreferVerticalHinting)
    font.setHintingPreference(hinting)
    return font


def native_font(family, size, bold=False, *, hinting=None, weight=None):
    # Replace harsh synthetic/YaHei bold across the UI with Noto Serif SC SemiBold,
    # while leaving dedicated Latin display/tag fonts untouched.
    is_dedicated_latin = family in ('Bodoni MT', 'Sitka Banner', 'Georgia') or family.startswith('Segoe UI Variable')
    wants_bold = bool(bold) or (weight is not None and weight >= QFont.Weight.DemiBold)
    if wants_bold and not is_dedicated_latin:
        return bold_ui_font(size, hinting=hinting)
    font = QFont(family)
    if isinstance(size, float):
        font.setPointSizeF(size)
    else:
        font.setPointSize(size)
    if weight is not None:
        font.setWeight(weight)
    else:
        font.setBold(bold)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    if hinting is None:
        hinting = (QFont.HintingPreference.PreferNoHinting if _is_high_dpi()
                   else QFont.HintingPreference.PreferVerticalHinting)
    font.setHintingPreference(hinting)
    return font


@lru_cache(maxsize=1)
def _title_family():
    families = _available_families()
    for candidate in ('Bodoni MT', 'Sitka Banner', 'Georgia', 'Times New Roman'):
        if candidate in families:
            return candidate
    return 'Bodoni MT'


def classic_title_font():
    family = _title_family()
    size = 15.5 if family == 'Bodoni MT' else float(TITLE_SIZE)
    weight = QFont.Weight.DemiBold if family in ('Bodoni MT', 'Sitka Banner') else QFont.Weight.Bold
    font = native_font(family, size, hinting=QFont.HintingPreference.PreferNoHinting, weight=weight)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 101.0)
    return font


def classic_title_left(text, font=None):
    """Align the visible title edge with the todo completion circles."""
    return CARD_CIRCLE_LEFT - QFontMetricsF(font or classic_title_font()).leftBearing(text[:1] or 'T')


def blend_color(start, end, factor):
    t = max(0.0, min(1.0, float(factor)))
    a, b = QColor(start), QColor(end)
    result = QColor()
    result.setRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
        a.alphaF() + (b.alphaF() - a.alphaF()) * t,
    )
    return result


class ClassicModuleTitle(QLabel):
    """Use the main title's exact font and align the visible letter edges."""
    def __init__(self, text, host):
        super().__init__(text)
        self.host = host
        self.setFont(classic_title_font())
        self.setFixedHeight(TRANSLATION_HEADER_HEIGHT)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)

    def text_left(self):
        return classic_title_left(self.text(), self.font())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.fillRect(QRectF(0, 0, self.width(), 1), rgba(self.host.theme['border'], 100 / 255))
        painter.setFont(self.font())
        painter.setPen(QColor(self.host.theme['header_fg']))
        left = self.text_left()
        painter.drawText(QRectF(left, 0, max(0, self.width() - left - 32), self.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, self.text())


def rgba(value, opacity):
    result = QColor(value)
    result.setAlphaF(max(0, min(1, opacity)))
    return result


def text_button_style(theme, flat=False):
    hover = 'transparent' if flat else theme['hover']
    pressed = 'transparent' if flat else theme['border']
    return f"""QPushButton {{color:{theme.get('accent_text', theme['accent'])};background:transparent;border:none;border-radius:4px;padding:3px 5px;}}
        QPushButton:hover {{color:{theme['fg']};background:{hover};}}
        QPushButton:pressed {{color:{theme['accent']};background:{pressed};}}"""


class ClassicIcon(QAbstractButton):
    def __init__(self, name, label, host):
        super().__init__(host)
        self.host, self.name = host, name
        self._hovered = False
        self._hover_t = 0.0
        self._hover_anim = QVariantAnimation(self)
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
        if abs(target - self._hover_t) < 0.001 and self._hover_anim.state() != QVariantAnimation.State.Running:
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
        self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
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
        paint_icon(p, self.name, QRectF(3, 3, 18, 18), color, 1.35)


def editorial_palette(theme_name):
    if theme_name == '暗色':
        return dict(
            bg='#1F2227', surface='#282C33', tint='#24282F',
            border='#3A404B', soft='#2E343E', fg='#EDEAE3', sub='#9398A2',
            ink_bg='#EDEAE3', ink_fg='#1F2227', ink_hover='#FFFFFF',
            switch_on='#EDEAE3', switch_off='#3B414D', switch_knob_on='#1F2227', switch_knob_off='#D5D2CA',
            amber='#F2A32B', amber_soft='#3A3122',
            ok='#58B87E', ok_soft='#213328',
            err='#E06B60', err_soft='#3A2424',
        )
    return dict(
        bg='#FAF8F3', surface='#FFFFFF', tint='#F2EFE8',
        border='#DED9CE', soft='#EAE5DC', fg='#2B2925', sub='#777166',
        ink_bg='#2B2925', ink_fg='#FAF8F3', ink_hover='#3E3B35',
        switch_on='#2B2925', switch_off='#D5D0C6', switch_knob_on='#FFFFFF', switch_knob_off='#FFFFFF',
        amber='#DF8F17', amber_soft='#FDF2DF',
        ok='#3E9E63', ok_soft='#EBF5EF',
        err='#C34C41', err_soft='#FCECEB',
    )


class ClassicSwitch(QAbstractButton):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self._knob = 0.0
        self._knob_anim = QVariantAnimation(self)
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
    def __init__(self, host):
        super().__init__(host)
        self.host = host

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.fillPath(path, rgba(self.host.theme['panel'], min(1, self.host.opacity / 100 + .2)))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(rgba(self.host.theme['border'], min(1, self.host.opacity / 100 + .2) * 0.8), 1))
        painter.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), 4, 4)


class InlineEdit(QPlainTextEdit):
    """Frameless auto-wrapping inline editor: Enter saves, Shift+Enter inserts newline."""
    def __init__(self, card):
        super().__init__(card)
        self.card = card
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(False)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.document().setDocumentMargin(0)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        option.setUseDesignMetrics(False)
        self.document().setDefaultTextOption(option)
        self._measure = QTextDocument(self)
        self._measure.setDocumentMargin(0)
        self._measure.setDefaultTextOption(option)
        self.textChanged.connect(self.card.on_editor_text_changed)

    def content_height(self, width):
        # QPlainTextDocumentLayout.documentSize().height() is in line units, not pixels.
        # Measure with a matching QTextDocument so edit height matches static card height exactly.
        self._measure.setDefaultFont(self.font())
        self._measure.setPlainText(self.toPlainText() or ' ')
        self._measure.setTextWidth(max(40, width))
        return math.ceil(self._measure.size().height())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.card.finish_edit(cancel=True)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
            else:
                self.card.finish_edit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        QTimer.singleShot(0, self.card.finish_edit)


class ClassicCard(QWidget):
    def __init__(self, task, host):
        super().__init__(host.content)
        self.host, self.task = host, task
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.doc = QTextDocument(self)
        self.doc.setDocumentMargin(0)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        option.setUseDesignMetrics(False)
        self.doc.setDefaultTextOption(option)
        self.editor = None
        self.hover = False
        self.delete_hover = False
        self._hover_t = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(90)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover_t)
        self.flash_strength = 0.0
        self.flash = QVariantAnimation(self)
        self.flash.setDuration(850)
        self.flash.setStartValue(0.0)
        self.flash.setKeyValueAt(.18, 1.0)
        self.flash.setEndValue(0.0)
        self.flash.valueChanged.connect(self.set_flash_strength)
        self.pressed = False
        self.press_circle = False
        self.drop_after = False
        self.motion = QPropertyAnimation(self, b'pos', self)
        self.motion.setDuration(200)
        self.motion.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.timeout.connect(lambda: self.host.toggle_task(self.task['id']))
        self.hold_timer = QTimer(self)
        self.hold_timer.setSingleShot(True)
        self.hold_timer.timeout.connect(self.begin_drag)
        self.refresh()

    def _set_hover_t(self, value):
        self._hover_t = float(value)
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
        self._height_width = None
        font = native_font(self.host.font_family, self.host.font_size, self.host.font_bold)
        font.setStrikeOut(bool(self.task['done']))
        self.doc.setDefaultFont(font)
        self.doc.setPlainText(self.task['text'])
        self.setAccessibleName(self.task['text'])
        fm = QFontMetricsF(font)
        self.first_line_height = fm.height()
        # Optical center of first-line glyphs (CJK + Latin) relative to text top.
        self.first_line_center = fm.ascent() - (fm.capHeight() * 0.48 if fm.capHeight() > 0 else fm.ascent() * 0.38)
        self.check_size = max(16, round((self.host.font_size + 10) * .75))
        self.circle_left = CARD_CIRCLE_LEFT
        self.circle_diameter = self.check_size - 4.44
        self.text_left = round(2 * self.circle_left + self.circle_diameter)
        self.update()

    def height_for_width(self, width):
        if self.editor is not None:
            text_width = max(40, width - self.text_left - CARD_RIGHT_SPACE)
            editor_height = self.editor.content_height(text_width)
            return math.ceil(max(editor_height, self.check_size)) + 2 * CARD_PADDING_Y
        if self._height_width == width:
            return self._cached_height
        self.doc.setTextWidth(max(40, width - self.text_left - CARD_RIGHT_SPACE))
        self._height_width = width
        self._cached_height = math.ceil(max(self.doc.size().height(), self.check_size)) + 2 * CARD_PADDING_Y
        return self._cached_height

    def _text_origin_y(self):
        if self.editor is not None:
            text_width = max(40, self.width() - self.text_left - CARD_RIGHT_SPACE)
            content_h = self.editor.content_height(text_width)
        else:
            content_h = self.doc.size().height()
        if content_h <= self.first_line_height + 2.0:
            return (self.height() - content_h) / 2.0
        return float(CARD_PADDING_Y)

    def circle_rect(self):
        # Strictly center the amber circle with the optical midline of the first line of text.
        center_y = self._text_origin_y() + self.first_line_center
        return QRectF(self.circle_left, center_y - self.circle_diameter / 2.0,
                      self.circle_diameter, self.circle_diameter)

    def circle_hit_rect(self):
        return QRectF(0, 0, max(24.0, self.text_left - 2.0), float(self.height()))

    def delete_rect(self):
        center_y = self._text_origin_y() + self.first_line_center
        return QRectF(self.width() - 26, center_y - 11.0, 22, 22)

    def set_flash_strength(self, value):
        self.flash_strength = float(value)
        self.update()

    def flash_created(self):
        self.flash.stop()
        self.flash.start()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        th, alpha = self.host.theme, self.host.opacity / 100
        rect = QRectF(self.rect())
        radius = 3.0
        rounded = QPainterPath()
        rounded.addRoundedRect(rect, radius, radius)

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        dragging = self.host.card_drag.card is self
        hover_mix = 1.0 if dragging else self._hover_t
        background_alpha = max(1 / 255, min(1, alpha + (.2 if dragging else .2 * self.flash_strength)))
        resting = blend_color(th['paper'], th['bg'], 0.38) if self.task['done'] else QColor(th['paper'])
        background = blend_color(resting, th['hover'], hover_mix)
        tint = QColor(th['accent'])
        mix = .25 * self.flash_strength
        background.setRgbF(*(background.getRgbF()[i] * (1 - mix) + tint.getRgbF()[i] * mix for i in range(3)))
        p.fillPath(rounded, rgba(background, background_alpha))

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        border_color = th['accent'] if dragging else th['card_border']
        border_alpha = min(1.0, alpha + 0.25) if dragging else alpha * (0.75 if self.task['done'] else 1.0)
        p.setPen(QPen(rgba(border_color, border_alpha), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), radius, radius)

        circle = self.circle_rect()
        ink = th['sub'] if self.task['done'] else th['accent']
        p.setPen(QPen(QColor(ink), 2.1 if self.task['done'] else 1.9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(circle)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(rgba(ink, .72 if self.task['done'] else .16))
        p.drawEllipse(circle.adjusted(2.4, 2.4, -2.4, -2.4))

        if self.editor is None:
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.ColorRole.Text, QColor(th['sub'] if self.task['done'] else th['fg']))
            p.save()
            p.translate(self.text_left, round(self._text_origin_y()))
            self.doc.documentLayout().draw(p, context)
            p.restore()
        if self._hover_t > 0.02 and not dragging and self.editor is None:
            p.save()
            p.setOpacity(self._hover_t)
            paint_icon(p, 'close', self.delete_rect().adjusted(4, 4, -4, -4), th['accent'] if self.delete_hover else th['sub'])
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
        if self.press_delete and self.delete_rect().contains(point):
            self.click_timer.stop()
            self.host.delete_task(self.task['id'])
        elif self.press_circle and self.circle_hit_rect().contains(event.position()):
            # Zero-latency completion toggle on the circle target.
            self.click_timer.stop()
            self.host.toggle_task(self.task['id'])
        elif not self.press_delete and not self.delete_rect().contains(point):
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
            f"QPlainTextEdit {{background:{th['hover']};color:{th['fg']};border:none;"
            f"selection-background-color:{SELECTION_BLUE};selection-color:#FFFFFF;padding:0;}}"
        )
        self.editor.setPlainText(self.task['text'])
        self.place_editor()
        self.editor.show()
        self.editor.selectAll()
        self.editor.setFocus()
        self.layout_revision = getattr(self, 'layout_revision', 0) + 1
        self.host.fit_content()
        self.update()

    def on_editor_text_changed(self):
        if self.editor is None:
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
            self.editor.setGeometry(self.text_left, top, text_width, editor_height)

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
