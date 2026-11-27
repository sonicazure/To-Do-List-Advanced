"""Small flat widgets shared by the fixed translation area and its modern paper dialogs."""
from PySide6.QtCore import Qt, QRectF, QEvent, QTimer, QPointF
from PySide6.QtGui import QPainter, QPen, QIcon, QPixmap, QColor
from PySide6.QtWidgets import (QLineEdit, QVBoxLayout, QLabel, QFrame, QWidget, QPushButton,
                               QToolButton, QTableWidget, QLayout)
from .classic_widgets import rgba, native_font, bold_ui_font
from .classic_dialogs import (ClassicDialog, FontFamilyPicker, style, apply_dialog_title,
                              apply_settings_heading, apply_settings_action, settings_scrollbar_style)
from .interaction_motion import spaced, compact_fields, field_height, remove_help_tips
from .classic_metrics import DIALOG_WIDTH


class OutputPath(QLineEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setReadOnly(True)
        self.setAcceptDrops(False)

    def folder_theme(self, theme, action):
        from .icons import paint_icon
        self.folder_action = action
        self.folder_icons = []
        dpr = max(2.0, self.devicePixelRatioF())
        side = round(18 * dpr)
        for color in (theme['sub'], theme['accent']):
            pixmap = QPixmap(side, side)
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHints(QPainter.RenderHint.Antialiasing)
            paint_icon(painter, 'folder', QRectF(1, 1, 16, 16), color, 1.5)
            painter.end()
            self.folder_icons.append(QIcon(pixmap))
        action.setIcon(self.folder_icons[0])
        for button in self.findChildren(QToolButton):
            button.setCursor(Qt.PointingHandCursor)
            button.installEventFilter(self)

    def eventFilter(self, watched, event):
        if isinstance(watched, QToolButton) and hasattr(self, 'folder_icons'):
            if event.type() in (QEvent.Enter, QEvent.Leave):
                self.folder_action.setIcon(self.folder_icons[int(event.type() == QEvent.Enter)])
        return super().eventFilter(watched, event)


class FilledTaskTable(QTableWidget):
    """Two adjustable dividers; the last column always reaches the right edge."""
    def __init__(self, *args):
        super().__init__(*args)
        self._fitting_columns = False
        self._columns_ready = False
        self.horizontalHeader().sectionResized.connect(self.fit_columns)
        self.viewport().installEventFilter(self)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)

    def showEvent(self, event):
        super().showEvent(event)
        self.fit_columns()

    def updateGeometries(self):
        super().updateGeometries()
        self.horizontalScrollBar().setRange(0, 0)
        self.horizontalHeader().setOffset(0)

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self.fit_columns)
        return super().eventFilter(watched, event)

    def fit_columns(self, *_, reset=False):
        if self._fitting_columns or not self.isVisible() or self.columnCount() != 3 or self.viewport().width() < 84:
            return
        self._fitting_columns = True
        try:
            header = self.horizontalHeader()
            minimum = header.minimumSectionSize()
            available = self.viewport().width()
            first, second = self.columnWidth(0), self.columnWidth(1)
            if reset or not self._columns_ready:
                first, second = round(available * .48), round(available * .22)
                self._columns_ready = True
            if first + second > available - minimum:
                changed = _[0] if _ else 0
                if changed == 1:
                    second = max(minimum, available - minimum - first)
                else:
                    first = max(minimum, available - minimum - second)
                if first + second > available - minimum:
                    first = max(minimum, round((available - minimum) * .68))
                    second = available - minimum - first
            self.setColumnWidth(0, first)
            self.setColumnWidth(1, second)
            self.setColumnWidth(2, max(minimum, available - first - second))
            self.updateGeometries()
            self.horizontalScrollBar().setRange(0, 0)
            header.setOffset(0)
        finally:
            self._fitting_columns = False


