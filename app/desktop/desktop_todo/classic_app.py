"""Original Desktop Sticky appearance, with native-DPI text and per-pixel alpha."""
import queue
import re
import sys
import threading
from datetime import datetime,timedelta
from itertools import accumulate, islice, repeat
from pathlib import Path
from PySide6.QtCore import (Qt, QPoint, QPointF, QRect, QRectF, QTimer, QUrl, QEvent, QLockFile, Signal,
                           QEasingCurve, QAbstractAnimation, QSignalBlocker)
from PySide6.QtGui import (QPainter, QColor, QPen, QFontDatabase, QFontMetrics,
                          QShortcut, QKeySequence, QDesktopServices, QIcon, QGuiApplication, QCursor, QRegion)
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton, QHBoxLayout,
                              QMessageBox, QScrollArea, QFrame)
from .constants import THEMES, SIZE_CHOICES
from .model import atomic_json, read_json, DataError
from .classic_store import ClassicStore
from .classic_drag import CardDrag
from .classic_data import prepare_classic_data
from .classic_widgets import (ClassicCard, TaskListSurface, ClassicIcon, AlphaNotice, ProgressLine, native_font, rgba, text_button_style,
                              classic_title_font, classic_title_left)
from .classic_dialogs import ClassicAddDialog, ClassicSettings, place, cached_font_families
from .qt_guard import QtDesktopGuard
from .picture_board import PictureBoard
from .workspace_tabs import WorkspaceTabs, RAIL_WIDTH
from .workspace_motion import WorkspaceMotion, RevealSurface
from .motion_engine import SmoothAnimation, is_any_animation_running
from .classic_metrics import (HEADER_HEIGHT, WINDOW_RADIUS, CARD_PADDING_Y, CARD_GAP,
    LIST_TOP, CHROME_HEIGHT, COLLAPSED_HEIGHT, MIN_HEIGHT, SIDE_MARGIN, MIN_WIDTH,BOTTOM_MARGIN,FOOTER_HEIGHT,FOOTER_GAP,
    TRANSLATION_HEADER_HEIGHT,TRANSLATION_PANEL_HEIGHT,TODO_SCROLLBAR_WIDTH)


