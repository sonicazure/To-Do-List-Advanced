"""Original Desktop Sticky appearance, with native-DPI text and per-pixel alpha."""
import re
import sys
from datetime import datetime,timedelta
from itertools import accumulate, islice, repeat
from pathlib import Path
from PySide6.QtCore import (Qt, QPoint, QPointF, QRectF, QTimer, QUrl, QEvent, QLockFile, Signal,
                           QPropertyAnimation, QEasingCurve,QVariantAnimation,QAbstractAnimation)
from PySide6.QtGui import (QPainter, QColor, QPen, QFontDatabase, QFontMetrics,
                          QShortcut, QKeySequence, QDesktopServices, QIcon, QGuiApplication, QCursor,QRegion)
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton, QHBoxLayout,
                              QMessageBox, QScrollArea, QFrame, QGraphicsOpacityEffect)
from .constants import THEMES, SIZE_CHOICES
from .model import atomic_json, read_json, DataError
from .classic_store import ClassicStore
from .classic_drag import CardDrag
from .classic_data import prepare_classic_data
from .classic_widgets import (ClassicCard, ClassicIcon, AlphaNotice, native_font, rgba, text_button_style,
                              classic_title_font,classic_title_left)
from .classic_dialogs import ClassicAddDialog, ClassicSettings, place, cached_font_families
from .qt_guard import QtDesktopGuard
from .picture_board import PictureBoard
from .workspace_tabs import WorkspaceTabs,RAIL_WIDTH
from .workspace_motion import WorkspaceMotion
from .classic_metrics import (HEADER_HEIGHT, TITLE_SIZE, CARD_PADDING_Y, CARD_GAP,
    LIST_TOP, CHROME_HEIGHT, COLLAPSED_HEIGHT, MIN_HEIGHT, SIDE_MARGIN, MIN_WIDTH,BOTTOM_MARGIN,FOOTER_HEIGHT,
    TRANSLATION_HEADER_HEIGHT,TRANSLATION_PANEL_HEIGHT,TODO_SCROLLBAR_WIDTH)