class AlphaRange(QLineEdit):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setCursor(Qt.IBeamCursor)
        self.setFixedHeight(30)
        self.setStyleSheet('QLineEdit {background:transparent;border:none;padding:2px 5px 4px 5px;}')

    def setReadOnly(self, readonly):
        super().setReadOnly(readonly)
        self.setCursor(Qt.IBeamCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        alpha = min(1, self.host.opacity / 100 + .2)
        painter.fillRect(self.rect(), rgba(self.host.theme['item'], alpha))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(rgba(self.host.theme['accent'] if self.hasFocus() else self.host.theme['border'], alpha), 1))
        painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))
        painter.end()
        super().paintEvent(event)


class FinalFormatPicker(FontFamilyPicker):
    def __init__(self, host):
        super().__init__(populate_fonts=False)
        self.host = host
        self.setMinimumContentsLength(4)
        self.setMinimumWidth(0)
        self.setFixedHeight(30)
        self.setAccessibleName('定稿')

    def paintEvent(self, event):
        painter = QPainter(self)
        t = self.host.theme
        alpha = min(1, self.host.opacity / 100 + .2)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), rgba(t['item'], alpha))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(rgba(t['accent'] if self.hasFocus() else t['border'], alpha), 1))
        painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))
        painter.setFont(self.font())
        painter.setPen(rgba(t['fg'], 1))
        text = self.currentText() if self.currentIndex() >= 0 else '分别设置'
        painter.drawText(self.rect().adjusted(5, 0, -22, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.setPen(QPen(rgba(t['accent'] if self.arrow_hovered() else t['fg'], 1), 1.5))
        x, y = self.width() - 12, self.height() / 2
        painter.drawLine(QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5))
        painter.drawLine(QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5))
        painter.end()


def _table_and_list_style(t):
    accent = QColor(t['accent'])
    sel_bg = f"rgba({accent.red()},{accent.green()},{accent.blue()},38)"
    return f"""
        QWidget#translationAdvanced {{background:transparent;color:{t['fg']};}}
        QLineEdit#translationOutput {{
            background:{t['item']};color:{t['fg']};
            border:1px solid {t['border']};border-radius:6px;padding:3px 6px;
        }}
        QLineEdit#translationOutput:hover {{border-color:{t['accent']};}}
        QToolButton {{border:none;background:transparent;}}
        QTableWidget {{
            background:{t['paper']};color:{t['fg']};
            border:1px solid {t['card_border']};border-radius:7px;
            selection-background-color:{sel_bg};selection-color:{t['fg']};
            outline:0;
        }}
        QTableWidget::item {{
            padding:4px 6px;border-bottom:1px solid {t['hover']};
        }}
        QTableWidget::item:selected {{
            background:{sel_bg};color:{t['fg']};
        }}
        QHeaderView::section {{
            background:{t['header']};color:{t['sub']};
            border:none;border-bottom:1px solid {t['card_border']};
            padding:5px 6px;
        }}
        QPlainTextEdit, QListWidget {{
            background:{t['paper']};color:{t['fg']};
            border:1px solid {t['card_border']};border-radius:7px;
            padding:6px;
            selection-background-color:{sel_bg};selection-color:{t['fg']};
            outline:0;
        }}
        QListWidget::item {{padding:4px 6px;border-radius:4px;}}
        QListWidget::item:selected {{background:{sel_bg};color:{t['fg']};}}
    """


