"""Modern warm-paper dialogs and live settings, with native-DPI HD rendering."""
import weakref
from functools import lru_cache
from PySide6.QtCore import (Qt, QTimer, QPoint, QSignalBlocker, QPointF, QRectF, QEvent,
                            QPropertyAnimation, QEasingCurve, QSize, QObject, QVariantAnimation)
from shiboken6 import isValid
from PySide6.QtGui import (QFontDatabase, QPainter, QPen, QColor, QPalette, QCursor,
                           QFont, QFontMetrics, QRegion, QPainterPath)
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSlider, QComboBox, QWidget, QListView,
                               QAbstractItemView, QProxyStyle, QStyle, QStyleFactory,
                               QApplication, QFrame, QStyledItemDelegate)
from .classic_widgets import native_font, bold_ui_font, ClassicSwitch, ClassicIcon, rgba
from .classic_metrics import LIST_TOP, DIALOG_WIDTH
from .constants import SIZE_CHOICES, THEMES
from .autostart import get_autostart, set_autostart
from .interaction_motion import spaced, compact_fields, field_height, native_fades


@lru_cache(maxsize=1)
def cached_font_families():
    return tuple(QFontDatabase.families())


def apply_dialog_title(label, host):
    font = bold_ui_font(host.font_size + 1)
    label.setFont(font)
    label.setFixedHeight(max(24, label.fontMetrics().height() + 2))
    label.setStyleSheet(f"color:{host.theme['header_fg']};background:transparent;")


def apply_settings_heading(label, host):
    font = bold_ui_font(max(8, host.font_size - 1))
    label.setFont(font)
    label.setFixedHeight(max(18, label.fontMetrics().height() + 2))
    label.setStyleSheet(f"color:{host.theme['sub']};background:transparent;")


def apply_settings_action(button, host, primary=False):
    t = host.theme
    if primary:
        accent_hover = QColor(t['accent']).lighter(108).name()
        accent_press = QColor(t['accent']).darker(108).name()
        button.setStyleSheet(f"""
            QPushButton {{
                background:{t['accent']};color:{t['on_accent']};
                border:none;border-radius:6px;padding:5px 14px;
            }}
            QPushButton:hover {{background:{accent_hover};}}
            QPushButton:pressed {{background:{accent_press};}}
            QPushButton:disabled {{background:{t['border']};color:{t['sub']};}}
        """)
    else:
        button.setStyleSheet(f"""
            QPushButton {{
                background:{t['item']};color:{t['fg']};
                border:1px solid {t['border']};border-radius:5px;padding:3px 10px;
            }}
            QPushButton:hover {{
                background:{t['hover']};border-color:{t['accent']};color:{t['fg']};
            }}
            QPushButton:pressed {{
                background:{t['border']};border-color:{t['accent']};
            }}
            QPushButton:checked {{
                background:{t['hover']};border-color:{t['accent']};color:{t['accent']};
            }}
        """)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)


def settings_scrollbar_style(theme):
    return f'''
        QScrollBar:vertical {{background:transparent;width:8px;margin:2px 1px;}}
        QScrollBar::handle:vertical {{background:{theme['border']};min-height:24px;border-radius:3px;}}
        QScrollBar::handle:vertical:hover {{background:{theme['accent']};}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:none;}}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
        QScrollBar:horizontal {{background:transparent;height:8px;margin:1px 2px;}}
        QScrollBar::handle:horizontal {{background:{theme['border']};min-width:24px;border-radius:3px;}}
        QScrollBar::handle:horizontal:hover {{background:{theme['accent']};}}
        QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {{width:0;border:none;}}
        QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {{background:transparent;}}
    '''


