"""Editorial Paper widgets shared by the translation workspace and its dialogs."""
from pathlib import Path
from PySide6.QtCore import Qt, QRectF, QEvent, QTimer, QPointF, QSize, Signal
from PySide6.QtGui import QPainter, QPen, QIcon, QPixmap, QColor, QFontMetrics
from PySide6.QtWidgets import (QLineEdit, QVBoxLayout, QLabel, QFrame, QWidget, QPushButton,
                               QToolButton, QTableWidget, QListWidget, QListWidgetItem,
                               QStyledItemDelegate, QAbstractItemView, QAbstractButton, QLayout, QStyle)
from .classic_widgets import rgba, native_font, editorial_palette
from .classic_dialogs import (ClassicDialog, FontFamilyPicker, style, apply_dialog_title,
                              apply_settings_heading, apply_settings_action, settings_scrollbar_style)
from .interaction_motion import spaced, compact_fields, field_height, remove_help_tips

EDITORIAL_TRANSLATION_WIDTH = 368
EDITORIAL_KEY_WIDTH = 324


class OutputPath(QLineEdit):
    """Clean editorial path selector showing compact folder name while storing full path."""
    clicked = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setReadOnly(True)
        self.setAcceptDrops(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hovered = False
        self._host = None

    def set_host(self, host):
        self._host = host

    def folder_theme(self, theme, action):
        self.folder_action = action
        action.setVisible(False)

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
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        from .icons import paint_icon
        host = self._host or getattr(self.window(), 'host', None)
        pal = editorial_palette(host.theme_name if host else '亮色')
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(pal['amber'] if (self._hovered or self.hasFocus()) else pal['border']), 1.0))
        p.setBrush(QColor(pal['surface']))
        p.drawRoundedRect(rect, 7.0, 7.0)

        full = self.text().strip()
        label = Path(full).name or full or '选择目录'
        p.setFont(self.font())
        p.setPen(QColor(pal['fg']))
        text_rect = QRectF(10.0, 0.0, max(10.0, self.width() - 36.0), float(self.height()))
        elided = QFontMetrics(self.font()).elidedText(label, Qt.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        icon_color = pal['amber'] if self._hovered else pal['sub']
        paint_icon(p, 'folder', QRectF(self.width() - 24.0, (self.height() - 14.0) / 2.0, 14.0, 14.0), icon_color, 1.4)


class ModelStatusCard(QAbstractButton):
    """Editorial status strip displaying active provider/model and API key state."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self._model_title = 'DeepSeek'
        self._key_saved = False
        self._hovered = False
        self.setFixedHeight(48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName('配置翻译模型与密钥')
        self.setMouseTracking(True)

    def set_status(self, model_title, key_saved):
        self._model_title = model_title
        self._key_saved = bool(key_saved)
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def refresh_metrics(self):
        title_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 2))
        wanted_h = max(48, QFontMetrics(title_font).height() + QFontMetrics(sub_font).height() + 14)
        if self.height() != wanted_h:
            self.setFixedHeight(wanted_h)

    def paintEvent(self, event):
        pal = editorial_palette(self.host.theme_name)
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(pal['amber'] if self._hovered else pal['border']), 1.0))
        p.setBrush(QColor(pal['surface']))
        p.drawRoundedRect(rect, 8.0, 8.0)

        # Status dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal['ok'] if self._key_saved else pal['amber']))
        p.drawEllipse(QRectF(12.0, (self.height() - 7.0) / 2.0, 7.0, 7.0))

        title_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 2))
        title_h = max(18.0, float(QFontMetrics(title_font).height()))
        sub_h = max(15.0, float(QFontMetrics(sub_font).height()))
        gap = 2.0
        top_y = max(5.0, (self.height() - (title_h + gap + sub_h)) / 2.0)

        action_text = '配置密钥'
        p.setFont(sub_font)
        action_w = QFontMetrics(sub_font).horizontalAdvance(action_text) + 22
        text_w = max(40.0, self.width() - 28.0 - action_w - 10.0)

        p.setFont(title_font)
        p.setPen(QColor(pal['fg']))
        elided_title = QFontMetrics(title_font).elidedText(self._model_title, Qt.ElideRight, int(text_w))
        p.drawText(QRectF(26.0, top_y, text_w, title_h), Qt.AlignLeft | Qt.AlignVCenter, elided_title)

        p.setFont(sub_font)
        p.setPen(QColor(pal['sub']))
        sub_text = 'API 密钥已配置' if self._key_saved else '尚未配置密钥，点击设置'
        p.drawText(QRectF(26.0, top_y + title_h + gap, text_w, sub_h), Qt.AlignLeft | Qt.AlignVCenter, sub_text)

        # Right link + chevron
        p.setPen(QColor(pal['amber']))
        p.drawText(QRectF(self.width() - action_w - 6.0, 0.0, action_w - 14.0, float(self.height())),
                   Qt.AlignRight | Qt.AlignVCenter, action_text)
        p.setPen(QPen(QColor(pal['amber']), 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx, cy = self.width() - 12.0, self.height() / 2.0
        p.drawLine(QPointF(cx - 1.5, cy - 3.0), QPointF(cx + 1.5, cy))
        p.drawLine(QPointF(cx + 1.5, cy), QPointF(cx - 1.5, cy + 3.0))


class TaskCardDelegate(QStyledItemDelegate):
    """Modern 2-line editorial task card with status pill and subtle progress bar."""
    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host = host

    def sizeHint(self, option, index):
        title_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 2))
        h = max(64, QFontMetrics(title_font).height() + QFontMetrics(sub_font).height() + 28)
        return QSize(option.rect.width(), h)

    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole) or {}
        pal = editorial_palette(self.host.theme_name)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        card = QRectF(option.rect).adjusted(1.0, 2.0, -1.0, -4.0)
        border_c = pal['amber'] if selected else (pal['sub'] if hovered else pal['border'])
        painter.setPen(QPen(QColor(border_c), 1.2 if selected else 1.0))
        painter.setBrush(QColor(pal['surface']))
        painter.drawRoundedRect(card, 8.0, 8.0)

        title_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 2))

        badge_text = data.get('badge', '')
        status = data.get('status', '')
        painter.setFont(sub_font)
        badge_w = max(46, QFontMetrics(sub_font).horizontalAdvance(badge_text) + 16)
        badge_rect = QRectF(card.right() - badge_w - 10.0, card.top() + 9.0, float(badge_w), 19.0)
        if status == 'running':
            b_bg, b_fg = pal['amber_soft'], pal['amber']
        elif status == 'complete':
            b_bg, b_fg = pal['ok_soft'], pal['ok']
        elif status in ('failed', 'partial', 'blocked'):
            b_bg, b_fg = pal['err_soft'], pal['err']
        else:
            b_bg, b_fg = pal['tint'], pal['sub']
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(b_bg))
        painter.drawRoundedRect(badge_rect, 9.5, 9.5)
        painter.setPen(QColor(b_fg))
        painter.drawText(badge_rect, Qt.AlignCenter, badge_text)

        # Filename
        title_w = max(40.0, badge_rect.left() - card.left() - 20.0)
        painter.setFont(title_font)
        painter.setPen(QColor(pal['fg']))
        title = QFontMetrics(title_font).elidedText(data.get('name', ''), Qt.ElideMiddle, int(title_w))
        painter.drawText(QRectF(card.left() + 12.0, card.top() + 8.0, title_w, 20.0),
                         Qt.AlignLeft | Qt.AlignVCenter, title)

        # Subtitle (scope + stage)
        meta_w = max(40.0, card.width() - 24.0)
        painter.setFont(sub_font)
        painter.setPen(QColor(pal['sub']))
        meta = QFontMetrics(sub_font).elidedText(data.get('meta', ''), Qt.ElideRight, int(meta_w))
        painter.drawText(QRectF(card.left() + 12.0, card.top() + 29.0, meta_w, 16.0),
                         Qt.AlignLeft | Qt.AlignVCenter, meta)

        # Subtle bottom progress bar for active/paused jobs
        progress = data.get('progress')
        if status in ('running', 'queued', 'paused'):
            bar = QRectF(card.left() + 12.0, card.bottom() - 6.5, max(10.0, card.width() - 24.0), 2.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal['soft']))
            painter.drawRoundedRect(bar, 1.25, 1.25)
            if isinstance(progress, (int, float)) and progress > 0:
                fill_w = max(5.0, bar.width() * min(1.0, float(progress)))
                painter.setBrush(QColor(pal['amber'] if status == 'running' else pal['sub']))
                painter.drawRoundedRect(QRectF(bar.left(), bar.top(), fill_w, bar.height()), 1.25, 1.25)
        painter.restore()


class TaskCardList(QListWidget):
    """Editorial card feed replacing the legacy grid table in embedded settings."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setSpacing(0)
        self.setItemDelegate(TaskCardDelegate(host, self))
        self.setStyleSheet('QListWidget {background:transparent;border:none;outline:0;}')
        self.viewport().setAutoFillBackground(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0:
            pal = editorial_palette(self.host.theme_name)
            p = QPainter(self.viewport())
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            p.setFont(native_font(self.host.font_family, max(8, self.host.font_size - 2)))
            p.setPen(QColor(pal['sub']))
            p.drawText(self.viewport().rect(), Qt.AlignCenter, '暂无翻译记录\n拖入左侧看板即可开始')

    def set_tasks(self, cards_data, selected_id=None):
        self.blockSignals(True)
        self.clear()
        target_row = -1
        for i, card in enumerate(cards_data):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, card)
            item.setToolTip(card.get('tooltip', ''))
            self.addItem(item)
            if selected_id and card.get('id') == selected_id:
                target_row = i
        if target_row >= 0:
            self.setCurrentRow(target_row)
        elif self.count() > 0:
            self.setCurrentRow(0)
        self.blockSignals(False)
        self.viewport().update()

    def selectRow(self, row):
        if 0 <= row < self.count():
            self.setCurrentRow(row)


class FilledTaskTable(QTableWidget):
    """Retained for standalone --tasks window compatibility."""
    def __init__(self, *args):
        super().__init__(*args)
        self._fitting_columns = False
        self._columns_ready = False
        self.horizontalHeader().sectionResized.connect(self.fit_columns)
        self.viewport().installEventFilter(self)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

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
        self._hovered = False
        self.setCursor(Qt.IBeamCursor)
        self.setFixedHeight(26)
        self.setStyleSheet('QLineEdit {background:transparent;border:none;padding:1px 6px 1px 6px;}')

    def setReadOnly(self, readonly):
        super().setReadOnly(readonly)
        self.setCursor(Qt.IBeamCursor)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainterPath
        painter = QPainter(self)
        pal = editorial_palette(self.host.theme_name)
        alpha = min(1.0, self.host.opacity / 100 + .2)
        rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 6.0, 6.0)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), rgba(self.host.theme['bg'], max(1 / 255, self.host.opacity / 100)))
        painter.fillPath(path, rgba(pal['surface'], alpha))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        border = pal['amber'] if (self.hasFocus() or self._hovered) else pal['border']
        painter.setPen(QPen(rgba(border, min(1.0, alpha + 0.1) if (self.hasFocus() or self._hovered) else alpha), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.end()
        super().paintEvent(event)


class FinalFormatPicker(FontFamilyPicker):
    def __init__(self, host):
        super().__init__(populate_fonts=False)
        self.host = host
        self._hovered = False
        self.setMinimumContentsLength(4)
        self.setMinimumWidth(0)
        self.setFixedHeight(26)
        self.setAccessibleName('定稿')

    def enterEvent(self, event):
        self._hovered = True
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        super().leaveEvent(event)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainterPath
        painter = QPainter(self)
        pal = editorial_palette(self.host.theme_name)
        alpha = min(1.0, self.host.opacity / 100 + .2)
        rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 6.0, 6.0)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), rgba(self.host.theme['bg'], max(1 / 255, self.host.opacity / 100)))
        painter.fillPath(path, rgba(pal['surface'], alpha))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        active = self.hasFocus() or self._hovered or self.popup_open
        border = pal['amber'] if active else pal['border']
        painter.setPen(QPen(rgba(border, min(1.0, alpha + 0.1) if active else alpha), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setFont(self.font())
        painter.setPen(QColor(pal['fg']))
        text = self.currentText() if self.currentIndex() >= 0 else '分别设置'
        painter.drawText(self.rect().adjusted(7, 0, -22, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        arrow_color = pal['amber'] if (self.arrow_hovered() or self.popup_open) else pal['sub']
        painter.setPen(QPen(QColor(arrow_color), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 12, self.height() / 2.0
        painter.drawLine(QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5))
        painter.drawLine(QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5))
        painter.end()


def _editorial_aux_style(host):
    pal = editorial_palette(host.theme_name)
    return f"""
        QWidget#translationAdvanced {{background:transparent;color:{pal['fg']};}}
        QPlainTextEdit, QListWidget#chapterList {{
            background:{pal['surface']};color:{pal['fg']};
            border:1px solid {pal['border']};border-radius:8px;
            padding:6px;
            selection-background-color:{pal['amber_soft']};selection-color:{pal['fg']};
            outline:0;
        }}
        QListWidget#chapterList::item {{padding:4px 6px;border-radius:4px;}}
        QListWidget#chapterList::item:selected {{background:{pal['amber_soft']};color:{pal['fg']};}}
    """


class TranslationSettings(ClassicDialog):
    """Editorial Paper translation workbench dialog."""
    def __init__(self, host, panel):
        super().__init__(host)
        self.panel = panel
        self.setWindowTitle('文档翻译')
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(20, 14, 20, 16)
        self.root.setSpacing(10)
        self.heading = QLabel('文档翻译')
        self.root.addWidget(self.heading)
        self.root.addWidget(panel.advanced)
        panel.advanced.show()
        self.refresh()
        self.close_button.raise_()

    def refresh(self):
        host = self.host
        pal = editorial_palette(host.theme_name)
        self.setStyleSheet(style(host) + _editorial_aux_style(host))
        form_font = native_font(host.font_family, max(8, host.font_size - 1))
        sub_font = native_font(host.font_family, max(8, host.font_size - 2))
        self.setFont(form_font)
        apply_dialog_title(self.heading, host)

        # Sync live model/key status card
        self.panel.model_card.refresh_metrics()
        self.panel.refresh_model_status_card()
        self.panel.model_card.update()

        for caption in self.panel.editorial_captions:
            apply_settings_heading(caption, host)
        for lbl in self.panel.editorial_switch_labels:
            lbl.setFont(form_font)
            lbl.setStyleSheet(f"color:{pal['fg']};background:transparent;")
        self.panel.repair.update()
        self.panel.cleanup.update()

        self.panel.output.setFont(form_font)
        self.panel.output.setFixedHeight(32)
        self.panel.output.setToolTip(self.panel.output.text())
        self.panel.language.setFont(form_font)
        self.panel.language.setFixedHeight(32)

        apply_settings_heading(self.panel.task_heading, host)
        self.panel.glossary_button.setFont(sub_font)
        self.panel.glossary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.panel.glossary_button.setStyleSheet(
            f"QPushButton {{background:transparent;color:{pal['amber']};border:none;padding:2px 4px;}}"
            f"QPushButton:hover {{color:{pal['fg']};}}"
        )

        self.panel.table.verticalScrollBar().setStyleSheet(settings_scrollbar_style(host.theme_name))
        self.panel.table.viewport().update()

        width = EDITORIAL_TRANSLATION_WIDTH
        self.panel.advanced.layout().activate()
        body_height = self.panel.advanced.layout().sizeHint().height()
        self.panel.advanced.setFixedHeight(body_height)
        self.setFixedSize(width, 14 + self.heading.height() + 10 + body_height + 16)
        self.root.activate()
        remove_help_tips(self, except_widget=self.panel.table)
        # Keep full output path visible on hover
        self.panel.output.setToolTip(self.panel.output.text())
        self.update()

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
    """Editorial Paper auxiliary dialogs (API Key, Task Details, EPUB Chapters)."""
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
        self.root.setContentsMargins(20, 14, 20, 16)
        self.root.setSpacing(10)
        heading = QLabel(title)
        self.root.addWidget(heading)
        self.root.addWidget(body)
        body.show()
        pal = editorial_palette(panel.host.theme_name)
        self.setStyleSheet(style(panel.host) + _editorial_aux_style(panel.host))
        form_font = native_font(panel.host.font_family, max(8, panel.host.font_size - 1))
        sub_font = native_font(panel.host.font_family, max(8, panel.host.font_size - 2))
        self.setFont(form_font)
        for widget in self.findChildren(QWidget):
            widget.setFont(form_font)
        apply_dialog_title(heading, panel.host)
        for lbl in body.findChildren(QLabel):
            if lbl.objectName() in ('fieldLabel', 'fieldNote'):
                lbl.setFont(sub_font)
                lbl.setStyleSheet(f"color:{pal['sub']};background:transparent;")
            elif lbl.objectName() == 'fieldError':
                lbl.setFont(sub_font)
                lbl.setStyleSheet(f"color:{pal['err']};background:transparent;")
        for entry in body.findChildren(QLineEdit):
            entry.setFont(form_font)
            entry.setFixedHeight(34)
        for picker in body.findChildren(FontFamilyPicker):
            picker.setFont(form_font)
            picker.setFixedHeight(34)
        for button in body.findChildren(QPushButton):
            is_primary = button.objectName() in ('saveProviderKey', 'applyChapters')
            is_subtle = button.objectName() == 'modelOptions'
            button.setFont(sub_font if is_subtle else form_font)
            apply_settings_action(button, panel.host, primary=is_primary, subtle=is_subtle)
            if is_primary:
                button.setFixedHeight(34)
                button.setMinimumWidth(max(102, button.fontMetrics().horizontalAdvance(button.text()) + 34))
            elif is_subtle:
                button.setFixedHeight(24)
            else:
                button.setFixedHeight(30)
                if button.objectName() == 'taskDetailAction':
                    button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + 24)
        for edit in body.findChildren(QWidget):
            if hasattr(edit, 'verticalScrollBar'):
                edit.verticalScrollBar().setStyleSheet(settings_scrollbar_style(panel.host.theme_name))
        if body is getattr(panel, 'details_area', None):
            buttons = [button for button in body.findChildren(QPushButton) if button.objectName() == 'taskDetailAction']
            width = max(width, sum(button.width() for button in buttons) + max(0, len(buttons) - 1) * 8 + 44)
        self.setFixedWidth(max(width, EDITORIAL_KEY_WIDTH))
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
                if widget is None:
                    if item.layout() is not None:
                        rows.append(item.layout().sizeHint().height())
                    continue
                if widget is exclude or widget.isHidden():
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
