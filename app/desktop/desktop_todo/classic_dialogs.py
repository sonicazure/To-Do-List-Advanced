"""Editorial Paper dialogs and live settings: Things 3 + physical stationery craft."""
import weakref
from functools import lru_cache
from PySide6.QtCore import (Qt, QTimer, QPoint, QSignalBlocker, QPointF, QRectF, QEvent,
                            QEasingCurve, QSize, QObject)
from shiboken6 import isValid
from PySide6.QtGui import (QFontDatabase, QPainter, QPen, QColor, QPalette, QCursor,
                           QFont, QFontMetrics, QRegion, QPainterPath)
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSlider, QComboBox, QWidget, QListView,
                               QAbstractItemView, QProxyStyle, QStyle, QStyleFactory,
                               QApplication, QFrame, QStyledItemDelegate, QAbstractButton)
from .classic_widgets import native_font, bold_ui_font, editorial_palette, ClassicSwitch, ClassicIcon, rgba
from .classic_metrics import LIST_TOP
from .constants import SIZE_CHOICES, THEMES
from .autostart import get_autostart, set_autostart
from .interaction_motion import spaced, compact_fields, field_height, native_fades
from .motion_engine import SmoothAnimation

EDITORIAL_SETTINGS_WIDTH = 324
EDITORIAL_ADD_WIDTH = 324


@lru_cache(maxsize=1)
def cached_font_families():
    return tuple(QFontDatabase.families())


def apply_dialog_title(label, host):
    pal = editorial_palette(host.theme_name)
    font = bold_ui_font(max(11, host.font_size + 1))
    label.setFont(font)
    label.setFixedHeight(max(26, label.fontMetrics().height() + 4))
    label.setStyleSheet(f"color:{pal['fg']};background:transparent;")


def apply_settings_heading(label, host):
    pal = editorial_palette(host.theme_name)
    font = native_font(host.font_family, max(8, host.font_size - 2))
    label.setFont(font)
    label.setFixedHeight(max(16, label.fontMetrics().height() + 2))
    label.setStyleSheet(f"color:{pal['sub']};background:transparent;")


def apply_settings_action(button, host, primary=False, subtle=False):
    pal = editorial_palette(host.theme_name)
    if primary:
        button.setStyleSheet(f"""
            QPushButton {{
                background:{pal['ink_bg']};color:{pal['ink_fg']};
                border:none;border-radius:7px;padding:5px 16px;
            }}
            QPushButton:hover {{background:{pal['ink_hover']};}}
            QPushButton:pressed {{background:{pal['amber']};color:{pal['ink_fg']};}}
            QPushButton:disabled {{background:{pal['border']};color:{pal['sub']};}}
        """)
    elif subtle:
        button.setStyleSheet(f"""
            QPushButton {{
                background:transparent;color:{pal['sub']};
                border:none;border-radius:5px;padding:2px 4px;text-align:left;
            }}
            QPushButton:hover {{color:{pal['fg']};}}
            QPushButton:checked {{color:{pal['amber']};}}
        """)
    else:
        button.setStyleSheet(f"""
            QPushButton {{
                background:{pal['surface']};color:{pal['fg']};
                border:1px solid {pal['border']};border-radius:7px;padding:4px 10px;
            }}
            QPushButton:hover {{
                background:{pal['tint']};border-color:{pal['amber']};color:{pal['fg']};
            }}
            QPushButton:pressed {{
                background:{pal['soft']};border-color:{pal['amber']};
            }}
            QPushButton:checked {{
                background:{pal['ink_bg']};color:{pal['ink_fg']};border-color:{pal['ink_bg']};
            }}
        """)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)


def settings_scrollbar_style(theme_or_name):
    if isinstance(theme_or_name, str):
        pal = editorial_palette(theme_or_name)
        border, accent = pal['border'], pal['amber']
    else:
        border, accent = theme_or_name['border'], theme_or_name['accent']
    return f'''
        QScrollBar:vertical {{background:transparent;width:6px;margin:2px 1px;}}
        QScrollBar::handle:vertical {{background:{border};min-height:24px;border-radius:3px;}}
        QScrollBar::handle:vertical:hover {{background:{accent};}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:none;}}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
        QScrollBar:horizontal {{background:transparent;height:6px;margin:1px 2px;}}
        QScrollBar::handle:horizontal {{background:{border};min-width:24px;border-radius:3px;}}
        QScrollBar::handle:horizontal:hover {{background:{accent};}}
        QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {{width:0;border:none;}}
        QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {{background:transparent;}}
    '''