class _AsyncConfigWriter:
    """单线程串行异步配置落盘器：消除主线程 500ms+ 同步 fsync 冻结，退出时同步 flush 保证零丢失。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = None
        self._event = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._stopped = False
        self._thread = None

    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name='config-writer', daemon=True)
            self._thread.start()

    def enqueue(self, path, payload):
        with self._lock:
            self._pending = (Path(path), dict(payload))
            self._idle.clear()
            self._ensure_thread()
            self._event.set()

    def _loop(self):
        while True:
            self._event.wait(timeout=1.0)
            while True:
                with self._lock:
                    item = self._pending
                    self._pending = None
                    if item is None:
                        self._event.clear()
                        self._idle.set()
                        if self._stopped:
                            return
                        break
                path, data = item
                try:
                    atomic_json(path, data, backup=True, fsync=False)
                except OSError:
                    pass

    def flush(self, timeout=2.0):
        self._idle.wait(timeout=timeout)

    def stop(self):
        with self._lock:
            self._stopped = True
            self._event.set()
        self._idle.wait(timeout=2.0)


class ClassicWindow(QWidget):
    closed = Signal()
    VERSION = '2.3.4'

    def __init__(self, directory, testing=False):
        super().__init__()
        self.testing = testing
        self.store = ClassicStore(directory)
        self.config_path = Path(directory) / 'config.json'
        has_config = self.config_path.exists() or self.config_path.with_name(self.config_path.name + '.bak').exists()
        self.config = read_json(self.config_path) if has_config else {}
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
        # 初次启动或老版本迁移时：默认不展开功能区，高度严格按已有待办条目自适应（不占满一整栏）
        compact_start = self.config.get('compact_start_version', 0) >= 1
        if compact_start:
            self.translation_expanded = bool(self.config.get('translation_expanded', False))
            self.manual_height = max(0, int(self.config.get('manual_height', 0)))
        else:
            self.translation_expanded = False
            self.manual_height = 0
        self.active_workspace=self.config.get('active_workspace','images')
        if self.active_workspace not in ('images','translator'):self.active_workspace='images'
        self._pre_expand_y = None
        self._post_expand_y = None
        self._reveal_y_start = None
        self._reveal_y_end = None
        self._config_writer = _AsyncConfigWriter()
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
        self._translation_reveal = float(self.translation_expanded)
        self._visual_height = None
        self._last_visual_height = None
        self._last_cursor_shape = None
        self.translation_animation = SmoothAnimation(self)
        self.translation_animation.setDuration(220)
        self.translation_animation.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.translation_animation.valueChanged.connect(self.set_translation_reveal)
        self.translation_animation.finished.connect(self.finish_translation_reveal)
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
            button = ClassicIcon(name, label, self, compact=True)
            button.setToolTip(label if name == 'translate' else '')
            button.clicked.connect(callback)
            self.buttons[name] = button
        self.translation_eye = ClassicIcon('eye','隐藏翻译区域',self, compact=True)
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
        self.content = TaskListSurface(self)
        self.todo_scroll.setWidget(self.content)
        self.content.setMouseTracking(True)
        self.content.setStyleSheet('background:transparent;')
        self.empty = QLabel('', self.todo_scroll.viewport())
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.picture_board = PictureBoard(self)
        self.workspace_tabs = WorkspaceTabs(self)
        self.workspace_motion = WorkspaceMotion(self)
        self.reveal_surface = RevealSurface(self.body)
        self.todo_footer = QWidget(self)
        self.todo_footer.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.progress_line = ProgressLine(self)
        self.progress_label = QLabel(self.todo_footer)
        self.progress_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.progress_timer = QTimer(self)
        self.progress_timer.setSingleShot(True)
        self.progress_timer.timeout.connect(self.refresh_progress)
        if self.translation_expanded:
            self.ensure_translation()
        self.notice_bar = AlphaNotice(self)
        self.notice_animation = SmoothAnimation(self)
        self.notice_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.notice_animation.valueChanged.connect(self.notice_bar.set_fade_opacity)
        self.notice_animation.finished.connect(self.finish_notice_fade)
        self._notice_hiding = False
        self._notice_fade_enabled = True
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
        if not self.testing:
            QTimer.singleShot(350, self._warm_workspaces)

    def _warm_workspaces(self):
        if getattr(self, '_closing', False) or self._exit_pending or not self.isVisible():
            return
        if is_any_animation_running():
            QTimer.singleShot(250, self._warm_workspaces)
            return
        from .workspace_tabs import tab_family
        tab_family()
        panel_w = max(1, self.width() - RAIL_WIDTH - 2 * SIDE_MARGIN)
        if self.picture_board.width() != panel_w or self.picture_board.height() != TRANSLATION_PANEL_HEIGHT:
            self.picture_board.resize(panel_w, TRANSLATION_PANEL_HEIGHT)
        if self.translation_panel is None:
            self.ensure_translation()
            self.translation_panel.setGeometry(0, self.body.height(), panel_w, TRANSLATION_PANEL_HEIGHT)
            self.translation_panel.hide()
            self.translation_panel.ensurePolished()
        elif self.translation_panel.width() != panel_w or self.translation_panel.height() != TRANSLATION_PANEL_HEIGHT:
            self.translation_panel.resize(panel_w, TRANSLATION_PANEL_HEIGHT)
        # Prime offscreen rasterizer, DirectWrite font metrics, and workspace snapshot cache once while idle
        # so the first reveal or workspace switch does not stall for 250-600ms.
        self.workspace_motion.warm_cache()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setClipRegion(event.region())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        vis_h = self._visual_height if self._visual_height is not None else self.height()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(event.rect(), QColor(0, 0, 0, 0))
        body_w = self.width() - RAIL_WIDTH
        body_rect = QRectF(RAIL_WIDTH, 0, body_w, vis_h)
        p.setPen(Qt.NoPen)
        p.setBrush(rgba(self.theme['bg'], max(1 / 255, self.opacity / 100)))
        p.drawRoundedRect(body_rect, WINDOW_RADIUS, WINDOW_RADIUS)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(QPen(rgba(self.theme['fg'], .12), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body_rect.adjusted(.5, .5, -.5, -.5), WINDOW_RADIUS - .5, WINDOW_RADIUS - .5)
        if event.rect().top() < HEADER_HEIGHT:
            font = classic_title_font()
            font.setPointSizeF(font.pointSizeF() + 3)
            title_width = self.buttons['plus'].x() - RAIL_WIDTH - SIDE_MARGIN - 14
            # The fallback serifs have wider capitals than Bodoni at minimum width.
            advance = QFontMetrics(font).horizontalAdvance('To-Do List')
            if 0 < title_width < advance:
                font.setPointSizeF(font.pointSizeF() * title_width / advance)
            p.setFont(font)
            p.setPen(QColor(self.theme['header_fg']))
            title_left = RAIL_WIDTH + SIDE_MARGIN + classic_title_left('To-Do List', font)
            title_width = self.buttons['plus'].x() - title_left - 3
            p.drawText(QRectF(title_left, 1, title_width, HEADER_HEIGHT), Qt.AlignLeft | Qt.AlignVCenter, 'To-Do List')
        if (not self.collapsed and event.rect().bottom() >= vis_h - 16
                and (self._grip_hover or (self._resize_origin and self._resize_origin[0] == 'rb'))):
            p.setPen(QPen(rgba(self.theme['ring'], .9), 1.25, Qt.SolidLine, Qt.RoundCap))
            w, h = float(self.width()), float(vis_h)
            p.drawLine(QPointF(w - 12, h - 5), QPointF(w - 5, h - 12))
            p.drawLine(QPointF(w - 8, h - 5), QPointF(w - 5, h - 8))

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
        empty_key = (self.font_family, self.font_size, self.theme['sub'])
        if empty_key != getattr(self, '_empty_style_key', None):
            self.empty.setFont(native_font(self.font_family, self.font_size))
            self.empty.setStyleSheet(f"color:{self.theme['sub']};background:transparent;")
            self._empty_style_key = empty_key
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

    def todo_viewport_width(self):
        """始终返回准确的待办卡片排版宽度（彻底避免窗口尚未 show() 时 viewport 默认 80px 误折行撑爆高度）。"""
        expected = max(40, self.width() - RAIL_WIDTH - 2 * SIDE_MARGIN - TODO_SCROLLBAR_WIDTH)
        vp_w = self.todo_scroll.viewport().width()
        if self.isVisible() and abs(vp_w - expected) <= 4:
            return vp_w
        return expected

    def todo_content_height(self, width=None):
        """精确计算当前全部已有待办条目所需的垂直内容高度。"""
        width = self.todo_viewport_width() if width is None else width
        cards = self.layout_cards()
        if not cards:
            return max(0, self.slot_height() - CARD_GAP)
        return max(0, sum(card.height_for_width(width) + CARD_GAP for card in cards) - CARD_GAP)

    def natural_body_height(self, expanded=None):
        """恰好囊括当前已有待办条目的自然窗口高度（无多余空白）。"""
        is_expanded = self.translation_expanded if expanded is None else bool(expanded)
        content = self.todo_content_height()
        if is_expanded:
            return CHROME_HEIGHT + max(self.minimum_todo_height(), content) + TRANSLATION_PANEL_HEIGHT
        return max(MIN_HEIGHT, CHROME_HEIGHT + FOOTER_HEIGHT + content)

    def fit_content(self):
        if self._fitting or not self._ready:
            return
        if self.translation_animation.state()==QAbstractAnimation.Running:
            self.position_widgets();return
        self._fitting = True
        try:
            self.position_widgets()
            width = self.todo_viewport_width()
            visual_cards=self.layout_cards()
            layout_key=(width,tuple((card,card.layout_revision) for card in visual_cards))
            if layout_key != getattr(self,'_card_layout_key',None):
                y = 0
                for card in visual_cards:
                    height = card.height_for_width(width)
                    card.setGeometry(0, y, width, height)
                    y += height+CARD_GAP
                self.task_height = max(0, y-CARD_GAP)
                self.content.set_rows(visual_cards)
                self._card_layout_key=layout_key
                self.position_widgets()
            self.content.setMinimumHeight(max(self.minimum_todo_height(), self.task_height))
            if self.collapsed:
                wanted = COLLAPSED_HEIGHT
            else:
                natural = self.natural_body_height(self.translation_expanded)
                wanted = self.manual_height if self.manual_height else natural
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
        revealing = self.translation_animation.state() == QAbstractAnimation.Running
        vis_h = self._visual_height if self._visual_height is not None else self.height()
        if not revealing or getattr(self, '_header_width', None) != self.width():
            step = min(30, max(25, (self.width() - RAIL_WIDTH - 174) // 3))
            for index, name in enumerate(('close', 'translate', 'settings', 'plus')):
                self.buttons[name].move(self.width() - 34 - index * step, (HEADER_HEIGHT - 24) // 2)
            self._header_width = self.width()
        reveal = self._translation_reveal
        footer_height = round(FOOTER_HEIGHT * (1 - reveal))
        body_w = self.width() - RAIL_WIDTH - 2 * SIDE_MARGIN
        vis_body_h = max(0, vis_h - CHROME_HEIGHT - footer_height)
        panel_height = TRANSLATION_PANEL_HEIGHT
        if revealing and getattr(self, '_reveal_todo_start', None) is not None and getattr(self, '_reveal_todo_end', None) is not None:
            distance = self._reveal_target - self._reveal_start
            progress = (reveal - self._reveal_start) / distance if distance else 1.0
            todo_height = max(0, min(vis_body_h, round(self._reveal_todo_start + (self._reveal_todo_end - self._reveal_todo_start) * progress)))
            lower_height = max(0, min(panel_height, vis_body_h - todo_height))
        else:
            lower_height = round(panel_height * reveal)
            todo_height = max(0, vis_body_h - lower_height)
        workspace_visible = not self.collapsed and (reveal > 0 or self.translation_expanded)
        motion = self.workspace_motion
        panel_rect = QRect(0, todo_height, body_w, panel_height)
        if motion.running and (not workspace_visible or motion.geometry() != panel_rect):
            motion.finish(notify=False)
        animating = motion.running
        use_reveal_snap = revealing and self.reveal_surface.has_panel and not animating
        if use_reveal_snap:
            # 最简最优展开/收起管线：
            # body 和 todo_scroll 全程保持包络尺寸不动（0 次 todo_scroll.resize、0 次 todo_scroll.render 886ms 卡顿），
            # 顶层 RevealSurface 以 CompositionMode_Source 直接覆盖 [todo_height, todo_height + lower_height]，
            # 零重影、零半透明颜色变深、上方待办卡片 0 像素重绘！
            if self.body.isHidden() == (not self.collapsed):
                self.body.setVisible(not self.collapsed)
            if self.todo_scroll.isHidden() == (not self.collapsed):
                self.todo_scroll.setVisible(not self.collapsed)
            if not self.picture_board.isHidden():
                self.picture_board.hide()
            if self.translation_panel is not None and not self.translation_panel.isHidden():
                self.translation_panel.hide()
            if not motion.isHidden():
                motion.hide()
            reveal_rect = QRect(0, todo_height, body_w, lower_height)
            if self.reveal_surface.geometry() != reveal_rect:
                self.reveal_surface.setGeometry(reveal_rect)
            show_reveal_snap = workspace_visible and lower_height > 0
            if self.reveal_surface.isHidden() == show_reveal_snap:
                self.reveal_surface.setVisible(show_reveal_snap)
                if show_reveal_snap:
                    self.reveal_surface.raise_()
        else:
            body_rect = QRect(RAIL_WIDTH + SIDE_MARGIN, LIST_TOP, body_w, vis_body_h)
            if self.body.geometry() != body_rect:
                self.body.setGeometry(body_rect)
            if self.body.isHidden() == (not self.collapsed):
                self.body.setVisible(not self.collapsed)
            todo_rect = QRect(0, 0, body_w, todo_height)
            if self.todo_scroll.geometry() != todo_rect:
                self.todo_scroll.setGeometry(todo_rect)
            if self.todo_scroll.isHidden() == (not self.collapsed):
                self.todo_scroll.setVisible(not self.collapsed)
            show_pictures = workspace_visible and not animating and self.active_workspace == 'images'
            show_translator = workspace_visible and not animating and self.active_workspace == 'translator'
            if self.picture_board.geometry() != panel_rect:
                self.picture_board.setGeometry(panel_rect)
            if self.picture_board.isHidden() == show_pictures:
                self.picture_board.setVisible(show_pictures)
            if self.translation_panel is not None:
                if self.translation_panel.geometry() != panel_rect:
                    self.translation_panel.setGeometry(panel_rect)
                if self.translation_panel.isHidden() == show_translator:
                    self.translation_panel.setVisible(show_translator)
            if not self.reveal_surface.isHidden():
                self.reveal_surface.hide()
            if motion.geometry() != panel_rect:
                motion.setGeometry(panel_rect)
            show_motion = workspace_visible and animating
            if motion.isHidden() == show_motion:
                motion.setVisible(show_motion)
                if show_motion:
                    motion.raise_()

        if not revealing:
            self.workspace_tabs.refresh()
        tab_top = LIST_TOP + todo_height + TRANSLATION_HEADER_HEIGHT + 6
        if revealing:
            panel_bottom = min(vis_h - BOTTOM_MARGIN, LIST_TOP + todo_height + lower_height)
            tab_scale = min(1.0, reveal / 0.45) if reveal < 0.45 else 1.0
            tab_visible_h = self.workspace_tabs.set_reveal_clip(max(0, panel_bottom - tab_top), tab_scale)
        else:
            tab_visible_h = self.workspace_tabs.set_reveal_clip(None, 1.0)
        show_tabs = workspace_visible and tab_visible_h > 0 and (not revealing or reveal > 0.02)
        self.workspace_tabs.move(0, tab_top)
        if self.workspace_tabs.isHidden() == show_tabs:
            self.workspace_tabs.setVisible(show_tabs)
            if show_tabs:
                self.workspace_tabs.raise_()
        # Keep the footer controls aligned as the workspace slides into view.
        footer_gap = round(FOOTER_GAP * (1 - reveal))
        footer_box_h = max(0, footer_height - footer_gap + round((BOTTOM_MARGIN - 1) * (1 - reveal))) if footer_height > 0 else 0
        footer_top = vis_h - BOTTOM_MARGIN - footer_height + footer_gap
        footer_rect = QRect(RAIL_WIDTH + SIDE_MARGIN, footer_top, body_w, footer_box_h)
        if self.todo_footer.geometry() != footer_rect:
            self.todo_footer.setGeometry(footer_rect)
        if not revealing:
            self.progress_line.setGeometry(10, 0, self.todo_footer.width() - 20, 2)
            self.progress_label.setGeometry(10, 1, max(0, self.todo_footer.width() - 10 - 36), max(0, footer_box_h - 1))
            self.fit_progress_text()
        show_footer = not self.collapsed and footer_height > 0
        if self.todo_footer.isHidden() == show_footer:
            self.todo_footer.setVisible(show_footer)
            if show_footer:
                self.todo_footer.raise_()
        self.translation_eye.name = 'eye' if self.translation_expanded else 'eye_off'
        self.translation_eye.setAccessibleName('隐藏功能区域' if self.translation_expanded else '显示功能区域')
        if self.translation_eye.isHidden() == (not self.collapsed):
            self.translation_eye.setVisible(not self.collapsed)
        # 严格锚定在待办区与下方区域的交界处（LIST_TOP + todo_height），绝不窜进上方待办卡片区域
        eye_h = self.translation_eye.height()
        closed_y = (LIST_TOP + todo_height + FOOTER_GAP
                    + (FOOTER_HEIGHT - FOOTER_GAP + BOTTOM_MARGIN - 1 - eye_h) / 2.0)
        open_y = LIST_TOP + todo_height + (1.0 + TRANSLATION_HEADER_HEIGHT + 6.0 - eye_h) / 2.0
        eye_y = round(closed_y * (1.0 - reveal) + open_y * reveal)
        self.translation_eye.move(self.width() - SIDE_MARGIN - 28, eye_y)
        if not revealing:
            self.translation_eye.raise_()
            self.position_empty_hint()
            notice_key = (self.font_family, self.font_size, self.font_bold)
            if notice_key != getattr(self, '_notice_height_key', None):
                self._notice_height = max(36, QFontMetrics(native_font(*notice_key)).height() + 20)
                self._notice_height_key = notice_key
            notice_y = LIST_TOP + self.todo_scroll.height() - self._notice_height - 6
            self.notice_bar.setGeometry(RAIL_WIDTH + 12, max(LIST_TOP, notice_y), self.width() - RAIL_WIDTH - 24, self._notice_height)
            self.notice_bar.raise_()
        # Clear only the moving translucent surfaces; leave stationary cards/header out of repaint.
        moving_region = QRegion()
        if motion.isVisible():
            moving_region |= QRegion(motion.geometry().translated(self.body.pos()).intersected(self.body.geometry()))
        if self.reveal_surface.isVisible():
            moving_region |= QRegion(self.reveal_surface.geometry().translated(self.body.pos()).intersected(self.body.geometry()))
        if self.picture_board.isVisible():
            moving_region |= QRegion(self.picture_board.geometry().translated(self.body.pos()).intersected(self.body.geometry()))
        if self.translation_panel is not None and self.translation_panel.isVisible():
            panel_region = self.translation_panel.geometry().translated(self.body.pos())
            moving_region |= QRegion(panel_region.intersected(self.body.geometry()))
        if self.workspace_tabs.isVisible():
            moving_region |= QRegion(self.workspace_tabs.geometry())
        for widget in (self.translation_eye, self.todo_footer):
            if widget.isVisible():
                moving_region |= QRegion(widget.geometry())
        prev_h = self._last_visual_height
        if prev_h is not None and prev_h != vis_h:
            top_band = max(HEADER_HEIGHT, min(prev_h, vis_h) - 18)
            bot_band = max(prev_h, vis_h) + 2
            moving_region |= QRegion(RAIL_WIDTH, top_band, self.width() - RAIL_WIDTH, max(2, bot_band - top_band))
        self._last_visual_height = vis_h
        self.update(moving_region | getattr(self, '_previous_module_region', QRegion()))
        self._previous_module_region = moving_region

    def refresh_progress(self):
        completed,pending=self.store.daily_summary()
        text=f'今日完成 {completed} / 待办 {pending}'
        self.progress_line.set_counts(completed, pending)
        self.picture_board.set_progress(completed,pending)
        if self.progress_label.text()!=text:
            self.progress_label.setText(text)
            self.progress_label.setAccessibleName(text)
        style_key=(self.theme['sub'],self.theme['border'])
        if style_key!=getattr(self,'_progress_style_key',None):
            self.progress_label.setStyleSheet(f"background:transparent;color:{self.theme['sub']};")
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
        size=max(7,self.font_size-2)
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

    def update_alpha_surfaces(self):
        """极速重绘半透明表面（专供透明度滑块实时拖动：零 QSS 重解析、零重复入队、单次整窗绘制）。"""
        self.workspace_motion.invalidate_cache()
        if self.workspace_motion.running:
            self.workspace_motion.finish()
        self.update()

    def update_surfaces(self):
        self.workspace_motion.invalidate_cache()
        if self.workspace_motion.running:
            self.workspace_motion.finish()
        self.refresh_progress()
        self.update()
        self.refresh_notice_style()
        for card in self.cards:
            card.update()
        for button in self.buttons.values():
            button.update()
        t = self.theme
        scroll_key = (self.theme_name, t['border'], t['accent'])
        if scroll_key != getattr(self, '_scroll_style_key', None):
            self.todo_scroll.setStyleSheet(f"""QScrollArea {{background:transparent;border:none;}}
                QScrollBar:vertical {{background:transparent;width:{TODO_SCROLLBAR_WIDTH}px;margin:2px 0;}}
                QScrollBar::handle:vertical {{background:{t['border']};min-height:24px;border-radius:2px;}}
                QScrollBar::handle:vertical:hover {{background:{t['accent']};}}
                QScrollBar::handle:vertical:disabled {{background:transparent;}}
                QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:none;}}
                QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}""")
            self._scroll_style_key = scroll_key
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
                fade = SmoothAnimation(card)
                fade.setDuration(170)
                fade.setStartValue(1.)
                fade.setEndValue(0.)
                fade.setEasingCurve(QEasingCurve.Type.InCubic)
                fade.valueChanged.connect(card.set_card_opacity)
                fade.finished.connect(lambda tid=tid: self.finish_removing_card(tid))
                card.deletion_fade = fade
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
            card.set_card_opacity(1.0)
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

    def notice(self, text, undo=True, duration=5000, undo_action=None, undo_label='撤销', fade=True):
        self.notice_animation.stop()
        self._notice_hiding = False
        self._notice_fade_enabled = bool(fade)
        self._notice_undo_action = undo_action
        start = self.notice_bar._fade_opacity if self.notice_bar.isVisible() else 0.
        self.notice_bar.end_fade_snapshot(keep_visible=True)
        self.notice_label.setText(text)
        self.notice_label.setToolTip(text)
        self.refresh_notice_style()
        self.undo_button.setText(undo_label)
        self.undo_button.setVisible(undo_action is not None or (undo and bool(self.store.history)))
        self.notice_bar.show()
        self.notice_bar.raise_()
        if fade and start < 0.99:
            self.notice_bar.begin_fade_snapshot()
            self.notice_bar.set_fade_opacity(start)
            with QSignalBlocker(self.notice_animation):
                self.notice_animation.setDuration(130)
                self.notice_animation.setStartValue(start)
                self.notice_animation.setEndValue(1.)
                self.notice_animation.setCurrentTime(0)
            self.notice_animation.start()
        else:
            self.notice_bar.set_fade_opacity(1.)
        self.notice_timer.start(duration)

    def fade_notice_out(self):
        self.notice_animation.stop()
        self._notice_hiding = True
        if not self._notice_fade_enabled or not self.notice_bar.isVisible():
            self.finish_notice_fade()
            return
        self.notice_bar.begin_fade_snapshot()
        with QSignalBlocker(self.notice_animation):
            self.notice_animation.setDuration(150)
            self.notice_animation.setStartValue(self.notice_bar._fade_opacity)
            self.notice_animation.setEndValue(0.)
            self.notice_animation.setCurrentTime(0)
        self.notice_animation.start()

    def finish_notice_fade(self):
        if self._notice_hiding:
            self.notice_bar.end_fade_snapshot(keep_visible=False)
            self.notice_bar.hide()
            self._notice_hiding = False
            self._notice_undo_action = None
            self.undo_button.hide()
        else:
            self.notice_bar.set_fade_opacity(1.)
            self.notice_bar.end_fade_snapshot(keep_visible=True)

    def refresh_notice_style(self):
        key = (self.theme_name, self.font_family, self.font_size, self.font_bold)
        if key != getattr(self, '_notice_style_key', None):
            self.notice_bar.setStyleSheet(f"QLabel {{background:transparent;color:{self.theme['fg']};}}")
            self.undo_button.setStyleSheet(text_button_style(self.theme, flat=True))
            self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
            font = native_font(self.font_family, self.font_size, self.font_bold)
            for widget in (self.notice_bar, self.notice_label, self.undo_button):
                widget.setFont(font)
            self._notice_style_key = key
        self.notice_bar.update()

    def toggle_collapsed(self):
        self.workspace_motion.finish(notify=False)
        if self.translation_animation.state() == QAbstractAnimation.Running:
            self.translation_animation.stop()
            self.reveal_surface.clear_snapshot()
            self._visual_height = None
            self._reveal_y_start = None
            self._reveal_y_end = None
            self._reveal_todo_start = None
            self._reveal_todo_end = None
            self._translation_reveal = float(self.translation_expanded)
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
        if self.translation_animation.state()==QAbstractAnimation.Running and self.translation_expanded:
            self.translation_animation.stop()
            self.finish_translation_reveal()
        if name=='translator':self.ensure_translation()
        if self.translation_panel is not None:self.translation_panel.board.set_document_drag(False)
        visible=(self.isVisible() and not self.collapsed and self._translation_reveal==1.
                 and self.translation_animation.state()!=QAbstractAnimation.Running and not self.has_open_dialog())
        prepared = self.workspace_motion.prepare(name) if visible else False
        if not prepared:
            self.workspace_motion.finish(notify=False)
        self.active_workspace=name
        self.position_widgets()
        if prepared:
            self.workspace_motion.play()
        self.save_timer.start(400)

    def ensure_translation(self):
        if self.translation_panel is None:
            from .translation_panel import TranslationPanel
            self.translation_panel = TranslationPanel(self, embedded=True, polling=not self.testing)
            self.translation_panel.setParent(self.body)
            self.translation_panel.hide()

    def open_translation(self):
        self.workspace_motion.finish(notify=False)
        if self.collapsed:
            self.toggle_collapsed()
            if self.translation_expanded:
                return
        if self.active_workspace == 'translator':
            self.ensure_translation()
        self.translation_animation.stop()
        start_vis_h = self._visual_height if self._visual_height is not None else self.height()
        start_y = self.y()
        self.reveal_surface.clear_snapshot()
        self.translation_expanded = not self.translation_expanded
        self._reveal_start = self._translation_reveal
        self._reveal_target = float(self.translation_expanded)
        self._reveal_height_start = start_vis_h
        self._reveal_y_start = start_y

        area = self.screen().availableGeometry()
        area_top = area.top()
        area_bottom = area.bottom() + 1
        max_h = area.height()

        if self.translation_expanded:
            # 优先纯向下展开（绝不遮住现有待办条目）；下方空间不够时再柔和上移顶边，整屏仍装不下时才向上共享
            self._pre_expand_y = start_y
            delta_panel = TRANSLATION_PANEL_HEIGHT - FOOTER_HEIGHT
            ideal_h = max(self.minimum_body_height(), start_vis_h + delta_panel)
            space_below = max(0, area_bottom - (start_y + start_vis_h))
            if ideal_h <= max_h and space_below >= (ideal_h - start_vis_h):
                end_h = ideal_h
                end_y = start_y
            elif ideal_h <= max_h:
                end_h = ideal_h
                end_y = max(area_top, area_bottom - end_h)
            else:
                end_h = max_h
                end_y = area_top
            self._post_expand_y = end_y
            self.manual_height = end_h
        else:
            # 收起功能区：丝滑向上收回底部面板，精确回到只囊括已有待办条目的清爽紧凑高度
            end_h = min(max_h, self.natural_body_height(expanded=False))
            if (self._pre_expand_y is not None and self._post_expand_y is not None
                    and abs(start_y - self._post_expand_y) <= 2
                    and self._pre_expand_y + end_h <= area_bottom):
                end_y = self._pre_expand_y
            else:
                end_y = start_y
            self._pre_expand_y = None
            self._post_expand_y = None
            self.manual_height = 0

        self._reveal_height_end = end_h
        self._reveal_y_end = end_y

        # 关键零卡顿优化：动画前一次性调整到包络最大高度，保持 todo_scroll 静止不动（零 886ms todo_scroll.render），
        # 仅将顶层 CompositionMode_Source 的 RevealSurface 覆写滑移，动画全程零顶层 resize、零卡片重排、零颜色变深！
        envelope_h = max(self._reveal_height_start, self._reveal_height_end)
        was_hidden_panel = self.translation_expanded and self._reveal_start <= 0.001
        self._fitting = True
        try:
            if envelope_h != self.height():
                self.resize(self.width(), envelope_h)
            panel_w = max(1, self.width() - RAIL_WIDTH - 2 * SIDE_MARGIN)
            envelope_body_h = max(1, envelope_h - CHROME_HEIGHT)
            self.body.setGeometry(RAIL_WIDTH + SIDE_MARGIN, LIST_TOP, panel_w, envelope_body_h)
            start_footer = round(FOOTER_HEIGHT * (1 - self._reveal_start))
            end_footer = round(FOOTER_HEIGHT * (1 - self._reveal_target))
            start_todo_h = max(0, self._reveal_height_start - CHROME_HEIGHT - start_footer - round(TRANSLATION_PANEL_HEIGHT * self._reveal_start))
            end_todo_h = max(0, self._reveal_height_end - CHROME_HEIGHT - end_footer - round(TRANSLATION_PANEL_HEIGHT * self._reveal_target))
            self._reveal_todo_start = start_todo_h
            self._reveal_todo_end = end_todo_h
            max_todo_h = max(start_todo_h, end_todo_h)

            if max_todo_h > 0:
                target_todo_rect = QRect(0, 0, panel_w, max_todo_h)
                if self.todo_scroll.geometry() != target_todo_rect:
                    self.todo_scroll.setGeometry(target_todo_rect)
                if self.todo_scroll.isHidden():
                    self.todo_scroll.show()

            active_panel = self.translation_panel if (self.active_workspace == 'translator' and self.translation_panel is not None) else self.picture_board
            if active_panel.width() != panel_w or active_panel.height() != TRANSLATION_PANEL_HEIGHT:
                active_panel.resize(panel_w, TRANSLATION_PANEL_HEIGHT)
            panel_snap = self.workspace_motion.capture_active(allow_cache=was_hidden_panel)
            self.reveal_surface.set_snapshots(panel_snap, None)
            self._visual_height = self._reveal_height_start
            self._last_visual_height = self._reveal_height_start
        finally:
            self._fitting = False

        distance = abs(self._reveal_target - self._reveal_start)
        with QSignalBlocker(self.translation_animation):
            self.translation_animation.setDuration(max(80, round(220 * distance)))
            self.translation_animation.setStartValue(self._translation_reveal)
            self.translation_animation.setEndValue(self._reveal_target)
            self.translation_animation.setCurrentTime(0)
        self.translation_animation.start()
        self.position_widgets()
        self.save_timer.start(400)

    def set_translation_reveal(self, value):
        self._translation_reveal = float(value)
        distance = self._reveal_target - self._reveal_start
        progress = (self._translation_reveal - self._reveal_start) / distance if distance else 1.
        self._visual_height = round(self._reveal_height_start + (self._reveal_height_end - self._reveal_height_start) * progress)
        if self._reveal_y_start is not None and self._reveal_y_end is not None:
            new_y = round(self._reveal_y_start + (self._reveal_y_end - self._reveal_y_start) * progress)
            if new_y != self.y():
                self.move(self.x(), new_y)
        self._fitting = True
        try:
            self.position_widgets()
        finally:
            self._fitting = False

    def finish_translation_reveal(self):
        self.reveal_surface.clear_snapshot()
        target_y = self._reveal_y_end
        self._visual_height = None
        self._last_visual_height = None
        self._reveal_y_start = None
        self._reveal_y_end = None
        self._reveal_todo_start = None
        self._reveal_todo_end = None
        self._translation_reveal = float(self.translation_expanded)
        if target_y is not None and target_y != self.y():
            self.move(self.x(), target_y)
        self.fit_content()
        self.save_timer.start(400)
        if self.translation_panel is None and not self.testing:
            QTimer.singleShot(350, self._warm_workspaces)

    def minimum_body_height(self):
        minimum=CHROME_HEIGHT+self.minimum_todo_height()
        if self.translation_expanded:
            return minimum+TRANSLATION_PANEL_HEIGHT
        return max(MIN_HEIGHT,CHROME_HEIGHT+FOOTER_HEIGHT+self.todo_content_height())

    def minimum_todo_height(self):
        # 少于 3 条待办时只按现有条目数保底，避免空撑大截空白；3 条及以上保底 3 条可滚动。
        width=self.todo_viewport_width()
        count=min(3, max(1, len(self.layout_cards())))
        return max(0, sum(islice(self.todo_slots(width), count))-CARD_GAP)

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
        if not self.save_config(sync=True):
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

    def save_config(self, *, sync=False):
        motion=getattr(self,'window_motion',None)
        geometry=motion.saved_geometry() if motion is not None else self.geometry()
        candidate = dict(self.config)
        candidate.pop('todo_manual_height',None)
        candidate.update(theme=self.theme_name,font_family=self.font_family,font_size=self.font_size,
            font_bold=self.font_bold,chrome_opacity=self.opacity,topmost=self.topmost,
            list_slots=self.slots,manual_height=self.manual_height,slot_sizing='items',compact_layout_version=2,
            compact_start_version=1,
            translation_expanded=self.translation_expanded,
            embedded_translation_version=1,
            active_workspace=self.active_workspace,workspace_stack_version=2,workspace_rail_width=RAIL_WIDTH,
            classic_hd_geometry=[geometry.x(),geometry.y(),geometry.width(),geometry.height()])
        if candidate == self.config and self.config_path.exists():
            return True
        if sync:
            self._config_writer.flush()
            try:
                atomic_json(self.config_path, candidate, backup=True, fsync=False)
            except OSError as error:
                self.notice('设置保存失败：'+str(error),undo=False)
                return False
            self.config = candidate
            return True
        self.config = candidate
        self._config_writer.enqueue(self.config_path, candidate)
        return True

    def open_data_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.directory)))

    def edge_at(self, point):
        if self.collapsed or not self.rect().contains(point.toPoint() if hasattr(point,'toPoint') else point):
            return ''
        if point.x()<RAIL_WIDTH:return ''
        result = 'l' if point.x()<RAIL_WIDTH+5 else 'r' if point.x()>=self.width()-5 else ''
        return result+('b' if point.y()>=self.height()-5 else '')

    def _apply_cursor_shape(self, shape):
        if shape == self._last_cursor_shape:
            return
        self._last_cursor_shape = shape
        if shape is None:
            self.unsetCursor()
        else:
            self.setCursor(shape)

    def update_resize_cursor(self, point):
        position = point.toPoint() if hasattr(point, 'toPoint') else point
        w, h = self.width(), self.height()
        px, py = position.x(), position.y()
        grip_hover = (not self.collapsed and 0 <= px < w and 0 <= py < h and px >= w - 16 and py >= h - 16)
        if grip_hover != getattr(self, '_grip_hover', False):
            self._grip_hover = grip_hover
            self.update(w - 16, h - 16, 16, 16)
        if not self._resize_origin and px < RAIL_WIDTH + 14 and self.workspace_tabs.isVisible():
            local = self.workspace_tabs.mapFrom(self, position)
            tab = self.workspace_tabs.childAt(local)
            if tab in (self.workspace_tabs.images, self.workspace_tabs.translator) and tab.hitButton(tab.mapFrom(self.workspace_tabs, local)):
                self._apply_cursor_shape(Qt.PointingHandCursor)
                return
        edge = self._resize_origin[0] if self._resize_origin else self.edge_at(position)
        shape = {'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor, 'b': Qt.SizeVerCursor,
                 'lb': Qt.SizeBDiagCursor, 'rb': Qt.SizeFDiagCursor}.get(edge)
        self._apply_cursor_shape(shape)

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype not in (QEvent.MouseMove, QEvent.Enter, QEvent.Leave, QEvent.MouseButtonPress, QEvent.Resize):
            return False
        if etype == QEvent.MouseButtonPress:
            motion = getattr(self, 'window_motion', None)
            if (motion is not None and motion.phase == 'opening'
                    and isinstance(watched, QWidget) and watched.window() is self and watched is not self.buttons['close']):
                motion.finish_open()
            return False
        if etype == QEvent.Resize:
            if watched is self.todo_scroll.viewport():
                self.position_empty_hint()
            return False
        if self.isVisible():
            if self.dragging_task or self._drag_origin is not None:
                return False
            if isinstance(watched, QWidget) and watched.window() is self:
                if etype == QEvent.Leave and watched is self and not self._resize_origin:
                    self._apply_cursor_shape(None)
                else:
                    point = self.mapFromGlobal(event.globalPosition().toPoint()) if hasattr(event, 'globalPosition') else self.mapFromGlobal(QCursor.pos())
                    self.update_resize_cursor(point)
            elif etype == QEvent.Enter and not self._resize_origin:
                self._apply_cursor_shape(None)
        return False

    def leaveEvent(self, event):
        if getattr(self, '_grip_hover', False):
            self._grip_hover = False
            self.update(self.width() - 16, self.height() - 16, 16, 16)
        if not self._resize_origin:
            self._apply_cursor_shape(None)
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
        if self.translation_animation.state() == self.translation_animation.State.Running:
            self.translation_animation.stop()
            self.finish_translation_reveal()
        edge=self.edge_at(event.position())
        if edge:
            self._resize_origin = (edge, event.globalPosition().toPoint(), self.geometry())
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
                    viewport_width=max(1,self.todo_viewport_width()+width-self.width())
                    height=self.snap_workspace_height(rect.height(),delta.y(),viewport_width,maximum)
                else:
                    height=max(self.minimum_body_height(),rect.height()+delta.y())
            target_h = min(maximum, height)
            if width != self.width() or target_h != self.height():
                self.resize(width, target_h)
            if 'l' in edge:
                new_x = rect.right() - width + 1
                if new_x != self.x() or rect.top() != self.y():
                    self.move(new_x, rect.top())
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
        self.reveal_surface.clear_snapshot()
        self._visual_height = None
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
        self.save_config(sync=True)
        self._config_writer.stop()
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