class TranslationSettings(ClassicDialog):
    def __init__(self, host, panel):
        super().__init__(host)
        self.panel = panel
        self.setWindowTitle('翻译')
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(14, 11, 14, 14)
        self.root.setSpacing(8)
        self.heading = QLabel('翻译')
        self.root.addWidget(self.heading)
        self.root.addWidget(panel.advanced)
        panel.advanced.show()
        self._columns_initialized = False
        self.refresh()
        self.close_button.raise_()

    def refresh(self):
        host = self.host
        t = host.theme
        self.setStyleSheet(style(host) + _table_and_list_style(t))
        ui_font = native_font(host.font_family, host.font_size)
        self.setFont(ui_font)
        for widget in self.findChildren(QWidget):
            widget.setFont(ui_font)
        compact_fields(self, host)
        apply_dialog_title(self.heading, host)
        apply_settings_heading(self.panel.task_heading, host)
        width = DIALOG_WIDTH
        inner_width = width - 28 - 20  # dialog margins + settingsCard inner padding
        label_width = self.fontMetrics().horizontalAdvance('保存位置') + 8
        control_width = max(120, inner_width - label_width - 8)
        row_height = spaced(max(28, self.fontMetrics().height() + 10))
        for label in self.panel.settings_labels[:2]:
            label.setFixedWidth(label_width)
        repair_label = self.panel.settings_labels[2]
        for row in self.panel.settings_rows:
            row.setFixedHeight(row_height)
        for control in (self.panel.output, self.panel.language):
            control.setFixedWidth(control_width)
            control.setFixedHeight(max(26, field_height(host) + 2))
        btn_font = native_font(host.font_family, max(8, host.font_size - 1))
        for button in self.panel.advanced.findChildren(QPushButton):
            button.setFont(btn_font)
            apply_settings_action(button, host)
            button.setFixedHeight(max(24, field_height(host)))
        self.panel.key_button.setFixedWidth(self.panel.key_button.fontMetrics().horizontalAdvance('密钥') + 20)
        self.panel.glossary_button.setFixedWidth(self.panel.glossary_button.fontMetrics().horizontalAdvance('打开术语表') + 22)
        repair_label.setWordWrap(True)
        repair_label.setFixedWidth(min(repair_label.fontMetrics().horizontalAdvance(repair_label.text()) + 2,
                                       max(60, inner_width - self.panel.key_button.width() - self.panel.repair.width() - 16)))
        self.panel.settings_rows[2].setFixedHeight(max(row_height, repair_label.heightForWidth(repair_label.width()) + 8))
        self.panel.output.folder_theme(t, self.panel.output_action)
        self.panel.output.setToolTip('')
        if not self.panel.output.hasFocus():
            self.panel.output.setCursorPosition(0)
        self.panel.table.verticalScrollBar().setStyleSheet(settings_scrollbar_style(t))
        self.panel.table.horizontalScrollBar().setStyleSheet(settings_scrollbar_style(t))
        table_font = native_font(host.font_family, max(8, host.font_size - 1))
        header_font = bold_ui_font(max(8, host.font_size - 1))
        self.panel.table.setFont(table_font)
        self.panel.table.viewport().setFont(table_font)
        self.panel.table.horizontalHeader().setFont(header_font)
        self.panel.table.horizontalHeader().viewport().setFont(header_font)
        self.panel.table.verticalHeader().setFont(table_font)
        for i in range(self.panel.table.columnCount()):
            self.panel.table.horizontalHeaderItem(i).setFont(header_font)
        self.panel.advanced.layout().activate()
        body_height = self.panel.advanced.layout().sizeHint().height()
        self.panel.advanced.setFixedHeight(body_height)
        self.setFixedSize(width, 11 + self.heading.height() + 8 + body_height + 14)
        self.root.activate()
        self.panel.table.fit_columns(reset=not self._columns_initialized)
        self._columns_initialized = True
        remove_help_tips(self, except_widget=self.panel.table)

    def sizeHint(self):
        return self.size()

    def detach(self):
        self.panel.close_auxiliary()
        if self.panel.advanced.parentWidget() is self:
            self.root.removeWidget(self.panel.advanced)
            self.panel.advanced.setParent(self.panel)
            self.panel.advanced.hide()
        try:
            self.panel.save_preferences()
        except OSError:
            pass

    def before_close(self):
        self.detach()