def style(host):
    pal = editorial_palette(host.theme_name)
    return f"""
        QDialog {{background:transparent;color:{pal['fg']};border:none;}}
        QFrame#editorialDivider {{background:{pal['soft']};border:none;}}
        QFrame#sizeRuler {{
            background:{pal['tint']};border:1px solid {pal['border']};border-radius:7px;
        }}
        QLabel {{background:transparent;color:{pal['fg']};}}
        QLineEdit {{
            background:{pal['surface']};color:{pal['fg']};
            border:1px solid {pal['border']};border-radius:7px;padding:5px 10px;
            selection-background-color:{pal['amber']};selection-color:#FFFFFF;
        }}
        QLineEdit:focus {{border:1.3px solid {pal['amber']};}}
        QComboBox {{
            background:{pal['surface']};color:{pal['fg']};
            border:1px solid {pal['border']};border-radius:7px;padding:4px 26px 4px 10px;
            selection-background-color:{pal['amber']};selection-color:#FFFFFF;
        }}
        QComboBox:hover {{border-color:{pal['amber']};}}
        QComboBox:focus {{border-color:{pal['amber']};}}
        QComboBox::drop-down {{border:none;width:24px;background:transparent;}}
        QComboBox::down-arrow {{image:none;}}
        QPushButton {{
            background:transparent;color:{pal['fg']};
            border:none;border-radius:6px;padding:3px 6px;
        }}
        QPushButton#rulerSize {{
            background:transparent;color:{pal['sub']};
            border:1px solid transparent;border-radius:5px;padding:0;
        }}
        QPushButton#rulerSize:hover {{color:{pal['fg']};background:rgba(128,128,128,18);}}
        QPushButton#rulerSize:checked {{
            background:{pal['surface']};color:{pal['fg']};
            border:1px solid {pal['border']};
        }}
        QPushButton#amberLink {{
            background:transparent;color:{pal['amber']};
            border:none;padding:2px 4px;
        }}
        QPushButton#amberLink:hover {{color:{pal['fg']};}}
        QSlider {{min-height:22px;background:transparent;}}
        QSlider::groove:horizontal {{height:4px;margin:9px 0;background:{pal['soft']};border-radius:2px;}}
        QSlider::sub-page:horizontal {{height:4px;margin:9px 0;background:{pal['amber']};border-radius:2px;}}
        QSlider::handle:horizontal {{
            width:12px;height:12px;background:#FFFFFF;
            border:2px solid {pal['amber']};margin:-6px 0;border-radius:8px;
        }}
        QSlider::handle:horizontal:hover {{background:{pal['bg']};}}
    """


def place(dialog, host):
    dialog.adjustSize()
    area = host.screen().availableGeometry()
    pos = host.mapToGlobal(QPoint(host.width() - dialog.width(), LIST_TOP))
    dialog.move(max(area.left(), min(pos.x(), area.right() - dialog.width() + 1)),
                max(area.top(), min(pos.y(), area.bottom() - dialog.height() + 1)))