def style(host):
    t = host.theme
    accent_c = QColor(t['accent'])
    sel_bg = f"rgba({accent_c.red()},{accent_c.green()},{accent_c.blue()},42)"
    divider_c = QColor(t['card_border'])
    soft_div = f"rgba({divider_c.red()},{divider_c.green()},{divider_c.blue()},165)"
    return f"""
        QDialog {{background:transparent;color:{t['fg']};border:none;}}
        QFrame#settingsCard {{
            background:{t['paper']};border:1px solid {t['card_border']};border-radius:8px;
        }}
        QFrame#rowDivider {{background:{soft_div};border:none;}}
        QFrame#sectionDivider {{background:{soft_div};border:none;}}
        QFrame#segmentedTrack {{
            background:{t['hover']};border:1px solid {t['card_border']};border-radius:6px;
        }}
        QLabel {{background:transparent;color:{t['fg']};}}
        QLineEdit {{
            background:{t['paper']};color:{t['fg']};
            border:1px solid {t['border']};border-radius:6px;padding:4px 8px;
            selection-background-color:{t['accent']};selection-color:{t['on_accent']};
        }}
        QLineEdit:focus {{border-color:{t['accent']};}}
        QComboBox {{
            background:{t['item']};color:{t['fg']};
            border:1px solid {t['border']};border-radius:6px;padding:3px 24px 3px 8px;
            selection-background-color:{t['accent']};selection-color:{t['on_accent']};
        }}
        QComboBox:hover {{border-color:{t['accent']};}}
        QComboBox:focus {{border-color:{t['accent']};}}
        QComboBox::drop-down {{border:none;width:22px;background:transparent;}}
        QComboBox::down-arrow {{image:none;}}
        QComboBox QAbstractItemView {{
            background:{t['paper']};color:{t['fg']};
            selection-background-color:{sel_bg};selection-color:{t['fg']};
        }}
        QPushButton {{
            background:transparent;color:{t['fg']};
            border:none;border-radius:4px;padding:3px 6px;
        }}
        QPushButton:hover {{background:{t['border']};}}
        QPushButton:checked {{background:{t['accent']};color:{t['on_accent']};}}
        QPushButton#segButton {{
            background:transparent;color:{t['sub']};
            border:none;border-radius:4px;padding:2px 6px;
        }}
        QPushButton#segButton:hover {{color:{t['fg']};background:rgba(128,128,128,22);}}
        QPushButton#segButton:checked {{
            background:{t['accent']};color:{t['on_accent']};
        }}
        QScrollBar:vertical {{background:transparent;width:8px;margin:2px 1px;}}
        QScrollBar::handle:vertical {{background:{t['border']};min-height:24px;border-radius:3px;}}
        QScrollBar::handle:vertical:hover {{background:{t['accent']};}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:none;}}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
        QSlider::groove:horizontal {{height:4px;background:{t['border']};border-radius:2px;}}
        QSlider::sub-page:horizontal {{background:{t['accent']};border-radius:2px;}}
        QSlider::handle:horizontal {{
            width:14px;height:14px;background:#FFFFFF;
            border:2px solid {t['accent']};margin:-6px 0;border-radius:7px;
        }}
        QSlider::handle:horizontal:hover {{background:{t['paper']};}}
    """


def place(dialog, host):
    dialog.adjustSize()
    area = host.screen().availableGeometry()
    pos = host.mapToGlobal(QPoint(host.width() - dialog.width(), LIST_TOP))
    dialog.move(max(area.left(), min(pos.x(), area.right() - dialog.width() + 1)),
                max(area.top(), min(pos.y(), area.bottom() - dialog.height() + 1)))


class ClassicDialog(QDialog):
    """Rounded warm-paper owned window with soft rise fade and draggable header."""
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self._drag_origin = None
        self._closing_snapshot_started = False
        self._finished = False
        self._close_result = QDialog.Rejected
        self._open_fade = QVariantAnimation(self)
        self._open_fade.setDuration(150)
        self._open_fade.setEasingCurve(QEasingCurve.OutCubic)
        self._open_fade.valueChanged.connect(self._open_frame)
        self._open_anchor = None
        self._close_fade = QPropertyAnimation(self, b'windowOpacity', self)
        self._close_fade.setDuration(110)
        self._close_fade.setEasingCurve(QEasingCurve.InCubic)
        self._close_fade.finished.connect(lambda: self.finish_close(self._close_result))
        if native_fades():
            self.setWindowOpacity(0.)
        self.close_button = ClassicIcon('close', '关闭', self)
        self.close_button.clicked.connect(self.reject)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 9.0, 9.0)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.fillPath(path, QColor(self.theme['bg']))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(self.theme['border']), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _open_frame(self, value):
        t = float(value)
        self.setWindowOpacity(t)
        if self._open_anchor is not None and self._drag_origin is None:
            offset = round(4 * (1.0 - t))
            self.move(self._open_anchor.x(), self._open_anchor.y() + offset)

    def showEvent(self, event):
        self._closing_snapshot_started = False
        self._finished = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        super().showEvent(event)
        if native_fades():
            self._open_fade.stop()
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
        self.close_button.move(self.width() - 34, 10)
        self.close_button.raise_()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 40:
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