class TranslationAuxiliary(ClassicDialog):
    def __init__(self, panel, title, body, width):
        super().__init__(panel.host)
        self.panel = panel
        self.body = body
        owner = panel.host.translation_settings or panel.host
        self.setParent(owner, self.windowFlags())
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(14, 11, 14, 14)
        self.root.setSpacing(10)
        heading = QLabel(title)
        self.root.addWidget(heading)
        self.root.addWidget(body)
        body.show()
        t = panel.host.theme
        self.setStyleSheet(style(panel.host) + _table_and_list_style(t))
        ui_font = native_font(panel.host.font_family, panel.host.font_size)
        sub_font = native_font(panel.host.font_family, max(8, panel.host.font_size - 1))
        self.setFont(ui_font)
        for widget in self.findChildren(QWidget):
            widget.setFont(ui_font)
        compact_fields(self, panel.host)
        apply_dialog_title(heading, panel.host)
        for lbl in body.findChildren(QLabel):
            if lbl.objectName() == 'fieldLabel':
                lbl.setFont(sub_font)
                lbl.setStyleSheet(f"color:{t['sub']};background:transparent;")
            elif lbl.objectName() == 'fieldNote':
                lbl.setFont(sub_font)
                lbl.setStyleSheet(f"color:{t['sub']};background:transparent;")
            elif lbl.objectName() == 'fieldError':
                lbl.setFont(sub_font)
                lbl.setStyleSheet('color:#C34C41;background:transparent;')
        for entry in body.findChildren(QLineEdit):
            entry.setFixedHeight(max(28, field_height(panel.host) + 4))
        for picker in body.findChildren(FontFamilyPicker):
            picker.setFixedHeight(max(28, field_height(panel.host) + 4))
        primary_font = bold_ui_font(panel.host.font_size)
        for button in body.findChildren(QPushButton):
            is_primary = button.objectName() in ('saveProviderKey', 'applyChapters')
            button.setFont(primary_font if is_primary else sub_font)
            apply_settings_action(button, panel.host, primary=is_primary)
            button.setFixedHeight(max(28 if is_primary else 25, field_height(panel.host) + (4 if is_primary else 1)))
            if button.objectName() == 'taskDetailAction':
                button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 22)
            elif button.objectName() == 'modelOptions':
                button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 22)
            elif button.objectName() == 'saveProviderKey':
                button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 28)
        for edit in body.findChildren(QWidget):
            if hasattr(edit, 'verticalScrollBar'):
                edit.verticalScrollBar().setStyleSheet(settings_scrollbar_style(t))
        if body is getattr(panel, 'details_area', None):
            buttons = [button for button in body.findChildren(QPushButton) if button.objectName() == 'taskDetailAction']
            width = max(width, sum(button.width() for button in buttons) + max(0, len(buttons) - 1) * 8 + 32)
        self.setFixedWidth(max(width, DIALOG_WIDTH))
        self.root.setSizeConstraint(QLayout.SetNoConstraint)
        self.refit()
        self.close_button.raise_()
        remove_help_tips(self)

    def detach(self):
        if self.body.parentWidget() is self:
            self.root.removeWidget(self.body)
            self.body.setParent(self.panel)
            self.body.hide()

    def fitted_height(self, exclude=None):
        if self.body is getattr(self.panel, 'key_area', None):
            margins = self.root.contentsMargins()
            layout = self.body.layout()
            inner = layout.contentsMargins()
            available = self.width() - margins.left() - margins.right() - inner.left() - inner.right()
            rows = []
            spaces = 0
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                if item.spacerItem() is not None:
                    spaces += item.spacerItem().sizeHint().height()
                if widget is None or widget is exclude or widget.isHidden():
                    continue
                hint = widget.heightForWidth(available) if widget.hasHeightForWidth() else widget.sizeHint().height()
                rows.append(max(widget.minimumHeight(), min(widget.maximumHeight(), hint)))
            body_height = sum(rows) + spaces + max(0, len(rows) - 1) * layout.spacing() + inner.top() + inner.bottom()
            heading = self.root.itemAt(0).widget().sizeHint().height()
            return margins.top() + heading + self.root.spacing() + body_height + margins.bottom()
        self.body.layout().invalidate()
        self.body.layout().activate()
        self.body.updateGeometry()
        self.root.invalidate()
        self.root.activate()
        return self.root.totalHeightForWidth(self.width()) if self.root.hasHeightForWidth() else self.root.totalSizeHint().height()

    def refit(self):
        height = self.fitted_height()
        self.setFixedHeight(height)
        self.resize(self.width(), height)

    def before_close(self):
        self.detach()