class ClassicDialog(QDialog):
    """Editorial Paper rounded owned window with soft rise fade and draggable top."""
    def __init__(self, host, *, surface_bg=False):
        super().__init__(host)
        self.host = host
        self._surface_bg = surface_bg
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self._drag_origin = None
        self._closing_snapshot_started = False
        self._finished = False
        self._close_result = QDialog.Rejected
        self._open_fade = SmoothAnimation(self)
        self._open_fade.setDuration(140)
        self._open_fade.setEasingCurve(QEasingCurve.Type.OutQuart)
        self._open_fade.valueChanged.connect(self._open_frame)
        self._open_anchor = None
        self._last_open_y = None
        self._last_open_alpha_q = -1
        self._close_fade = SmoothAnimation(self, target=self, prop=b'windowOpacity')
        self._close_fade.setDuration(100)
        self._close_fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._close_fade.finished.connect(lambda: self.finish_close(self._close_result))
        if native_fades():
            self.setWindowOpacity(0.)
        self.close_button = ClassicIcon('close', '关闭', self)
        self.close_button.clicked.connect(self.reject)

    def paintEvent(self, event):
        pal = editorial_palette(self.host.theme_name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.fillPath(path, QColor(pal['surface'] if self._surface_bg else pal['bg']))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(pal['border']), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _open_frame(self, value):
        t = max(0.0, min(1.0, float(value)))
        alpha_q = round(t * 255)
        if alpha_q != self._last_open_alpha_q:
            self._last_open_alpha_q = alpha_q
            self.setWindowOpacity(t)
        if self._open_anchor is not None and self._drag_origin is None:
            new_y = self._open_anchor.y() + round(4 * (1.0 - t))
            if new_y != self._last_open_y:
                self._last_open_y = new_y
                self.move(self._open_anchor.x(), new_y)

    def showEvent(self, event):
        self._closing_snapshot_started = False
        self._finished = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        super().showEvent(event)
        if native_fades():
            self._open_fade.stop()
            self._last_open_y = None
            self._last_open_alpha_q = -1
            self.setWindowOpacity(0.)
            area = self.screen().availableGeometry() if self.screen() else None
            anchor = QPoint(self.pos())
            self._open_anchor = anchor if (area is None or anchor.y() + self.height() + 4 <= area.bottom() + 1) else None
            with QSignalBlocker(self._open_fade):
                self._open_fade.setStartValue(0.)
                self._open_fade.setEndValue(1.)
                self._open_fade.setCurrentTime(0)
            self._open_frame(0.)
            self._open_fade.start()

    def before_close(self):
        pass

    def finish_close(self, result):
        if self._finished:
            return
        self._finished = True
        self._open_fade.stop()
        self._close_fade.stop()
        for picker in self.findChildren(FontFamilyPicker):
            picker.hidePopup(immediate=True)
        self.before_close()
        super().done(result)

    def close_immediately(self):
        self.finish_close(QDialog.Rejected)

    def done(self, result):
        if self._finished:
            return
        if native_fades() and self.isVisible() and not getattr(self.host, '_closing', False):
            if self._closing_snapshot_started:
                return
            self._closing_snapshot_started = True
            self._close_result = result
            for picker in self.findChildren(FontFamilyPicker):
                picker.hidePopup(immediate=True)
            self._open_fade.stop()
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._close_fade.setStartValue(self.windowOpacity())
            self._close_fade.setEndValue(0.)
            self._close_fade.start()
        else:
            self.finish_close(result)

    def closeEvent(self, event):
        event.ignore()
        self.done(QDialog.Rejected)

    @property
    def theme(self):
        return self.host.theme

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.close_button.move(self.width() - 36, 13)
        self.close_button.raise_()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 44:
            self._drag_origin = event.globalPosition().toPoint() - self.pos()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_origin is not None:
            self.move(event.globalPosition().toPoint() - self._drag_origin)
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_origin = None
        super().mouseReleaseEvent(event)

    def apply_fonts(self):
        font = native_font(self.host.font_family, self.host.font_size, self.host.font_bold)
        self.setFont(font)
        for widget in self.findChildren(QWidget):
            widget.setFont(font)


class _CircleGlyph(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setFixedSize(18, 24)

    def paintEvent(self, event):
        pal = editorial_palette(self.host.theme_name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1.5, (self.height() - 15.0) / 2.0, 15.0, 15.0)
        p.setPen(QPen(QColor(pal['amber']), 1.8))
        p.setBrush(rgba(pal['amber'], 0.14))
        p.drawEllipse(r)


class ClassicAddDialog(ClassicDialog):
    """Things-3-inspired floating paper quick-add card: zero header chrome."""
    def __init__(self, host):
        super().__init__(host, surface_bg=True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.host = host
        self.setWindowTitle('新建待办')
        self.setFixedWidth(EDITORIAL_ADD_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 0, 26, 4)
        input_row.setSpacing(10)
        self.circle = _CircleGlyph(host)
        input_row.addWidget(self.circle, 0, Qt.AlignVCenter)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText('写下新的待办事项…')
        self.entry.returnPressed.connect(self.accept)
        input_row.addWidget(self.entry, 1)
        layout.addLayout(input_row)
        layout.addSpacing(8)

        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        divider = QFrame()
        divider.setObjectName('editorialDivider')
        divider.setFixedHeight(1)
        layout.addWidget(divider)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)
        self.hint = QLabel('Enter 添加  Esc 取消')
        footer.addWidget(self.hint)
        footer.addStretch()
        self.submit_button = QPushButton('添加')
        self.submit_button.clicked.connect(self.accept)
        footer.addWidget(self.submit_button)
        layout.addLayout(footer)

        self.refresh()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.entry.setFocus()

    def refresh(self):
        pal = editorial_palette(self.host.theme_name)
        self.setStyleSheet(style(self.host))
        entry_font = native_font(self.host.font_family, max(10, self.host.font_size))
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 2))
        btn_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        self.entry.setFont(entry_font)
        self.entry.setStyleSheet(
            f"QLineEdit {{background:transparent;color:{pal['fg']};border:none;padding:2px 0;"
            f"selection-background-color:{pal['amber']};selection-color:#FFFFFF;}}"
        )
        self.entry.setFixedHeight(max(28, QFontMetrics(entry_font).height() + 8))
        self.hint.setFont(sub_font)
        self.hint.setStyleSheet(f"color:{pal['sub']};background:transparent;")
        self.submit_button.setFont(btn_font)
        apply_settings_action(self.submit_button, self.host, primary=True)
        self.submit_button.setFixedHeight(28)
        self.submit_button.setMinimumWidth(62)
        self.error.setFont(sub_font)
        self.error.setStyleSheet(f"color:{pal['err']};background:transparent;")
        self.circle.update()
        self.update()
        self.adjustSize()

    def accept(self):
        if self._closing_snapshot_started:
            return
        text = self.entry.text().rstrip()
        if not text.strip():
            self.reject()
            return
        try:
            tid = self.host.store.save(text)
        except (OSError, ValueError) as error:
            self.error.setText(str(error))
            self.error.show()
            self.adjustSize()
            return
        self.host.auto_slots()
        self.host.rebuild()
        super().accept()
        next(card for card in self.host.cards if card.task['id'] == tid).flash_created()


class DropdownStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ComboBox_Popup:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def _resolve_theme_host(widget):
    """兼容嵌套在对话框(window.host)与直接嵌套在主窗(ClassicWindow本身)的下拉控件主题解析。"""
    if widget is None:
        return None
    direct = getattr(widget, 'host', None)
    if direct is not None and hasattr(direct, 'theme_name'):
        return direct
    win = widget.window()
    if win is not None:
        if hasattr(win, 'theme_name'):
            return win
        win_host = getattr(win, 'host', None)
        if win_host is not None and hasattr(win_host, 'theme_name'):
            return win_host
    return None


class SpacedDropdownDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._elide_cache = {}
        self._fm_key = None
        self._fm = None

    def paint(self, painter, option, index):
        picker = self.parent()
        host = _resolve_theme_host(picker)
        pal = editorial_palette(host.theme_name if host else '亮色')
        selected = bool(option.state & QStyle.State_Selected)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setClipRect(option.rect)
        painter.fillRect(option.rect, QColor(pal['surface']))
        if selected:
            pill = QRectF(option.rect).adjusted(4, 1.5, -4, -1.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal['tint']))
            painter.drawRoundedRect(pill, 5, 5)
        painter.setFont(option.font)
        painter.setPen(QColor(pal['fg']))
        rect = option.rect.adjusted(10, 0, -10, 0)
        raw = str(index.data() or '')
        font_key = option.font.toString()
        if font_key != self._fm_key:
            self._fm = QFontMetrics(option.font)
            self._fm_key = font_key
            self._elide_cache.clear()
        elide_key = (raw, rect.width())
        text = self._elide_cache.get(elide_key)
        if text is None:
            text = self._fm.elidedText(raw, Qt.ElideRight, max(0, rect.width()))
            if len(self._elide_cache) > 512:
                self._elide_cache.clear()
            self._elide_cache[elide_key] = text
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()

    def sizeHint(self, option, index):
        picker = self.parent()
        host = _resolve_theme_host(picker)
        picker_font = picker.font() if picker is not None else option.font
        key = (picker_font.toString(), host.font_size if host else 0)
        cached_h = getattr(self, '_cached_row_h', None)
        if cached_h is None or getattr(self, '_cached_row_key', None) != key:
            baseline = picker_font if picker_font.pointSize() > 0 else (native_font(host.font_family, max(8, host.font_size - 1)) if host else option.font)
            cached_h = spaced(QFontMetrics(baseline).height() + 4)
            self._cached_row_h = cached_h
            self._cached_row_key = key
        return QSize(option.rect.width() or picker.width(), cached_h)