class ClassicAddDialog(ClassicDialog):
    def __init__(self, host):
        super().__init__(host)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.host = host
        self.setWindowTitle('新建待办')
        self.setFont(native_font(host.font_family, host.font_size))
        self.setStyleSheet(style(host))
        self.setFixedWidth(DIALOG_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 12)
        layout.setSpacing(8)
        self.heading = heading = QLabel('新建待办')
        layout.addWidget(heading)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText('写下待办事项…')
        self.entry.setFont(native_font(host.font_family, host.font_size + 1))
        self.entry.returnPressed.connect(self.accept)
        layout.addWidget(self.entry)
        self.hint = hint = QLabel('回车添加 · Esc 取消')
        hint.setStyleSheet(f"color:{host.theme['sub']};")
        layout.addWidget(hint)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        self.refresh()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.entry.setFocus()

    def refresh(self):
        self.setStyleSheet(style(self.host))
        self.apply_fonts()
        apply_dialog_title(self.heading, self.host)
        self.entry.setFixedHeight(max(30, field_height(self.host) + 6))
        self.hint.setStyleSheet(f"color:{self.host.theme['sub']};background:transparent;")
        self.hint.setFont(native_font(self.host.font_family, max(8, self.host.font_size - 2)))
        self.hint.setFixedHeight(self.hint.fontMetrics().height() + 4)
        self.error.setStyleSheet('color:#C34C41;background:transparent;')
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


class SpacedDropdownDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        picker = self.parent()
        host = getattr(picker.window(), 'host', None)
        theme = host.theme if host else THEMES['亮色']
        selected = bool(option.state & QStyle.State_Selected)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setClipRect(option.rect)
        painter.fillRect(option.rect, QColor(theme['paper']))
        if selected:
            pill = QRectF(option.rect).adjusted(3, 1.5, -3, -1.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(rgba(theme['accent'], 0.22))
            painter.drawRoundedRect(pill, 4, 4)
        painter.setFont(option.font)
        painter.setPen(QColor(theme['fg']))
        rect = option.rect.adjusted(9, 0, -9, 0)
        text = QFontMetrics(option.font).elidedText(str(index.data() or ''), Qt.ElideRight, max(0, rect.width()))
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        picker = self.parent()
        host = getattr(picker.window(), 'host', None)
        baseline = native_font(host.font_family, host.font_size) if host else picker.font()
        return QSize(hint.width(), spaced(QFontMetrics(baseline).height() + 3))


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
    """Paint a crisp border around the popup list."""
    def __init__(self, *args):
        super().__init__(*args)
        self.border_color = QColor(THEMES['亮色']['border'])

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.border_color, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))