class ClassicWindow(QWidget):
    closed = Signal()
    VERSION = '2.1.0'

    def __init__(self, directory, testing=False):
        super().__init__()
        self.testing = testing
        self.store = ClassicStore(directory)
        self.config_path = Path(directory) / 'config.json'
        self.config = read_json(self.config_path) if self.config_path.exists() else {}
        if not isinstance(self.config, dict):
            raise DataError('设置格式无效，原文件未修改。')
        self.theme_name = self.config.get('theme', '亮色')
        if self.theme_name not in THEMES:
            self.theme_name = '亮色'
        requested = self.config.get('font_family', 'Microsoft YaHei UI')
        if requested == '微软雅黑':
            requested = 'Microsoft YaHei'
        families = cached_font_families()
        self.font_family = requested if requested in families else next((f for f in ('Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI Variable Text', 'Segoe UI') if f in families), QApplication.font().family())
        self.font_size = self.config.get('font_size', 11)
        if self.font_size not in SIZE_CHOICES:
            self.font_size = 11
        self.font_bold = bool(self.config.get('font_bold', False))
        self.opacity = min(100, max(0, int(self.config.get('chrome_opacity', 100))))
        self.topmost = bool(self.config.get('topmost', False))
        self.slots = max(3, min(20, int(self.config.get('list_slots', max(3, len(self.store.tasks))))))
        self.translation_expanded = bool(self.config.get('translation_expanded', True))
        self.active_workspace=self.config.get('active_workspace','images')
        if self.active_workspace not in ('images','translator'):self.active_workspace='images'
        self.manual_height = max(0, int(self.config.get('manual_height', 0)))
        if 'todo_manual_height' in self.config:
            # Migrate the two old preferences from the last visible window.
            # A header-only geometry must not replace the full window height.
            if not self.translation_expanded:
                self.manual_height=max(0,int(self.config['todo_manual_height']))
            geometry=self.config.get('classic_hd_geometry',[])
            if isinstance(geometry,list) and len(geometry)==4 and int(geometry[3])>COLLAPSED_HEIGHT:
                self.manual_height=int(geometry[3])
        elif 'manual_height' not in self.config and self.slots > max(3, len(self.store.tasks)):
            geometry = self.config.get('classic_hd_geometry', [])
            if len(geometry) == 4:
                self.manual_height = max(0, int(geometry[3]))
        self.collapsed = False
        self.editing = None
        self.dragging_task = False
        self.card_drag = CardDrag(self)
        self.guard = None
        self.cards = []
        self.removing_cards = {}
        self._deletion_order = []
        self.settings = None
        self.add_dialog = None
        self.translation_panel = None
        self.translation_settings = None
        self._translation_reveal=float(self.translation_expanded)
        self.translation_animation=QVariantAnimation(self)
        self.translation_animation.setDuration(240)
        self.translation_animation.setEasingCurve(QEasingCurve.OutQuart)
        self.translation_animation.valueChanged.connect(self.set_translation_reveal)
        self.translation_animation.finished.connect(self.finish_translation_reveal)
        if self.translation_expanded and not self.config.get('embedded_translation_version'):
            self.manual_height = max(self.manual_height, 700)
        self._ready = False
        self._fitting = False
        self._resize_origin = None
        self._drag_origin = None
        self._grip_hover = False
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle('To-Do List')
        self.setMinimumSize(MIN_WIDTH+RAIL_WIDTH, COLLAPSED_HEIGHT)
        self.setMouseTracking(True)
        from product_paths import RESOURCES
        icon = RESOURCES/'app.ico'
        self.setWindowIcon(QIcon(str(icon)))
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save_config)
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.setTimerType(Qt.PreciseTimer)
        self.notice_timer.timeout.connect(self.fade_notice_out)
        self.buttons = {}
        for name, label, callback in [('translate', '翻译文档', self.open_translation_settings), ('plus', '新建待办', self.open_add), ('settings', '设置', self.open_settings), ('close', '关闭', self.close)]:
            button = ClassicIcon(name, label, self)
            button.setToolTip(label if name == 'translate' else '')
            button.clicked.connect(callback)
            self.buttons[name] = button
        self.translation_eye = ClassicIcon('eye','隐藏翻译区域',self)
        self.translation_eye.setToolTip('')
        self.translation_eye.clicked.connect(self.open_translation)
        self.body = QWidget(self)
        self.todo_scroll = QScrollArea(self.body)
        self.todo_scroll.setFrameShape(QFrame.NoFrame)
        self.todo_scroll.setWidgetResizable(True)
        self.todo_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Keep the same card width when vertical overflow starts or ends.
        self.todo_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        todo_bar=self.todo_scroll.verticalScrollBar()
        todo_bar.setEnabled(False)
        todo_bar.rangeChanged.connect(lambda minimum,maximum:todo_bar.setEnabled(maximum>minimum))
        self.todo_scroll.setStyleSheet('background:transparent;border:none;')
        self.todo_scroll.viewport().setAutoFillBackground(False)
        self.content = QWidget()
        self.todo_scroll.setWidget(self.content)
        self.content.setMouseTracking(True)
        self.content.setStyleSheet('background:transparent;')
        self.empty = QLabel('', self.todo_scroll.viewport())
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.picture_board = PictureBoard(self)
        self.workspace_tabs=WorkspaceTabs(self)
        self.workspace_motion=WorkspaceMotion(self)
        self.todo_footer=QWidget(self)
        self.todo_footer.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.footer_line=QFrame(self.todo_footer)
        self.progress_label=QLabel(self.todo_footer)
        self.progress_label.setAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        self.footer_effect=QGraphicsOpacityEffect(self.todo_footer)
        self.todo_footer.setGraphicsEffect(self.footer_effect)
        self.progress_timer=QTimer(self)
        self.progress_timer.setSingleShot(True)
        self.progress_timer.timeout.connect(self.refresh_progress)
        if self.translation_expanded:
            self.ensure_translation()
        self.notice_bar = AlphaNotice(self)
        self.notice_effect=QGraphicsOpacityEffect(self.notice_bar)
        self.notice_effect.setOpacity(0.);self.notice_bar.setGraphicsEffect(self.notice_effect)
        self.notice_animation=QPropertyAnimation(self.notice_effect,b'opacity',self)
        self.notice_animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.notice_animation.finished.connect(self.finish_notice_fade)
        self._notice_hiding=False
        row = QHBoxLayout(self.notice_bar)
        row.setContentsMargins(8, 4, 8, 4)
        self.notice_label = QLabel()
        self.notice_label.setWordWrap(True)
        row.addWidget(self.notice_label, 1)
        self.undo_button = QPushButton('撤销')
        self._notice_undo_action=None
        self.undo_button.clicked.connect(self.run_notice_undo)
        row.addWidget(self.undo_button)
        self.notice_bar.hide()
        self.restore_geometry()
        self._ready = True
        self.rebuild()
        self.undo_shortcut = QShortcut(QKeySequence('Ctrl+Z'), self)
        self.undo_shortcut.activated.connect(self.undo)
        self.picture_paste_shortcut = QShortcut(QKeySequence.Paste, self)
        self.picture_paste_shortcut.activated.connect(self.paste_picture)
        from .interaction_motion import MainWindowMotion
        self.window_motion=MainWindowMotion(self)
        self._exit_pending=False;self._exit_ready=False;self._exit_finished=False
        QApplication.instance().installEventFilter(self)

    @property
    def theme(self):
        return THEMES[self.theme_name]

    def restore_geometry(self):
        geo = self.config.get('classic_hd_geometry')
        if isinstance(geo, list) and len(geo) == 4:
            x, y, width, _ = map(int, geo)
        else:
            match = re.fullmatch(r'(\d+)x(\d+)([+-]\d+)([+-]\d+)', self.config.get('geometry', '320x460+120+120'))
            x, y, width = (int(match[3]), int(match[4]), int(match[1])) if match else (120, 120, 320)
        if self.config.get('compact_layout_version', 0) < 2:
            width = round((width - 30) * .85) + 2*SIDE_MARGIN
        previous_rail=int(self.config.get('workspace_rail_width',28)) if self.config.get('workspace_stack_version') else 0
        difference=RAIL_WIDTH-previous_rail
        width+=difference;x-=difference
        self.resize(max(MIN_WIDTH+RAIL_WIDTH, min(1000+RAIL_WIDTH, width)), 300)
        screen = next((s for s in QApplication.screens() if s.availableGeometry().contains(QPoint(x,y))), QApplication.primaryScreen())
        area = screen.availableGeometry()
        self.move(max(area.left(), min(x, area.right()-self.width()+1)), max(area.top(), min(y, area.bottom()-100)))

    def start(self):
        self.window_motion.prepare_open()
        self.show()
        if not self.testing:
            self.guard = QtDesktopGuard(self)
            self.guard.start()
            from .autostart import get_autostart_value, entry_script, set_autostart
            value = get_autostart_value()
            if value and entry_script().lower() not in value.lower():
                if not set_autostart(True):
                    self.notice('开机启动路径更新失败，请在设置中重新开启。')
        self.window_motion.open()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(0,0,0,0))
        body_rect = QRectF(RAIL_WIDTH, 0, self.width()-RAIL_WIDTH, self.height())
        p.fillRect(body_rect, rgba(self.theme['bg'], max(1/255, self.opacity/100)))
        p.fillRect(QRectF(RAIL_WIDTH, 0, self.width()-RAIL_WIDTH, HEADER_HEIGHT), rgba(self.theme['header'], max(1/255, self.opacity/100)))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(QPen(rgba(self.theme['border'], self.opacity/100), 1))
        p.drawLine(RAIL_WIDTH, HEADER_HEIGHT, self.width(), HEADER_HEIGHT)
        frame_alpha = max(0.14, (self.opacity/100) * 0.72) if self.opacity > 0 else 0.14
        p.setPen(QPen(rgba(self.theme['border'], frame_alpha), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(body_rect.adjusted(.5, .5, -.5, -.5))
        p.setFont(classic_title_font())
        p.setPen(QColor(self.theme['header_fg']))
        title_left = RAIL_WIDTH + SIDE_MARGIN + classic_title_left('To-Do List')
        p.drawText(QRectF(title_left, 0, self.width()-title_left-132, HEADER_HEIGHT), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 'To-Do List')
        if not self.collapsed:
            grip_alpha = 0.85 if (self._grip_hover or (self._resize_origin and 'b' in self._resize_origin[0])) else 0.28
            grip_color = self.theme['accent'] if (self._grip_hover or (self._resize_origin and 'rb' == self._resize_origin[0])) else self.theme['sub']
            p.setPen(QPen(rgba(grip_color, grip_alpha), 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            w, h = float(self.width()), float(self.height())
            p.drawLine(QPointF(w - 9.5, h - 3.0), QPointF(w - 3.0, h - 9.5))
            p.drawLine(QPointF(w - 5.5, h - 3.0), QPointF(w - 3.0, h - 5.5))

    def slot_height(self):
        check = max(16, round((self.font_size+10)*.75))
        return max(QFontMetrics(native_font(self.font_family,self.font_size,self.font_bold)).height(), check) + 2*CARD_PADDING_Y + CARD_GAP

    def auto_slots(self):
        self.slots = max(3, min(20, len(self.store.tasks)))

    def rebuild(self, animate=False):
        old = {c.task['id']: c for c in self.cards}
        positions = {tid: card.pos() for tid,card in old.items()}
        self.cards = []
        for task in self.store.ordered():
            card = old.pop(task['id'], None) or self.take_removing_card(task['id'])
            if card is None:
                card = ClassicCard(task, self)
            else:
                card.motion.stop()
                card.task = task
                card.refresh()
            self.cards.append(card)
            card.show()
        for card in old.values():
            card.click_timer.stop()
            card.hold_timer.stop()
            card.hide()
            card.deleteLater()
        self.empty.setFont(native_font(self.font_family, self.font_size))
        self.empty.setStyleSheet(f"color:{self.theme['sub']};background:transparent;")
        self.empty.hide()
        self.fit_content()
        if animate:
            for card in self.cards:
                start = positions.get(card.task['id'])
                target = card.pos()
                if start is not None and start != target:
                    card.motion.setStartValue(start)
                    card.motion.setEndValue(target)
                    card.motion.start()
        self.update_surfaces()

    def fit_content(self):
        if self._fitting or not self._ready:
            return
        if self.translation_animation.state()==QAbstractAnimation.Running:
            self.position_widgets();return
        self._fitting = True
        try:
            self.position_widgets()
            width = self.todo_scroll.viewport().width()
            visual_cards=self.layout_cards()
            layout_key=(width,tuple((card,card.layout_revision) for card in visual_cards))
            if layout_key != getattr(self,'_card_layout_key',None):
                y = 0
                for card in visual_cards:
                    height = card.height_for_width(width)
                    card.setGeometry(0, y, width, height)
                    y += height+CARD_GAP
                self.task_height = max(0, y-CARD_GAP)
                self._card_layout_key=layout_key
                self.position_widgets()
            self.content.setMinimumHeight(max(self.minimum_todo_height(), self.task_height))
            if self.collapsed:
                wanted = COLLAPSED_HEIGHT
            else:
                wanted = self.manual_height or (700 if self.translation_expanded else 0)
            area = self.screen().availableGeometry()
            minimum = COLLAPSED_HEIGHT if self.collapsed else self.minimum_body_height()
            wanted = min(area.height(), max(minimum, wanted))
            if self.manual_height and not self.collapsed and not self._resize_origin:
                self.manual_height = wanted
            if not self._resize_origin:
                previous_size=self.size()
                self.resize(self.width(), wanted)
                if self.y()+wanted > area.bottom()+1:
                    self.move(self.x(), max(area.top(), area.bottom()+1-wanted))
                if self.size()!=previous_size:
                    self.position_widgets()
        finally:
            self._fitting = False

    def position_widgets(self):
        for name, offset in [('close',6),('translate',39),('settings',72),('plus',105)]:
            self.buttons[name].move(self.width()-offset-24, (HEADER_HEIGHT-24)//2)
        reveal=self._translation_reveal
        footer_height=round(FOOTER_HEIGHT*(1-reveal))
        self.body.setGeometry(RAIL_WIDTH+SIDE_MARGIN, LIST_TOP, self.width()-RAIL_WIDTH-2*SIDE_MARGIN, max(0,self.height()-CHROME_HEIGHT-footer_height))
        self.body.setVisible(not self.collapsed)
        panel_height=TRANSLATION_PANEL_HEIGHT
        lower_height=round(panel_height*reveal)
        todo_height = max(0, self.body.height()-lower_height)
        self.todo_scroll.setGeometry(0,0,self.body.width(),todo_height)
        self.picture_board.setGeometry(0,todo_height,self.body.width(),panel_height)
        workspace_visible=not self.collapsed and (reveal>0 or self.translation_expanded)
        motion=self.workspace_motion
        if motion.running and (not workspace_visible or motion.geometry()!=self.picture_board.geometry()):
            motion.finish(notify=False)
        animating=motion.running
        self.picture_board.setVisible(workspace_visible and not animating and self.active_workspace=='images')
        if self.translation_panel is not None:
            self.translation_panel.setGeometry(0,todo_height,self.body.width(),panel_height)
            self.translation_panel.setVisible(workspace_visible and not animating and self.active_workspace=='translator')
        motion.setGeometry(self.picture_board.geometry())
        motion.setVisible(workspace_visible and animating)
        if animating:motion.raise_()
        self.workspace_tabs.refresh()
        self.workspace_tabs.move(0,LIST_TOP+todo_height+TRANSLATION_HEADER_HEIGHT+6)
        self.workspace_tabs.setVisible(workspace_visible)
        self.workspace_tabs.raise_()
        self.todo_footer.setGeometry(RAIL_WIDTH+SIDE_MARGIN,self.height()-BOTTOM_MARGIN-FOOTER_HEIGHT,self.width()-RAIL_WIDTH-2*SIDE_MARGIN,FOOTER_HEIGHT)
        self.footer_line.setGeometry(0,0,self.todo_footer.width(),1)
        self.progress_label.setGeometry(6,1,max(0,self.todo_footer.width()-6-24-8),FOOTER_HEIGHT-1)
        self.todo_footer.setVisible(not self.collapsed and footer_height>0)
        if footer_height<FOOTER_HEIGHT:
            self.todo_footer.setMask(QRegion(0,FOOTER_HEIGHT-footer_height,self.todo_footer.width(),footer_height))
        else:self.todo_footer.clearMask()
        self.footer_effect.setOpacity(1-reveal)
        self.todo_footer.raise_()
        self.fit_progress_text()
        self.translation_eye.name = 'eye' if self.translation_expanded else 'eye_off'
        self.translation_eye.setAccessibleName('隐藏功能区域' if self.translation_expanded else '显示功能区域')
        self.translation_eye.setVisible(not self.collapsed)
        open_y=LIST_TOP+self.body.height()-panel_height+(TRANSLATION_HEADER_HEIGHT-self.translation_eye.height())//2
        eye_y=round((self.height()-36)*(1-reveal)+open_y*reveal)
        self.translation_eye.move(self.width()-SIDE_MARGIN-24,eye_y)
        self.translation_eye.raise_()
        self.position_empty_hint()
        notice_key=(self.font_family,self.font_size,self.font_bold)
        if notice_key!=getattr(self,'_notice_height_key',None):
            self._notice_height=max(36,QFontMetrics(native_font(*notice_key)).height()+20)
            self._notice_height_key=notice_key
        notice_y=LIST_TOP+self.todo_scroll.height()-self._notice_height-6
        self.notice_bar.setGeometry(RAIL_WIDTH+12,max(LIST_TOP,notice_y),self.width()-RAIL_WIDTH-24,self._notice_height)
        self.notice_bar.raise_()
        # Clear both the old and new locations of the moving translucent
        # surfaces. Leave stationary cards/header out of this extra repaint.
        moving_region=QRegion()
        if motion.isVisible():moving_region|=QRegion(motion.geometry().translated(self.body.pos()).intersected(self.body.geometry()))
        if self.picture_board.isVisible():moving_region|=QRegion(self.picture_board.geometry().translated(self.body.pos()).intersected(self.body.geometry()))
        if self.workspace_tabs.isVisible():moving_region|=QRegion(self.workspace_tabs.geometry())
        if self.translation_panel is not None and self.translation_panel.isVisible():
            panel_rect=self.translation_panel.geometry().translated(self.body.pos())
            moving_region|=QRegion(panel_rect.intersected(self.body.geometry()))
        for widget in (self.translation_eye,self.todo_footer):
            if widget.isVisible():moving_region|=QRegion(widget.geometry())
        self.update(moving_region|getattr(self,'_previous_module_region',QRegion()))
        self._previous_module_region=moving_region

    def refresh_progress(self):
        completed,pending=self.store.daily_summary()
        text=f'当日已完成 {completed} / 待办 {pending}'
        self.picture_board.set_progress(completed,pending)
        if self.progress_label.text()!=text:
            self.progress_label.setText(text)
            self.progress_label.setAccessibleName(text)
        style_key=(self.theme['sub'],self.theme['border'])
        if style_key!=getattr(self,'_progress_style_key',None):
            self.progress_label.setStyleSheet(f"background:transparent;color:{self.theme['sub']};")
            color=QColor(self.theme['border'])
            self.footer_line.setStyleSheet(f'background:rgba({color.red()},{color.green()},{color.blue()},100);border:none;')
            self._progress_style_key=style_key
        self.fit_progress_text()
        if not getattr(self,'_closing',False) and not self.progress_timer.isActive():
            now=datetime.now()
            midnight=datetime.combine(now.date()+timedelta(days=1),datetime.min.time())
            self.progress_timer.start(min(30000,max(100,round((midnight-now).total_seconds()*1000)+100)))

    def fit_progress_text(self):
        text=self.progress_label.text()
        key=(text,self.progress_label.width(),self.font_family,self.font_size)
        if key==getattr(self,'_progress_font_key',None):
            return
        size=max(7,self.font_size-1)
        font=native_font(self.font_family,size)
        while size>7 and QFontMetrics(font).horizontalAdvance(text)>self.progress_label.width():
            size-=1;font=native_font(self.font_family,size)
        self.progress_label.setFont(font)
        self._progress_font_key=key

    def position_empty_hint(self):
        if not hasattr(self,'empty'):
            return
        viewport=self.todo_scroll.viewport()
        lower=self.translation_panel.height() if self.translation_panel else TRANSLATION_PANEL_HEIGHT
        reference=max(70,self.body.height()-lower)
        self.empty.setGeometry(0,0,viewport.width(),min(200,reference))

    def update_surfaces(self):
        if self.workspace_motion.running:self.workspace_motion.finish()
        self.refresh_progress()
        self.update()
        self.refresh_notice_style()
        for card in self.cards:
            card.update()
        for button in self.buttons.values():
            button.update()
        t = self.theme
        self.todo_scroll.setStyleSheet(f"""QScrollArea {{background:transparent;border:none;}}
            QScrollBar:vertical {{background:transparent;width:{TODO_SCROLLBAR_WIDTH}px;margin:2px 0;}}
            QScrollBar::handle:vertical {{background:{t['border']};min-height:24px;border-radius:3px;}}
            QScrollBar::handle:vertical:hover {{background:{t['accent']};}}
            QScrollBar::handle:vertical:disabled {{background:transparent;}}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:none;}}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}""")
        self.translation_eye.update()
        if self.translation_panel is not None:
            self.translation_panel.refresh_style()
        self.picture_board.refresh_style()
        self.workspace_tabs.refresh()

    def change(self, action, message='', reflow=True, animate=False):
        previous_count=len(self.store.tasks)
        try:
            action()
        except (OSError, ValueError) as error:
            self.rebuild()
            self.notice('保存失败：'+str(error), undo=False)
            return False
        if (self.translation_expanded and not self.collapsed
                and len(self.store.tasks)<previous_count):
            # Both single and batch deletion leave the current viewport in place.
            self.manual_height=max(self.manual_height,self.height())
            self.save_timer.start(400)
        if reflow:
            self.rebuild(animate)
        else:self.refresh_progress()
        if message:
            self.notice(message)
        return True

    def toggle_task(self, tid):
        self.change(lambda:self.store.toggle(tid), animate=True)

    def delete_task(self, tid):
        card=next((c for c in self.cards if c.task['id']==tid),None)
        if card is not None and card.editor is not None:
            card.finish_edit()
            if self.editing is card:
                return
        if tid in self.removing_cards:
            return
        if self.change(lambda:self.store.delete(tid),reflow=False):
            if card is not None:
                if not self.removing_cards:
                    self._deletion_order=[c.task['id'] for c in self.cards]
                self.cards.remove(card)
                self.removing_cards[tid]=card
                for timer in (card.click_timer,card.hold_timer,card.motion,card.flash):timer.stop()
                if card.hasFocus():self.todo_scroll.setFocus(Qt.OtherFocusReason)
                card.setEnabled(False)
                card.setAttribute(Qt.WA_TransparentForMouseEvents)
                effect=QGraphicsOpacityEffect(card);card.setGraphicsEffect(effect)
                fade=QPropertyAnimation(effect,b'opacity',card)
                fade.setDuration(180);fade.setStartValue(1.);fade.setEndValue(0.)
                fade.setEasingCurve(QEasingCurve.InCubic)
                fade.finished.connect(lambda:self.finish_removing_card(tid))
                card.deletion_fade=fade
                fade.start()
            else:
                self.rebuild(animate=True)
            self.notice('已删除 1 条', duration=2000)
            self.auto_slots()

    def layout_cards(self):
        if not self.removing_cards:
            return self.cards
        available={c.task['id']:c for c in self.cards}
        available.update(self.removing_cards)
        ordered=[available.pop(tid) for tid in self._deletion_order if tid in available]
        return ordered+list(available.values())

    def take_removing_card(self,tid):
        card=self.removing_cards.pop(tid,None)
        if card is not None:
            card.deletion_fade.stop()
            card.setGraphicsEffect(None)
            card.setEnabled(True)
            card.setAttribute(Qt.WA_TransparentForMouseEvents,False)
        if not self.removing_cards:self._deletion_order=[]
        return card

    def finish_removing_card(self,tid):
        card=self.take_removing_card(tid)
        if card is not None:
            card.hide();card.deleteLater()
            self.rebuild(animate=True)

    def undo(self):
        focus = QApplication.focusWidget()
        if focus is self.picture_board or (focus is not None and self.picture_board.isAncestorOf(focus)):
            self.picture_board.undo()
            return
        if self.store.history and self.change(self.store.undo, '已撤销'):
            self.auto_slots()
            self.rebuild()

    def run_notice_undo(self):
        if not self.undo_button.isVisible():return
        if self._notice_undo_action is not None:self._notice_undo_action()
        else:self.undo()

    def clear_notice_undo(self,action):
        if self._notice_undo_action==action:
            self._notice_undo_action=None;self.undo_button.hide()

    def notice(self, text, undo=True, duration=5000,undo_action=None,undo_label='撤销',fade=True):
        self.notice_animation.stop();self._notice_hiding=False
        self._notice_undo_action=undo_action
        start=self.notice_effect.opacity() if self.notice_bar.isVisible() else 0.
        self.notice_label.setText(text)
        self.notice_label.setToolTip(text)
        self.refresh_notice_style()
        self.undo_button.setText(undo_label)
        self.undo_button.setVisible(undo_action is not None or (undo and bool(self.store.history)))
        self.notice_bar.show()
        self.notice_bar.raise_()
        # The short image-removal strip paints directly: an opacity effect
        # would blend its background with the different card/text pixels below.
        self.notice_effect.setEnabled(fade)
        if fade:
            self.notice_animation.setDuration(140)
            self.notice_animation.setStartValue(start);self.notice_animation.setEndValue(1.);self.notice_animation.start()
        else:self.notice_effect.setOpacity(1.)
        self.notice_timer.start(duration)

    def fade_notice_out(self):
        self.notice_animation.stop();self._notice_hiding=True
        if not self.notice_effect.isEnabled():
            self.finish_notice_fade();return
        self.notice_animation.setDuration(160)
        self.notice_animation.setStartValue(self.notice_effect.opacity());self.notice_animation.setEndValue(0.)
        self.notice_animation.start()

    def finish_notice_fade(self):
        if self._notice_hiding:
            self.notice_bar.hide();self._notice_hiding=False
            self._notice_undo_action=None;self.undo_button.hide()

    def refresh_notice_style(self):
        self.notice_bar.setStyleSheet(f"QLabel {{background:transparent;color:{self.theme['fg']};}}")
        self.notice_bar.update()
        self.undo_button.setStyleSheet(text_button_style(self.theme,flat=True))
        self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        font = native_font(self.font_family, self.font_size, self.font_bold)
        for widget in (self.notice_bar, self.notice_label, self.undo_button):
            widget.setFont(font)

    def toggle_collapsed(self):
        self.workspace_motion.finish(notify=False)
        if self.translation_animation.state()==QAbstractAnimation.Running:
            self.translation_animation.stop();self._translation_reveal=float(self.translation_expanded)
        if self.editing:
            self.editing.finish_edit()
        self.collapsed = not self.collapsed
        self.notice_bar.hide()
        self.fit_content()

    def has_open_dialog(self):
        auxiliary=self.translation_panel.aux_dialog if self.translation_panel is not None else None
        preview=self.picture_board.preview
        return any(d is not None and d.isVisible() for d in (self.settings, self.add_dialog, self.translation_settings,auxiliary,preview))

    def sync_dialog_controls(self):
        enabled = not self.has_open_dialog()
        self.content.setEnabled(enabled)
        if self.translation_panel is not None:
            self.translation_panel.setEnabled(enabled)
        self.picture_board.setEnabled(enabled)
        self.workspace_tabs.setEnabled(enabled)
        self.undo_shortcut.setEnabled(enabled)
        self.picture_paste_shortcut.setEnabled(enabled)
        self.notice_bar.setEnabled(enabled)

    def dialog_finished(self, name, dialog):
        if getattr(self, name) is dialog:
            setattr(self, name, None)
        self.sync_dialog_controls()

    def toggle_dialog(self, name, factory):
        self.window_motion.finish_open()
        self.picture_board.shutdown()
        current = getattr(self, name)
        if current is not None and current.isVisible():
            current.close()
            return None
        for dialog in (self.settings, self.add_dialog, self.translation_settings):
            if dialog is not None:
                dialog.close_immediately()
        from .interaction_motion import clear_snapshots
        clear_snapshots(self)
        if self.editing:
            self.editing.finish_edit()
            if self.editing:
                return None
        self.card_drag.finish(cancel=True)
        for card in self.cards:
            card.click_timer.stop()
            card.hold_timer.stop()
            card.pressed = False
        dialog = factory(self)
        setattr(self, name, dialog)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda: self.dialog_finished(name, dialog))
        place(dialog, self)
        dialog.show()
        self.sync_dialog_controls()
        return dialog

    def open_add(self):
        if self.collapsed:
            self.toggle_collapsed()
        dialog = self.toggle_dialog('add_dialog', ClassicAddDialog)
        if dialog is not None:
            dialog.activateWindow()
            dialog.entry.setFocus(Qt.FocusReason.OtherFocusReason)

    def open_settings(self):
        self.toggle_dialog('settings', ClassicSettings)

    def paste_picture(self):
        from PySide6.QtWidgets import QLineEdit, QTextEdit, QPlainTextEdit
        if self.has_open_dialog() or isinstance(QApplication.focusWidget(), (QLineEdit,QTextEdit,QPlainTextEdit)):
            return
        if self.collapsed:
            self.toggle_collapsed()
        self.select_workspace('images')
        if not self.translation_expanded:self.open_translation()
        self.picture_board.paste()

    def select_workspace(self,name):
        if name not in ('images','translator'):return
        if name==self.active_workspace:return
        self.picture_board.cancel_drag()
        if name=='translator':self.ensure_translation()
        if self.translation_panel is not None:self.translation_panel.board.set_document_drag(False)
        visible=(self.isVisible() and not self.collapsed and self._translation_reveal==1.
                 and self.translation_animation.state()!=QAbstractAnimation.Running and not self.has_open_dialog())
        if visible:self.workspace_motion.start(name)
        else:self.workspace_motion.finish(notify=False)
        self.active_workspace=name
        self.position_widgets()
        self.save_timer.start(400)

    def ensure_translation(self):
        if self.translation_panel is None:
            from .translation_panel import TranslationPanel
            self.translation_panel = TranslationPanel(self, embedded=True, polling=not self.testing)
            self.translation_panel.setParent(self.body)

    def open_translation(self):
        self.workspace_motion.finish(notify=False)
        if self.collapsed:
            self.toggle_collapsed()
            if self.translation_expanded:
                return
        self.ensure_translation()
        self.translation_animation.stop()
        self.translation_expanded = not self.translation_expanded
        self._reveal_start=self._translation_reveal
        self._reveal_target=float(self.translation_expanded)
        self._reveal_height_start=self.height()
        target_height=max(self.height(),self.minimum_body_height())
        self._reveal_height_end=min(self.screen().availableGeometry().height(),target_height)
        self.manual_height=self._reveal_height_end
        self.translation_animation.setStartValue(self._translation_reveal)
        self.translation_animation.setEndValue(self._reveal_target)
        self.translation_animation.start()
        self.position_widgets()
        self.save_timer.start(400)

    def set_translation_reveal(self,value):
        self._translation_reveal=float(value)
        distance=self._reveal_target-self._reveal_start
        progress=(self._translation_reveal-self._reveal_start)/distance if distance else 1.
        height=round(self._reveal_height_start+(self._reveal_height_end-self._reveal_height_start)*progress)
        self._fitting=True
        try:
            self.resize(self.width(),height)
            area=self.screen().availableGeometry()
            if self.y()+height>area.bottom()+1:self.move(self.x(),max(area.top(),area.bottom()+1-height))
            self.position_widgets()
        finally:self._fitting=False

    def finish_translation_reveal(self):
        self._translation_reveal=float(self.translation_expanded)
        self.fit_content();self.save_timer.start(400)

    def minimum_body_height(self):
        minimum=CHROME_HEIGHT+self.minimum_todo_height()
        if self.translation_expanded:
            return minimum+(self.translation_panel.height() if self.translation_panel else TRANSLATION_PANEL_HEIGHT)
        cards=self.layout_cards();width=self.todo_scroll.viewport().width()
        content=max(0,sum(card.height_for_width(width)+CARD_GAP for card in cards)-CARD_GAP)
        return max(MIN_HEIGHT,CHROME_HEIGHT+FOOTER_HEIGHT+max(self.minimum_todo_height(),content))

    def minimum_todo_height(self):
        # Count actual wrapped heights so three short tasks and three multiline
        # tasks both remain usable; the screen itself is still the outer limit.
        width=self.todo_scroll.viewport().width()
        return sum(islice(self.todo_slots(width),3))-CARD_GAP

    def todo_slots(self,width):
        for card in self.layout_cards():
            yield card.height_for_width(width)+CARD_GAP
        yield from repeat(self.slot_height())

    def snap_workspace_height(self, height, delta, viewport_width, maximum):
        # Empty space below the last real card resizes smoothly without grid
        # snapping. Retracting from empty space catches once at the bottom of
        # the last card; pushing past that detent snaps card by card.
        overhead = CHROME_HEIGHT + TRANSLATION_PANEL_HEIGHT - CARD_GAP
        min_slots = list(islice(self.todo_slots(viewport_width), 3))
        min_stop = min(maximum, overhead + sum(min_slots))
        card_heights = [card.height_for_width(viewport_width) + CARD_GAP for card in self.layout_cards()]
        card_stops = []
        for count, content in enumerate(accumulate(card_heights), 1):
            stop = overhead + content
            if stop > maximum:
                break
            if count >= 3:
                card_stops.append(stop)
        if not card_stops:
            card_stops = [min_stop]
        elif card_stops[0] > min_stop:
            card_stops.insert(0, min_stop)
        content_stop = card_stops[-1]
        raw = max(min_stop, min(maximum, height + delta))
        has_empty_space = (overhead + sum(card_heights)) <= maximum
        if len(card_stops) <= 1:
            return raw

        magnet = min(14, max(8, self.slot_height() // 4))
        last_step = card_stops[-1] - card_stops[-2]
        break_threshold = min(max(18, round(self.slot_height() * 0.62)), max(18, round(last_step * 0.5)))

        # Above the last card's bottom (empty space): completely free resizing.
        if has_empty_space and raw > content_stop + magnet:
            return raw

        # Catch cleanly at the bottom of the last card when coming up from empty space.
        if has_empty_space and height > content_stop:
            if raw > content_stop - break_threshold:
                return content_stop
            candidates = card_stops[:-1] if len(card_stops) > 1 else card_stops
            return min(candidates, key=lambda stop: abs(stop - raw))

        # Starting inside the occupied card zone: snap card-by-card, and release
        # into smooth free resizing once dragged past content_stop + magnet.
        origin = max(min_stop, min(content_stop, height))
        if delta < 0:
            if abs(delta) < self.slot_height() // 3:
                return origin
            snapped = min(card_stops, key=lambda stop: abs(stop - raw))
            return min(origin, snapped)
        if delta > 0:
            if abs(delta) < self.slot_height() // 3:
                return origin
            snapped = min(card_stops, key=lambda stop: abs(stop - raw))
            return max(origin, snapped)
        return origin

    def open_translation_settings(self):
        self.ensure_translation()
        from .translation_widgets import TranslationSettings
        self.toggle_dialog('translation_settings',lambda host:TranslationSettings(host,self.translation_panel))

    def set_setting(self, name, value):
        old = getattr(self,name)
        setattr(self,name,value)
        if not self.save_config():
            setattr(self,name,old)
            return False
        if self.guard and name == 'topmost':
            self.guard.set_always_on_top(self.topmost)
        self.rebuild()
        self.refresh_notice_style()
        if self.add_dialog is not None:
            self.add_dialog.refresh()
        if self.translation_settings is not None:
            self.translation_settings.refresh()
        return True

    def save_config(self):
        motion=getattr(self,'window_motion',None)
        geometry=motion.saved_geometry() if motion is not None else self.geometry()
        candidate = dict(self.config)
        candidate.pop('todo_manual_height',None)
        candidate.update(theme=self.theme_name,font_family=self.font_family,font_size=self.font_size,
            font_bold=self.font_bold,chrome_opacity=self.opacity,topmost=self.topmost,
            list_slots=self.slots,manual_height=self.manual_height,slot_sizing='items',compact_layout_version=2,
            translation_expanded=self.translation_expanded,
            embedded_translation_version=1,
            active_workspace=self.active_workspace,workspace_stack_version=2,workspace_rail_width=RAIL_WIDTH,
            classic_hd_geometry=[geometry.x(),geometry.y(),geometry.width(),geometry.height()])
        try:
            atomic_json(self.config_path,candidate)
        except OSError as error:
            self.notice('设置保存失败：'+str(error),undo=False)
            return False
        self.config = candidate
        return True

    def open_data_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.directory)))

    def edge_at(self, point):
        if self.collapsed or not self.rect().contains(point.toPoint() if hasattr(point,'toPoint') else point):
            return ''
        if point.x()<RAIL_WIDTH:return ''
        result = 'l' if point.x()<RAIL_WIDTH+5 else 'r' if point.x()>=self.width()-5 else ''
        return result+('b' if point.y()>=self.height()-5 else '')

    def update_resize_cursor(self,point):
        position=point.toPoint() if hasattr(point,'toPoint') else point
        grip_hover=(not self.collapsed and self.rect().contains(position)
                    and position.x()>=self.width()-16 and position.y()>=self.height()-16)
        if grip_hover!=getattr(self,'_grip_hover',False):
            self._grip_hover=grip_hover
            self.update(self.width()-16,self.height()-16,16,16)
        if not self._resize_origin and self.workspace_tabs.isVisible():
            local=self.workspace_tabs.mapFrom(self,position)
            tab=self.workspace_tabs.childAt(local)
            if tab in (self.workspace_tabs.images,self.workspace_tabs.translator) and tab.hitButton(tab.mapFrom(self.workspace_tabs,local)):
                self.setCursor(Qt.PointingHandCursor);return
        edge=self._resize_origin[0] if self._resize_origin else self.edge_at(point)
        shape={'l':Qt.SizeHorCursor,'r':Qt.SizeHorCursor,'b':Qt.SizeVerCursor,
               'lb':Qt.SizeBDiagCursor,'rb':Qt.SizeFDiagCursor}.get(edge)
        if shape is None:self.unsetCursor()
        else:self.setCursor(shape)

    def eventFilter(self,watched,event):
        motion=getattr(self,'window_motion',None)
        if (motion is not None and motion.phase=='opening' and event.type()==QEvent.MouseButtonPress and
                isinstance(watched,QWidget) and watched.window() is self and watched is not self.buttons['close']):
            motion.finish_open()
        if watched is self.todo_scroll.viewport() and event.type()==QEvent.Resize:
            self.position_empty_hint()
        if self.isVisible() and event.type() in (QEvent.MouseMove,QEvent.Enter,QEvent.Leave):
            if isinstance(watched,QWidget) and watched.window() is self:
                if event.type()==QEvent.Leave and watched is self and not self._resize_origin:
                    self.unsetCursor()
                else:
                    point=self.mapFromGlobal(event.globalPosition().toPoint()) if hasattr(event,'globalPosition') else self.mapFromGlobal(QCursor.pos())
                    self.update_resize_cursor(point)
            elif event.type()==QEvent.Enter and not self._resize_origin:
                self.unsetCursor()
        return super().eventFilter(watched,event)

    def leaveEvent(self,event):
        if getattr(self,'_grip_hover',False):
            self._grip_hover=False
            self.update(self.width()-16,self.height()-16,16,16)
        if not self._resize_origin:self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton:
            return
        if self.has_open_dialog():
            return
        if self.editing:
            self.editing.finish_edit()
            return
        self.window_motion.finish_open()
        edge=self.edge_at(event.position())
        if edge:
            if self.translation_animation.state()==self.translation_animation.State.Running:
                self.translation_animation.stop()
                self.finish_translation_reveal()
            self._resize_origin=(edge,event.globalPosition().toPoint(),self.geometry())
        elif event.position().y()<HEADER_HEIGHT:
            self._drag_origin=event.globalPosition().toPoint()-self.pos()

    def mouseMoveEvent(self,event):
        if self._resize_origin:
            edge,start,rect=self._resize_origin
            delta=event.globalPosition().toPoint()-start
            width=max(MIN_WIDTH+RAIL_WIDTH,min(1000+RAIL_WIDTH,rect.width()+(delta.x() if 'r' in edge else -delta.x() if 'l' in edge else 0)))
            maximum=self.screen().availableGeometry().height()
            height=self.height()
            if 'b' in edge:
                if self.translation_expanded:
                    viewport_width=max(1,self.todo_scroll.viewport().width()+width-self.width())
                    height=self.snap_workspace_height(rect.height(),delta.y(),viewport_width,maximum)
                else:
                    height=max(self.minimum_body_height(),rect.height()+delta.y())
            self.resize(width,min(maximum,height))
            if 'l' in edge:
                self.move(rect.right()-width+1,rect.top())
        elif self._drag_origin is not None:
            self.move(event.globalPosition().toPoint()-self._drag_origin)
        else:
            self.update_resize_cursor(event.position())

    def mouseReleaseEvent(self,event):
        if self._resize_origin:
            if 'b' in self._resize_origin[0]:
                self.manual_height=self.height()
                self.auto_slots()
            self._resize_origin=None
            self.fit_content()
        self._drag_origin=None
        self.update_resize_cursor(event.position())
        self.save_timer.start(400)

    def mouseDoubleClickEvent(self,event):
        if self.has_open_dialog():
            return
        if event.button()==Qt.MouseButton.LeftButton and event.position().y()<HEADER_HEIGHT:
            self._drag_origin=None
            self.toggle_collapsed()

    def resizeEvent(self,event):
        if self._ready and not self._fitting:
            self.fit_content()
            if not getattr(self,'_closing',False):self.save_timer.start(400)

    def moveEvent(self,event):
        motion=getattr(self,'window_motion',None)
        if self._ready and not getattr(self,'_closing',False) and not (motion is not None and motion.phase):
            self.save_timer.start(400)

    def hideEvent(self,event):
        super().hideEvent(event)
        if getattr(self,'_closing',False):
            self.window_motion.reset_hidden()
            self.save_timer.stop()

    def event(self,event):
        if event.type()==QEvent.WindowDeactivate and hasattr(self,'picture_board'):
            self.picture_board.cancel_drag()
            if self.translation_panel is not None:self.translation_panel.board.cancel_document_drag()
        if event.type()==QEvent.WindowActivate and hasattr(self,'progress_label'):self.refresh_progress()
        if event.type() == QEvent.Type.WindowDeactivate and getattr(self, 'dragging_task', False):
            self.card_drag.finish(cancel=True)
        if event.type()==QEvent.Type.DevicePixelRatioChange and getattr(self,'_ready',False):
            QTimer.singleShot(0,self.rebuild)
        return super().event(event)

    def closeEvent(self,event):
        if self._exit_ready:
            self.finalize_exit(event);return
        if self._exit_pending:
            event.ignore();return
        if self.translation_panel is not None and self.translation_panel.action_process is not None:
            self.notice('正在提交翻译操作，请稍候再退出。',undo=False)
            event.ignore()
            return
        if self.editing:
            self.editing.finish_edit()
            if self.editing:
                event.ignore()
                return
        self._closing=True
        self.workspace_motion.finish(notify=False)
        self.picture_board.shutdown(final=True)
        self._exit_pending=True
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.translation_animation.stop()
        from .interaction_motion import clear_snapshots
        clear_snapshots(self)
        self.card_drag.finish(cancel=True)
        for tid in list(self.removing_cards):
            card=self.take_removing_card(tid)
            card.hide();card.deleteLater()
        self.save_timer.stop()
        self.notice_timer.stop()
        self.progress_timer.stop()
        self.notice_animation.stop()
        self.save_config()
        for dialog in (self.settings, self.add_dialog, self.translation_settings):
            if dialog is not None:
                dialog.close()
        if self.translation_panel is not None:
            self.translation_panel.close_auxiliary()
            self.translation_panel.task_monitor.stop()
        if self.window_motion.close(self.finish_exit):
            event.ignore()
        else:
            self._exit_ready=True;self.finalize_exit(event)

    def finish_exit(self):
        self._exit_ready=True
        self.close()

    def finalize_exit(self,event):
        if self._exit_finished:
            event.accept();return
        if self.guard:
            self.guard.stop()
        if self.translation_panel is not None:
            self.translation_panel.shutdown_frontend()
        super().closeEvent(event)
        if event.isAccepted():
            self._exit_finished=True
            self.closed.emit()


def run():
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app=QApplication(sys.argv)
    app.setApplicationName('桌面待办与翻译')
    app.setApplicationVersion(ClassicWindow.VERSION)
    app.setStyle('Fusion')
    from .storage import DATA_DIR
    lock=QLockFile(str(Path(DATA_DIR)/'desktop-sticky.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None,'Desktop Sticky','本文件夹的待办窗口已在运行。')
        return 0
    try:
        prepare_classic_data(DATA_DIR)
        window=ClassicWindow(DATA_DIR)
    except (OSError,ValueError,DataError) as error:
        QMessageBox.critical(None,'无法打开待办',str(error))
        return 1
    # Tool windows do not trigger Qt's automatic last-window shutdown.
    window.closed.connect(app.quit)
    window.start()
    return app.exec()