class PopupDismissFilter(QObject):
    def __init__(self, picker):
        super().__init__(picker)
        self.picker = weakref.ref(picker)

    def eventFilter(self, watched, event):
        picker = self.picker()
        if picker is None or not isValid(picker) or not picker.popup_open:
            return False
        return picker.popup_input(watched, event)


class DropdownFrame(QFrame):
    def __init__(self, *args):
        super().__init__(*args)
        self.border_color = QColor('#DED9CE')

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.border_color, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))


class FontFamilyPicker(QComboBox):
    """Commit only user choices; long names never enlarge the popup window."""
    def __init__(self, parent=None, *, populate_fonts=True):
        super().__init__(parent)
        self.dropdown_style = DropdownStyle(QStyleFactory.create('Fusion'))
        self.dropdown_style.setParent(self)
        self.setStyle(self.dropdown_style)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._arrow_hover = False
        self.popup_open = False
        self.arrow_timer = QTimer(self)
        self.arrow_timer.setInterval(40)
        self.arrow_timer.timeout.connect(self.update_popup_feedback)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        self.setMaxVisibleItems(8)
        self.setAccessibleName('字体')
        if populate_fonts:
            for family in cached_font_families():
                self.addItem(family, family)
                self.setItemData(self.count() - 1, family, Qt.ItemDataRole.ToolTipRole)
        owner = parent.window() if parent is not None else self
        self.dropdown = DropdownFrame(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._popup_style_key = None
        self._transient_bound_owner = None
        self._popup_view = QListView(self.dropdown)
        self._popup_view.setFrameShape(QFrame.NoFrame)
        self._popup_view.setUniformItemSizes(True)
        self._popup_view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._popup_view.setModel(self.model())
        self._popup_view.setModelColumn(self.modelColumn())
        self._popup_view.setSelectionMode(QAbstractItemView.SingleSelection)
        self._popup_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._popup_view.setAutoScroll(False)
        self._popup_view.setMouseTracking(True)
        self._popup_view.setItemDelegate(SpacedDropdownDelegate(self))
        self._popup_view.setTextElideMode(Qt.ElideRight)
        self._popup_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._popup_view.viewport().setCursor(Qt.ArrowCursor)
        self._popup_view.viewport().setMouseTracking(True)
        self._popup_view.viewport().setAttribute(Qt.WA_Hover)
        self._popup_view.viewport().installEventFilter(self)
        self._popup_view.verticalScrollBar().setCursor(Qt.ArrowCursor)
        self._list_viewport = self.popup_view.viewport()
        self.dropdown.setProperty('settingsPopup', True)
        layout = QVBoxLayout(self.dropdown)
        layout.setContentsMargins(1, 3, 1, 3)
        layout.setSpacing(0)
        layout.addWidget(self.popup_view)
        self.popup_view.window().installEventFilter(self)
        self.popup_view.installEventFilter(self)
        self.popup_view.clicked.connect(self.commit_index)
        self._popup_closing = False
        self._popup_progress = 0.
        self._popup_above = False
        self._popup_anchor = None
        self._last_popup_y = None
        self._last_popup_alpha_q = -1
        self.dismiss_filter = PopupDismissFilter(self)
        self.popup_fade = SmoothAnimation(self)
        self.popup_fade.valueChanged.connect(self.set_popup_progress)
        self.popup_fade.finished.connect(self.popup_fade_finished)

    @property
    def popup_view(self):
        return self._popup_view

    def setModel(self, model):
        super().setModel(model)
        if hasattr(self, '_popup_view'):
            self._popup_view.setModel(model)

    def setModelColumn(self, column):
        super().setModelColumn(column)
        if hasattr(self, '_popup_view'):
            self._popup_view.setModelColumn(column)

    def showPopup(self):
        if self.window().layout() is not None:
            self.window().layout().activate()
        if self.popup_open:
            self.hidePopup()
            return
        self.popup_fade.stop()
        owner = self.window()
        if self.dropdown.parentWidget() is not owner:
            self.dropdown.hide()
            self.dropdown.destroy()
            self.dropdown.setParent(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
            self._transient_bound_owner = None
        if self.popup_view.parentWidget() is not self.dropdown or self.popup_view.isWindow():
            self.popup_view.setParent(self.dropdown, Qt.Widget)
            self.dropdown.layout().addWidget(self.popup_view)
            self.popup_view.show()
        if self._transient_bound_owner is not owner:
            owner.winId()
            self.dropdown.winId()
            if self.dropdown.windowHandle() is not None and owner.windowHandle() is not None:
                self.dropdown.windowHandle().setTransientParent(owner.windowHandle())
            self._transient_bound_owner = owner
            QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
            QApplication.setEffectEnabled(Qt.UIEffect.UI_FadeMenu, False)
            self._list_viewport = self.popup_view.viewport()
            self._list_viewport.setMouseTracking(True)
            self._list_viewport.setAttribute(Qt.WA_Hover)
            self._list_viewport.installEventFilter(self)
        popup = self.dropdown
        host = _resolve_theme_host(self)
        theme_name = host.theme_name if host else '亮色'
        font_str = self.font().toString()
        style_key = (theme_name, font_str, self.width())
        if style_key != self._popup_style_key:
            self.popup_view.setFixedWidth(max(1, self.width() - 2))
            popup.setCursor(Qt.CursorShape.ArrowCursor)
            palette = popup.palette()
            pal = editorial_palette(theme_name)
            popup.border_color = QColor(pal['border'])
            color = QColor(pal['surface'])
            palette.setColor(QPalette.ColorRole.Window, color)
            palette.setColor(QPalette.ColorRole.Base, color)
            for widget in (popup, self.popup_view, self.popup_view.viewport()):
                widget.setPalette(palette)
                widget.setAutoFillBackground(True)
            self.popup_view.setFont(self.font())
            self.popup_view.viewport().setFont(self.font())
            self.popup_view.verticalScrollBar().setStyleSheet(settings_scrollbar_style(theme_name))
            self._popup_style_key = style_key
        continuing = popup.isVisible() and self._popup_closing
        self._popup_closing = False
        self.popup_open = True
        self._last_popup_y = None
        self._last_popup_alpha_q = -1
        self.prepare_popup()
        popup.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.set_popup_progress(self._popup_progress if continuing else 0.)
        popup.show()
        popup.raise_()
        self.popup_view.setFocus(Qt.PopupFocusReason)
        self.animate_popup(True)
        QApplication.instance().installEventFilter(self.dismiss_filter)
        self.update()

    def prepare_popup(self):
        area = self.screen().availableGeometry()
        origin = self.mapToGlobal(QPoint(0, self.height() + 3))
        row_h = max(20, self.popup_view.sizeHintForRow(0)) if self.count() > 0 else 28
        visible_rows = min(8, self.count())
        height = min(row_h * visible_rows + 8, area.height())
        popup_y = origin.y()
        if popup_y + height > area.bottom() + 1:
            popup_y = max(area.top(), self.mapToGlobal(QPoint()).y() - height - 3)
        self._popup_above = popup_y < origin.y()
        self.dropdown.setFixedSize(self.width(), height)
        self.dropdown.layout().activate()
        anchor_x = max(area.left(), min(origin.x(), area.right() - self.width() + 1))
        self._popup_anchor = QPoint(anchor_x, popup_y)
        self.dropdown.move(anchor_x, popup_y)
        self.sync_selection()
        self.set_popup_progress(self._popup_progress)

    def set_popup_progress(self, value):
        self._popup_progress = max(0., min(1., float(value)))
        popup = self.dropdown
        # 彻底摒弃每帧 Win32 SetWindowRgn (setMask)，改用零纹理重建开销的淡入 + 轻量微滑
        if self._popup_anchor is not None:
            shift = round(5 * (1.0 - self._popup_progress))
            new_y = self._popup_anchor.y() + (shift if self._popup_above else -shift)
            if new_y != self._last_popup_y:
                self._last_popup_y = new_y
                popup.move(self._popup_anchor.x(), new_y)
        if native_fades():
            alpha_q = round(self._popup_progress * 255)
            if alpha_q != self._last_popup_alpha_q:
                self._last_popup_alpha_q = alpha_q
                popup.setWindowOpacity(self._popup_progress)
        else:
            popup.setWindowOpacity(1.)

    def animate_popup(self, opening):
        start = self._popup_progress
        self.popup_fade.stop()
        target = 1. if opening else 0.
        distance = abs(target - start)
        with QSignalBlocker(self.popup_fade):
            self.popup_fade.setDuration(max(1, round((150 if opening else 110) * distance)))
            self.popup_fade.setEasingCurve(QEasingCurve.Type.OutQuart if opening else QEasingCurve.Type.InCubic)
            self.popup_fade.setStartValue(start)
            self.popup_fade.setEndValue(target)
            self.popup_fade.setCurrentTime(0)
        self.set_popup_progress(start)
        self.popup_fade.start()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            was_open = self.popup_open
            self.setFocus(Qt.MouseFocusReason)
            if was_open:
                self.hidePopup()
            else:
                self.showPopup()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_F4) or (event.key() == Qt.Key_Down and event.modifiers() & Qt.AltModifier):
            if self.popup_open:
                self.hidePopup()
            else:
                self.showPopup()
            event.accept()
            return
        super().keyPressEvent(event)

    def commit_index(self, index):
        if index.isValid() and self.popup_open:
            self.hidePopup()
            self.setCurrentIndex(index.row())
            self.activated.emit(index.row())

    def popup_fade_finished(self):
        if self._popup_closing and not self.popup_open:
            self._popup_closing = False
            self.dropdown.hide()

    def popup_input(self, watched, event):
        if self.popup_open:
            if event.type() == QEvent.MouseButtonPress and isinstance(watched, QWidget):
                inside = (watched is self or watched is self.dropdown or self.dropdown.isAncestorOf(watched))
                if not inside:
                    self.hidePopup()
            if event.type() == QEvent.ApplicationDeactivate:
                self.hidePopup()
            if (event.type() == QEvent.KeyPress and isinstance(watched, QWidget) and
                    (watched is self.dropdown or self.dropdown.isAncestorOf(watched))):
                if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                    self.commit_index(self.popup_view.currentIndex())
                    return True
                if event.key() == Qt.Key_Escape:
                    self.hidePopup()
                    self.setFocus()
                    return True
        return False

    def eventFilter(self, watched, event):
        kind = event.type()
        pointer_events = (QEvent.MouseMove, QEvent.Enter, QEvent.HoverEnter, QEvent.HoverMove)
        if kind not in (*pointer_events, QEvent.Leave, QEvent.Show, QEvent.Hide):
            return False
        if not hasattr(self, 'dropdown'):
            return False
        if watched is self._list_viewport:
            if kind in pointer_events:
                point = event.position().toPoint() if hasattr(event, 'position') else watched.mapFromGlobal(QCursor.pos())
                index = self.popup_view.indexAt(point)
                inside = watched.rect().contains(point) and index.isValid()
                if inside:
                    self.popup_view.setCurrentIndex(index)
                watched.setCursor(Qt.CursorShape.PointingHandCursor if inside else Qt.CursorShape.ArrowCursor)
            elif event.type() == QEvent.Type.Leave:
                watched.setCursor(Qt.CursorShape.ArrowCursor)
        if watched is self.dropdown:
            if event.type() == QEvent.Type.Hide:
                QApplication.instance().removeEventFilter(self.dismiss_filter)
                self.popup_fade.stop()
                self._popup_closing = False
                self._popup_progress = 0.
                self.popup_open = False
                self.arrow_timer.stop()
                self.update()
        return False

    def hidePopup(self, immediate=False):
        if not hasattr(self, 'dropdown'):
            return
        if hasattr(self, 'dismiss_filter'):
            QApplication.instance().removeEventFilter(self.dismiss_filter)
        self.popup_open = False
        self.arrow_timer.stop()
        self.popup_view.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if immediate or not self.dropdown.isVisible():
            self.popup_fade.stop()
            self._popup_closing = False
            self.dropdown.hide()
            if immediate and self.dropdown.parentWidget() is not self:
                self.dropdown.setParent(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        elif not self._popup_closing:
            self._popup_closing = True
            self.dropdown.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.animate_popup(False)
        self.update()

    def hideEvent(self, event):
        self.hidePopup(immediate=True)
        super().hideEvent(event)

    def sync_selection(self):
        index = self.model().index(self.currentIndex(), self.modelColumn())
        self.popup_view.setCurrentIndex(index)
        self.popup_view.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def wheelEvent(self, event):
        event.ignore()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def mouseMoveEvent(self, event):
        hover = event.position().x() >= self.width() - 22
        if hover != self._arrow_hover:
            self._arrow_hover = hover
            self.update()
        super().mouseMoveEvent(event)

    def update_popup_feedback(self):
        viewport = self.popup_view.viewport()
        point = viewport.mapFromGlobal(QCursor.pos())
        over_item = viewport.rect().contains(point) and self.popup_view.indexAt(point).isValid()
        viewport.setCursor(Qt.CursorShape.PointingHandCursor if over_item else Qt.CursorShape.ArrowCursor)
        self.update()

    def arrow_hovered(self):
        point = self.mapFromGlobal(QCursor.pos())
        return self.rect().contains(point) and point.x() >= self.width() - 22

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        host = _resolve_theme_host(self)
        pal = editorial_palette(host.theme_name if host else '亮色')
        color = pal['amber'] if self.arrow_hovered() else pal['sub']
        painter.setPen(QPen(QColor(color), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 13, self.height() / 2
        painter.drawLine(QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5))
        painter.drawLine(QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5))


class EditorialSlider(QSlider):
    """Sub-pixel antialiased horizontal slider: crisp circular handle, zero edge clipping at any DPI."""
    _PAD = 9.5
    _GROOVE_H = 3.6
    _HANDLE_R = 7.1

    def __init__(self, host, orientation=Qt.Orientation.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.host = host
        self._hovered = False
        self._dragging = False
        self.setFixedHeight(22)
        self.setMouseTracking(True)

    def sizeHint(self):
        s = super().sizeHint()
        return QSize(max(84, s.width()), 22)

    def minimumSizeHint(self):
        return QSize(36, 22)

    def _ratio(self):
        span = self.maximum() - self.minimum()
        if span <= 0:
            return 0.0
        return max(0.0, min(1.0, (self.value() - self.minimum()) / float(span)))

    def _handle_x(self):
        avail = max(1.0, self.width() - 2.0 * self._PAD)
        return self._PAD + avail * self._ratio()

    def _value_at_x(self, x):
        avail = max(1.0, self.width() - 2.0 * self._PAD)
        t = max(0.0, min(1.0, (float(x) - self._PAD) / avail))
        return round(self.minimum() + t * (self.maximum() - self.minimum()))

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.setSliderDown(True)
            self.setValue(self._value_at_x(event.position().x()))
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self.setValue(self._value_at_x(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setSliderDown(False)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        pal = editorial_palette(self.host.theme_name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cy = self.height() / 2.0
        left = self._PAD
        right = max(left + 1.0, self.width() - self._PAD)
        cx = self._handle_x()
        gh = self._GROOVE_H
        gr = gh / 2.0

        # Background groove
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal['soft']))
        p.drawRoundedRect(QRectF(left, cy - gr, right - left, gh), gr, gr)

        # Active amber fill
        if cx > left + 0.5:
            p.setBrush(QColor(pal['amber']))
            p.drawRoundedRect(QRectF(left, cy - gr, cx - left, gh), gr, gr)

        # Crisp circular handle
        r = self._HANDLE_R + (0.35 if (self._hovered or self._dragging) else 0.0)
        fill = pal['surface'] if (self._hovered and self.host.theme_name == '亮色') else '#FFFFFF'
        p.setPen(QPen(QColor(pal['amber']), 1.9 if (self._hovered or self._dragging) else 1.8))
        p.setBrush(QColor(fill))
        p.drawEllipse(QPointF(cx, cy), r, r)


class ThemeThumbnailCard(QAbstractButton):
    """Visual miniature paper swatch for intuitive Light / Dark theme selection."""
    def __init__(self, host, theme_name, title):
        super().__init__()
        self.host = host
        self.theme_key = theme_name
        self.title = title
        self._hovered = False
        self.setCheckable(True)
        self.setFixedHeight(70)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setMouseTracking(True)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        pal = editorial_palette(self.host.theme_name)
        is_light = (self.theme_key == '亮色')
        c_bg = '#FAF8F3' if is_light else '#23262B'
        c_card = '#FFFFFF' if is_light else '#2E333A'
        c_line = '#DDD7CB' if is_light else '#434A54'
        c_text = '#2B2925' if is_light else '#E2DFD7'
        active = self.isChecked()

        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        border_c = pal['amber'] if active else (pal['sub'] if self._hovered else pal['border'])
        p.setPen(QPen(QColor(border_c), 1.6 if active else 1.0))
        p.setBrush(QColor(c_bg))
        p.drawRoundedRect(rect, 8.0, 8.0)

        # Mini paper card preview bars
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c_card))
        p.drawRoundedRect(QRectF(10, 10, self.width() - 20, 14), 3, 3)
        p.drawRoundedRect(QRectF(10, 28, max(20, self.width() - 36), 11), 3, 3)
        p.setBrush(QColor(pal['amber']))
        p.drawEllipse(QRectF(14, 14, 6, 6))
        p.setBrush(QColor(c_line))
        p.drawRoundedRect(QRectF(24, 15, max(12, self.width() - 46), 4), 2, 2)
        p.drawRoundedRect(QRectF(14, 31.5, max(12, self.width() - 54), 4), 2, 2)

        # Caption + active indicator dot
        p.setFont(native_font(self.host.font_family, max(8, self.host.font_size - 2)))
        p.setPen(QColor(c_text))
        p.drawText(QRectF(10, 45, self.width() - 26, 20), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        if active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal['amber']))
            p.drawEllipse(QRectF(self.width() - 18, 51.5, 7, 7))


class ClassicSettings(ClassicDialog):
    """Editorial Paper preferences: visual theme swatches, Apple-Books-style ruler, open rows."""
    def __init__(self, host):
        super().__init__(host)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.host = host
        self.setWindowTitle('偏好设置')
        self.setFixedWidth(EDITORIAL_SETTINGS_WIDTH)

        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 14, 20, 16)
        self.body.setSpacing(10)

        self.title_label = QLabel('偏好设置')
        self.body.addWidget(self.title_label)

        # 1. Visual Theme Swatches
        self.theme_caption = QLabel('主题纸面')
        self.body.addWidget(self.theme_caption)
        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(12)
        self.theme_buttons = {}
        for key, label in (('亮色', '亮色纸面'), ('暗色', '暗色石板')):
            card = ThemeThumbnailCard(host, key, label)
            card.clicked.connect(lambda checked=False, value=key: self.setting('theme_name', value))
            theme_row.addWidget(card, 1)
            self.theme_buttons[key] = card
        self.body.addLayout(theme_row)

        # 2. Opacity full-width slim slider
        op_head = QHBoxLayout()
        op_head.setContentsMargins(0, 4, 0, 0)
        self.op_label = QLabel('窗口透明度')
        self.percent = QLabel(f'{host.opacity}%')
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        op_head.addWidget(self.op_label)
        op_head.addStretch()
        op_head.addWidget(self.percent)
        self.body.addLayout(op_head)

        self.opacity = EditorialSlider(host, Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(host.opacity)
        self.opacity.valueChanged.connect(self.change_opacity)
        self.body.addWidget(self.opacity)

        self._add_divider()

        # 3. Typography section
        self.type_caption = QLabel('正文排印')
        self.body.addWidget(self.type_caption)

        self.font_picker = FontFamilyPicker(self)
        self.font_picker.setMinimumContentsLength(1)
        self.font_picker.activated.connect(lambda index: self.setting('font_family', self.font_picker.itemData(index)))
        self.body.addWidget(self.font_picker)

        ruler_row = QHBoxLayout()
        ruler_row.setContentsMargins(0, 0, 0, 0)
        ruler_row.setSpacing(8)
        size_track = QFrame()
        size_track.setObjectName('sizeRuler')
        size_box = QHBoxLayout(size_track)
        size_box.setContentsMargins(3, 3, 3, 3)
        size_box.setSpacing(2)
        self.size_buttons = {}
        for size in SIZE_CHOICES:
            button = QPushButton(str(size))
            button.setObjectName('rulerSize')
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, value=size: self.setting('font_size', value))
            self.size_buttons[size] = button
            size_box.addWidget(button, 1)
        ruler_row.addWidget(size_track, 1)

        self.bold = QPushButton('加粗')
        self.bold.setCheckable(True)
        self.bold.setAutoDefault(False)
        self.bold.setAccessibleName('加粗')
        self.bold.clicked.connect(lambda checked: self.setting('font_bold', checked))
        ruler_row.addWidget(self.bold)
        self.body.addLayout(ruler_row)

        self._add_divider()

        # 4. Open behavior switches
        self.switch_labels = []
        self.topmost = self._switch_row('窗口置顶', host.topmost, lambda value: self.setting('topmost', value))
        self.autostart = self._switch_row('开机自启', False if host.testing else get_autostart(), self.change_autostart)

        self._add_divider()

        # 5. Clean dual footer actions (no redundant labels!)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(10)
        self.clear = QPushButton('清除已完成')
        self.clear.clicked.connect(self.clear_done)
        self.clear_timer = QTimer(self)
        self.clear_timer.setSingleShot(True)
        self.clear_timer.timeout.connect(lambda: self.clear.setText('清除已完成'))
        self.data = QPushButton('数据文件夹 ↗')
        self.data.clicked.connect(host.open_data_directory)
        footer.addWidget(self.clear, 1)
        footer.addWidget(self.data, 1)
        self.body.addLayout(footer)

        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        self.body.addWidget(self.error)
        self.refresh()

    def _add_divider(self):
        line = QFrame()
        line.setObjectName('editorialDivider')
        line.setFixedHeight(1)
        self.body.addSpacing(2)
        self.body.addWidget(line)
        self.body.addSpacing(2)

    def _switch_row(self, title, initial, callback):
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 2)
        lbl = QLabel(title)
        self.switch_labels.append(lbl)
        row.addWidget(lbl)
        row.addStretch()
        switch = ClassicSwitch(self.host)
        switch.setAccessibleName(title)
        switch.setChecked(initial)
        switch.clicked.connect(callback)
        row.addWidget(switch)
        self.body.addLayout(row)
        return switch

    def refresh(self):
        host = self.host
        pal = editorial_palette(host.theme_name)
        self.setStyleSheet(style(host))
        ui_font = native_font(host.font_family, max(8, host.font_size - 1))
        sub_font = native_font(host.font_family, max(8, host.font_size - 2))
        self.setFont(ui_font)

        apply_dialog_title(self.title_label, host)
        for cap in (self.theme_caption, self.type_caption):
            apply_settings_heading(cap, host)
        self.op_label.setFont(ui_font)
        self.op_label.setStyleSheet(f"color:{pal['fg']};background:transparent;")
        self.percent.setFont(ui_font)
        self.percent.setStyleSheet(f"color:{pal['sub']};background:transparent;")

        for name, card in self.theme_buttons.items():
            card.setChecked(name == host.theme_name)
            card.update()

        self.font_picker.setFont(ui_font)
        self.font_picker.setFixedHeight(max(30, field_height(host) + 4))
        with QSignalBlocker(self.font_picker):
            index = self.font_picker.findData(host.font_family)
            if index < 0:
                self.font_picker.addItem(host.font_family, host.font_family)
                index = self.font_picker.count() - 1
            self.font_picker.setCurrentIndex(index)
            self.font_picker.setToolTip(host.font_family)

        ruler_btn_h = max(24, QFontMetrics(ui_font).height() + 4)
        for size, button in self.size_buttons.items():
            button.setChecked(size == host.font_size)
            button.setFont(ui_font)
            button.setFixedHeight(ruler_btn_h)

        self.bold.setChecked(host.font_bold)
        self.bold.setFont(ui_font)
        apply_settings_action(self.bold, host)
        self.bold.setFixedHeight(ruler_btn_h + 8)
        self.bold.setFixedWidth(max(58, self.bold.fontMetrics().horizontalAdvance('加粗') + 26))

        for lbl in self.switch_labels:
            lbl.setFont(ui_font)
            lbl.setStyleSheet(f"color:{pal['fg']};background:transparent;")
        self.topmost.setChecked(host.topmost)
        self.topmost.update()
        self.autostart.update()

        for button in (self.clear, self.data):
            button.setFont(sub_font)
            apply_settings_action(button, host)
            button.setFixedHeight(30)

        for control in [self.opacity, self.font_picker, self.bold, self.topmost, self.autostart,
                        self.clear, self.data, *self.size_buttons.values()]:
            control.setCursor(Qt.CursorShape.PointingHandCursor)

        self.error.setFont(sub_font)
        self.error.setStyleSheet(f"color:{pal['err']};background:transparent;")
        self.update()
        self.resize(self.minimumSizeHint())
        self.adjustSize()

    def setting(self, name, value):
        if not self.host.set_setting(name, value):
            self.error.setText('设置保存失败，已保留原设置。')
            self.error.show()
        self.refresh()

    def change_opacity(self, value):
        self.host.opacity = value
        self.percent.setText(f'{value}%')
        self.host.update_alpha_surfaces()
        self.host.save_timer.start(200)

    def change_autostart(self, value):
        if not self.host.testing and not set_autostart(value):
            self.autostart.setChecked(not value)
            self.error.setText('开机自启设置失败，请重试。')
            self.error.show()

    def clear_done(self):
        if self.clear_timer.isActive():
            self.clear_timer.stop()
            self.host.change(self.host.store.clear_done, '已清除已完成事项')
            self.host.auto_slots()
            self.host.rebuild()
            self.clear.setText('清除已完成')
        else:
            self.clear.setText('再点一次确认')
            self.clear_timer.start(3000)