class FontFamilyPicker(QComboBox):
    """Commit only user choices; long names never enlarge the popup window."""
    def __init__(self, *, populate_fonts=True):
        super().__init__()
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
        self.dropdown = DropdownFrame(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._popup_view = QListView(self.dropdown)
        self._popup_view.setFrameShape(QFrame.NoFrame)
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
        layout.setContentsMargins(1, 2, 1, 2)
        layout.setSpacing(0)
        layout.addWidget(self.popup_view)
        self.popup_view.window().installEventFilter(self)
        self.popup_view.installEventFilter(self)
        self.popup_view.clicked.connect(self.commit_index)
        self._popup_closing = False
        self._popup_progress = 0.
        self._popup_above = False
        self.dismiss_filter = PopupDismissFilter(self)
        self.popup_fade = QVariantAnimation(self)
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
        if self.popup_view.parentWidget() is not self.dropdown or self.popup_view.isWindow():
            self.popup_view.setParent(self.dropdown, Qt.Widget)
            self.dropdown.layout().addWidget(self.popup_view)
            self.popup_view.show()
        owner.winId()
        self.dropdown.winId()
        self.dropdown.windowHandle().setTransientParent(owner.windowHandle())
        self._list_viewport = self.popup_view.viewport()
        self._list_viewport.setMouseTracking(True)
        self._list_viewport.setAttribute(Qt.WA_Hover)
        self._list_viewport.installEventFilter(self)
        QApplication.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
        QApplication.setEffectEnabled(Qt.UIEffect.UI_FadeMenu, False)
        self.popup_view.setFixedWidth(max(1, self.width() - 2))
        popup = self.dropdown
        popup.setCursor(Qt.CursorShape.ArrowCursor)
        palette = popup.palette()
        host = getattr(self.window(), 'host', None)
        theme = host.theme if host else THEMES['亮色']
        popup.border_color = QColor(theme['border'])
        color = QColor(theme['paper'])
        palette.setColor(QPalette.ColorRole.Window, color)
        palette.setColor(QPalette.ColorRole.Base, color)
        for widget in (popup, self.popup_view, self.popup_view.viewport()):
            widget.setPalette(palette)
            widget.setAutoFillBackground(True)
        self.popup_view.setFont(self.font())
        self.popup_view.viewport().setFont(self.font())
        self.popup_view.verticalScrollBar().setStyleSheet(settings_scrollbar_style(theme))
        continuing = popup.isVisible() and self._popup_closing
        self._popup_closing = False
        self.popup_open = True
        self.prepare_popup()
        popup.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.set_popup_progress(self._popup_progress if continuing else 0.)
        popup.show()
        popup.raise_()
        self.popup_view.setFocus(Qt.PopupFocusReason)
        self.prepare_popup()
        QTimer.singleShot(0, lambda: self.prepare_popup() if isValid(self) and self.popup_open else None)
        self.animate_popup(True)
        QApplication.instance().installEventFilter(self.dismiss_filter)
        self.update()

    def prepare_popup(self):
        area = self.screen().availableGeometry()
        origin = self.mapToGlobal(QPoint(0, self.height() + 2))
        self.popup_view.doItemsLayout()
        height = min(sum(max(1, self.popup_view.sizeHintForRow(i)) for i in range(min(8, self.count()))) + 6, area.height())
        popup_y = origin.y()
        if popup_y + height > area.bottom() + 1:
            popup_y = max(area.top(), self.mapToGlobal(QPoint()).y() - height - 2)
        self._popup_above = popup_y < origin.y()
        self.dropdown.setFixedSize(self.width(), height)
        self.dropdown.layout().activate()
        self.dropdown.move(max(area.left(), min(origin.x(), area.right() - self.width() + 1)), popup_y)
        self.sync_selection()
        self.set_popup_progress(self._popup_progress)

    def set_popup_progress(self, value):
        self._popup_progress = max(0., min(1., float(value)))
        popup = self.dropdown
        height = max(1, round(popup.height() * self._popup_progress))
        if self._popup_progress >= 1.:
            popup.clearMask()
        else:
            top = popup.height() - height if self._popup_above else 0
            popup.setMask(QRegion(0, top, popup.width(), height))
        if native_fades():
            popup.setWindowOpacity(self._popup_progress)
        else:
            popup.setWindowOpacity(1.)

    def animate_popup(self, opening):
        start = self._popup_progress
        self.popup_fade.stop()
        target = 1. if opening else 0.
        distance = abs(target - start)
        with QSignalBlocker(self.popup_fade):
            self.popup_fade.setDuration(max(1, round((180 if opening else 140) * distance)))
            self.popup_fade.setEasingCurve(QEasingCurve.OutCubic if opening else QEasingCurve.InCubic)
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
            if event.type() == QEvent.Type.Show:
                self.prepare_popup()
            elif event.type() == QEvent.Type.Hide:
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
        self.popup_view.doItemsLayout()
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
        host = getattr(self.window(), 'host', None)
        theme = host.theme if host else THEMES['亮色']
        color = theme['accent'] if self.arrow_hovered() else theme['sub']
        painter.setPen(QPen(QColor(color), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 12, self.height() / 2
        painter.drawLine(QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5))
        painter.drawLine(QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5))


class ClassicSettings(ClassicDialog):
    def __init__(self, host):
        super().__init__(host)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.host = host
        self.setWindowTitle('设置')
        self.setFixedWidth(DIALOG_WIDTH)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 11, 14, 14)
        self.body.setSpacing(8)
        self.title_label = QLabel('设置')
        self.body.addWidget(self.title_label)
        self.rows = []
        self.groups = []
        self.labels = []
        self._card_layout = None
        self.theme_buttons = {}
        self.size_buttons = {}
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()

        self.group('外观')
        row = self.row('透明度')
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(host.opacity)
        self.percent = QLabel(f'{host.opacity}%')
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setMinimumWidth(36)
        row.addWidget(self.opacity, 1)
        row.addWidget(self.percent)
        self.opacity.valueChanged.connect(self.change_opacity)

        row = self.row('主题')
        row.addStretch()
        theme_track = QFrame()
        theme_track.setObjectName('segmentedTrack')
        theme_box = QHBoxLayout(theme_track)
        theme_box.setContentsMargins(2, 2, 2, 2)
        theme_box.setSpacing(2)
        for name in reversed(THEMES):
            button = QPushButton(name)
            button.setObjectName('segButton')
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, value=name: self.setting('theme_name', value))
            theme_box.addWidget(button)
            self.theme_buttons[name] = button
        row.addWidget(theme_track)

        row = self.row('字体')
        self.font_picker = FontFamilyPicker()
        self.font_picker.setMinimumContentsLength(1)
        self.font_picker.activated.connect(lambda index: self.setting('font_family', self.font_picker.itemData(index)))
        row.addWidget(self.font_picker, 1)

        row = self.row('字号')
        size_track = QFrame()
        size_track.setObjectName('segmentedTrack')
        size_box = QHBoxLayout(size_track)
        size_box.setContentsMargins(2, 2, 2, 2)
        size_box.setSpacing(2)
        for size in SIZE_CHOICES:
            button = QPushButton(str(size))
            button.setObjectName('segButton')
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, value=size: self.setting('font_size', value))
            self.size_buttons[size] = button
            size_box.addWidget(button, 1)
        row.addWidget(size_track, 1)

        self.bold = self.switch('加粗', host.font_bold, lambda value: self.setting('font_bold', value))

        self.group('高级')
        self.topmost = self.switch('始终置顶', host.topmost, lambda value: self.setting('topmost', value))
        self.autostart = self.switch('开机自启', False if host.testing else get_autostart(), self.change_autostart)

        row = self.row('清理')
        row.addStretch()
        self.clear = QPushButton('清除已完成事项')
        self.clear.setAutoDefault(False)
        self.clear.clicked.connect(self.clear_done)
        row.addWidget(self.clear)
        self.clear_timer = QTimer(self)
        self.clear_timer.setSingleShot(True)
        self.clear_timer.timeout.connect(lambda: self.clear.setText('清除已完成事项'))

        row = self.row('数据目录')
        row.addStretch()
        self.data = QPushButton('打开数据文件夹')
        self.data.setAutoDefault(False)
        self.data.clicked.connect(host.open_data_directory)
        row.addWidget(self.data)
        self.body.addWidget(self.error)
        self.refresh()

    def group(self, title):
        label = QLabel(title)
        if self.groups:
            self.body.addSpacing(2)
        label.setContentsMargins(2, 0, 0, 0)
        self.body.addWidget(label)
        self.groups.append(label)
        card = QFrame()
        card.setObjectName('settingsCard')
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(10, 4, 10, 4)
        card_layout.setSpacing(0)
        self.body.addWidget(card)
        self._card_layout = card_layout

    def row(self, text):
        if self._card_layout.count() > 0:
            divider = QFrame()
            divider.setObjectName('rowDivider')
            divider.setFixedHeight(1)
            self._card_layout.addWidget(divider)
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(8)
        self.rows.append(container)
        label = QLabel(text)
        row.addWidget(label)
        self.labels.append(label)
        controls = QWidget()
        controls_layout = QHBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(6)
        row.addWidget(controls, 1)
        self._card_layout.addWidget(container)
        return controls_layout

    def switch(self, title, initial, callback):
        row = self.row(title)
        row.addStretch()
        switch = ClassicSwitch(self.host)
        switch.setAccessibleName(title)
        switch.setChecked(initial)
        switch.clicked.connect(callback)
        row.addWidget(switch)
        return switch

    def refresh(self):
        host = self.host
        self.setStyleSheet(style(host))
        ui_font = native_font(host.font_family, host.font_size)
        self.setFont(ui_font)
        for widget in self.findChildren(QWidget):
            widget.setFont(ui_font)
        compact_fields(self, host)
        apply_dialog_title(self.title_label, host)
        self.percent.setFont(native_font(host.font_family, max(8, host.font_size - 1)))
        self.percent.setStyleSheet(f"color:{host.theme['sub']};background:transparent;")
        with QSignalBlocker(self.font_picker):
            index = self.font_picker.findData(host.font_family)
            if index < 0:
                self.font_picker.addItem(host.font_family, host.font_family)
                index = self.font_picker.count() - 1
            self.font_picker.setCurrentIndex(index)
            self.font_picker.setToolTip(host.font_family)
        label_w = self.fontMetrics().horizontalAdvance('开机自启') + 4
        for label in self.labels:
            label.setFixedWidth(label_w)
        for label in self.groups:
            apply_settings_heading(label, host)
        seg_h = max(22, field_height(host) - 2)
        seg_regular = native_font(host.font_family, max(8, host.font_size - 1))
        seg_bold = bold_ui_font(max(8, host.font_size - 1))
        for name, button in self.theme_buttons.items():
            active = (name == host.theme_name)
            button.setChecked(active)
            button.setFont(seg_bold if active else seg_regular)
            button.setFixedHeight(seg_h)
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(name) + 18)
        for size, button in self.size_buttons.items():
            active = (size == host.font_size)
            button.setChecked(active)
            button.setFont(seg_bold if active else seg_regular)
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance('14') + 6)
            button.setFixedHeight(seg_h)
        self.bold.setChecked(host.font_bold)
        self.topmost.setChecked(host.topmost)
        for button in (self.clear, self.data):
            button.setFont(native_font(host.font_family, max(8, host.font_size - 1)))
            apply_settings_action(button, host)
            button.setFixedHeight(max(24, field_height(host)))
        for control in [self.opacity, self.font_picker, self.bold, self.topmost, self.autostart,
                        self.clear, self.data, *self.theme_buttons.values(), *self.size_buttons.values()]:
            control.setCursor(Qt.CursorShape.PointingHandCursor)
        self.error.setStyleSheet('color:#C34C41;background:transparent;')
        row_height = spaced(max(28, self.fontMetrics().height() + 10))
        for row in self.rows:
            row.setFixedHeight(row_height)
            layout = row.layout()
            for i in range(layout.count()):
                item = layout.itemAt(i)
                target = item.widget() or item.layout()
                if target is not None:
                    layout.setAlignment(target, Qt.AlignVCenter)
        for widget in self.findChildren(QWidget):
            if isinstance(widget, ClassicSwitch):
                widget.parentWidget().layout().setAlignment(widget, Qt.AlignVCenter)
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
        self.host.update_surfaces()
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
            self.clear.setText('清除已完成事项')
        else:
            self.clear.setText('再点一次确认清除')
            self.clear_timer.start(3000)
