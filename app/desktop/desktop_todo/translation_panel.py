"""A thin, non-blocking frontend to the independent translation worker."""
import json
import os
from pathlib import Path

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer, QUrl, Signal, QEasingCurve, QAbstractAnimation
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics, QAction
from shiboken6 import isValid
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QLineEdit, QFileDialog, QListWidget, QCheckBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QFormLayout,
    QPlainTextEdit, QDialogButtonBox, QApplication, QWidget, QGridLayout, QSizePolicy, QScrollArea, QFrame, QMenu,QGraphicsOpacityEffect)

from atomic_io import read_json_safe
from product_paths import PRODUCT_ROOT, DATA_ROOT, ENGINE_ROOT, CONFIG_ROOT
from .task_monitor import TaskMonitor
from .motion_engine import SmoothAnimation
from .translation_helpers import (run_task_cli, compute_task_progress,
                                  open_glossary_file, open_translation_output)
LAB=PRODUCT_ROOT
ENGINE=ENGINE_ROOT
STATE=DATA_ROOT/'translation'
PREFERENCES = STATE / 'panel.json'
FORMATS = {'.pdf','.epub','.md','.txt','.doc','.docx'}
STATUS = {'queued':'等待中','running':'处理中','complete':'已完成','partial':'部分完成',
          'paused':'已暂停','blocked':'服务需处理','failed':'失败'}
STAGE = {'queued':'等待开始','prepare':'读取与恢复结构','ocr':'本地 OCR',
         'ocr_repair':'AI 文本修复','translate':'翻译','verify':'完整性检查','export':'导出','complete':'已完成'}
FINAL_OPTIONS=[('原文','archive'),('中译','chinese'),('双语','translate')]
FINAL_FORMAT={'archive':'original','chinese':'chinese','translate':'bilingual'}
FORMAT_MODE={value:key for key,value in FINAL_FORMAT.items()}


def desktop_path():
    from PySide6.QtCore import QStandardPaths
    return QStandardPaths.writableLocation(QStandardPaths.DesktopLocation) or str(Path.home()/'Desktop')


def _is_valid_output_dir(text):
    value = (text or '').strip()
    return bool(value) and Path(value).expanduser().is_dir()


class DropFiles(QListWidget):
    filesDropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumHeight(72)
        self.setMaximumHeight(105)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.placeholder = QLabel('将文档拖到这里，或点击下方“选择文档”', self.viewport())
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.placeholder.setStyleSheet('color:#777;')
        self.model().rowsInserted.connect(self.sync_placeholder)
        self.model().rowsRemoved.connect(self.sync_placeholder)
        self.model().modelReset.connect(self.sync_placeholder)

    def sync_placeholder(self, *_):
        self.placeholder.setGeometry(self.viewport().rect())
        self.placeholder.setVisible(self.count()==0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_placeholder()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        self.filesDropped.emit(paths)
        event.acceptProposedAction()


class TranslationPanel(QDialog):
    taskSummary = Signal(str)
    collapseRequested = Signal()

    def __init__(self, parent=None, *, polling=True, preset=None, embedded=False):
        super().__init__(parent)
        self.setWindowTitle('文档翻译')
        self.embedded = embedded
        self.setWindowFlags(Qt.Widget if embedded else Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowTitleHint)
        self.setWindowModality(Qt.NonModal)
        if parent is not None and hasattr(parent, 'font_family'):
            self.setFont(QFont(parent.font_family, parent.font_size))
        if not embedded:
            self.resize(680, 660)
            self.setMinimumWidth(560)
        self.files, self.rows, self.processes = [], [], set()
        self._board_settings={}
        self._shutting_down=False
        self._initial_reconcile_done=False
        self.action_process = None
        self.inspection_process = None
        self._last_summary = ''
        self._scope_save_timer = QTimer(self)
        self._scope_save_timer.setSingleShot(True)
        self._scope_save_timer.setInterval(300)
        self._scope_save_timer.timeout.connect(self.board_changed)
        QApplication.instance().aboutToQuit.connect(self.shutdown_frontend)
        loaded_prefs = read_json_safe(PREFERENCES, use_backup=True, default={}, strict=False)
        self.preferences = loaded_prefs if isinstance(loaded_prefs, dict) else {}
        root = QVBoxLayout(self)
        root.setSpacing(10)
        if embedded:
            self.build_embedded(root)
        else:
            self.build_standalone(root)
        self.task_monitor = TaskMonitor(STATE, self)
        self.task_monitor.changed.connect(self.refreshed)
        if polling:
            self.task_monitor.start()
        if preset == 'batch':
            inbox = DATA_ROOT / 'inbox'
            inbox.mkdir(parents=True,exist_ok=True)
            self.add_files([str(p) for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in FORMATS])
        elif preset == 'custom':
            inbox = DATA_ROOT / 'inbox-custom'
            inbox.mkdir(parents=True,exist_ok=True)
            self.add_files([str(p) for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in {'.pdf','.epub'}])

    def build_standalone(self, root):
        from .classic_widgets import bold_ui_font
        title = QLabel('拖入文档，确认后开始')
        title.setFont(bold_ui_font(14))
        root.addWidget(title)
        hint = QLabel('支持 PDF、EPUB、MD、TXT、DOC、DOCX。关闭此窗口或待办后，任务继续运行。')
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.drop = DropFiles()
        self.drop.filesDropped.connect(self.add_files)
        root.addWidget(self.drop)
        buttons = QHBoxLayout()
        self.choose = QPushButton('选择文档…')
        self.choose.clicked.connect(self.choose_files)
        buttons.addWidget(self.choose)
        remove = QPushButton('移除选中文档')
        remove.clicked.connect(self.remove_files)
        buttons.addWidget(remove)
        buttons.addStretch()
        inspect = QPushButton('查看原文 / 章节')
        inspect.clicked.connect(self.inspect_source)
        buttons.addWidget(inspect)
        root.addLayout(buttons)
        form = QFormLayout()
        from .classic_dialogs import FontFamilyPicker
        self.mode = FontFamilyPicker(populate_fonts=False)
        for label,value in FINAL_OPTIONS:self.mode.addItem(label,value)
        self.mode.setCurrentIndex(max(0,self.mode.findData(self.preferences.get('mode','translate'))))
        form.addRow('定稿', self.mode)
        self.selection = QLineEdit('all')
        self.selection.setPlaceholderText('all 全部；或 1-3,7,10-12')
        form.addRow('页码 / 章节', self.selection)
        self.output = QLineEdit(self.preferences.get('output', desktop_path()))
        self.output.setReadOnly(True)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output)
        browse = QPushButton('浏览…')
        browse.clicked.connect(self.choose_output)
        output_row.addWidget(browse)
        form.addRow('保存到', output_row)
        self.language = FontFamilyPicker(populate_fonts=False)
        for label, value in [('自动识别','auto'),('中文 / 中英混排','zh'),('英文','en'),('其他外文','other')]:
            self.language.addItem(label, value)
        self.language.setCurrentIndex(max(0,self.language.findData(self.preferences.get('language','auto'))))
        form.addRow('归档语言', self.language)
        self.repair = QCheckBox('外文归档使用 AI 修复（联网并产生费用）')
        # Paid repair must be explicitly enabled for the current submission.
        form.addRow('', self.repair)
        root.addLayout(form)
        self.mode.currentIndexChanged.connect(self.sync_options)
        self.language.currentIndexChanged.connect(self.sync_options)
        self.sync_options()
        actions = QHBoxLayout()
        self.start_button = QPushButton('开始处理')
        self.start_button.setFont(bold_ui_font(11))
        self.start_button.setStyleSheet('background:#F7A523;color:#302919;padding:8px 20px;border-radius:5px;')
        self.start_button.clicked.connect(self.submit)
        actions.addWidget(self.start_button)
        actions.addStretch()
        key = QPushButton('设置密钥…')
        key.clicked.connect(self.configure_key)
        actions.addWidget(key)
        root.addLayout(actions)
        self.message = QLabel('范围使用 PDF 文件页序（包含封面）。EPUB 父项不会自动包含子章节。')
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['文档 / 范围','状态','当前阶段'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self.show_details)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_result())
        root.addWidget(self.table,1)
        history_actions = QHBoxLayout()
        for label, callback in [('打开结果',self.open_result),('继续 / 重试',self.resume),
                                ('暂停',self.pause),('新版本重做',self.redo),('详情',self.details)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            history_actions.addWidget(button)
        root.addLayout(history_actions)

    def build_embedded(self, root):
        from .classic_widgets import ClassicIcon, ClassicSwitch, ClassicModuleTitle
        from .classic_metrics import TRANSLATION_PANEL_HEIGHT,PAPER_STACK_INSET,TODO_SCROLLBAR_WIDTH
        from .classic_dialogs import FontFamilyPicker
        from .document_board import DocumentBoard,PaperStack
        from .translation_widgets import AlphaRange,FinalFormatPicker,OutputPath,ModelStatusCard,TaskCardList
        self.host = self.parentWidget()
        for effect in (Qt.UI_AnimateTooltip,Qt.UI_FadeTooltip):QApplication.setEffectEnabled(effect,False)
        # Only the top-level window owns the translucent backing store.
        # Child widgets must retain Qt's parent-background propagation.
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self.title_label = title = ClassicModuleTitle('File Translator',self.host)
        title.setObjectName('translationTitle')
        root.addWidget(title)
        self.board = DocumentBoard(self.host, self)
        self.board.default_scope=self.preferences.get('selection','all')
        self.board.default_final_format=FINAL_FORMAT.get(self.preferences.get('mode'), 'bilingual')
        self.drop = self.board
        self.paper_stack = PaperStack(self.host,self.board,self)
        root.addWidget(self.paper_stack)
        submit_row = QHBoxLayout()
        submit_row.setContentsMargins(PAPER_STACK_INSET-1,0,TODO_SCROLLBAR_WIDTH,0)
        submit_row.setSpacing(4)
        self.scope_label = QLabel('范围')
        self.scope_label.setAlignment(Qt.AlignLeft|Qt.AlignVCenter)
        submit_row.addWidget(self.scope_label)
        self.selection = AlphaRange(self.host)
        self.selection.setPlaceholderText('全文')
        self.selection.setToolTip('all 为全文；PDF 按文件页序填写。选中 EPUB 后可右键选择章节。')
        self.selection.setText(self.board.default_scope)
        self.selection.setMinimumWidth(30)
        self.selection.textEdited.connect(self.save_selected_scope)
        self.selection.setContextMenuPolicy(Qt.CustomContextMenu)
        self.selection.customContextMenuRequested.connect(self.scope_context_menu)
        submit_row.addWidget(self.selection, 1)
        self.draft_label=QLabel('定稿');submit_row.addWidget(self.draft_label)
        self.mode=FinalFormatPicker(self.host)
        for label,value in FINAL_OPTIONS:self.mode.addItem(label,value)
        self.mode.setCurrentIndex(self.mode.findData(self.preferences.get('mode','translate')))
        submit_row.addWidget(self.mode)
        self.start_button = ClassicIcon('run_document','开始批量翻译',self.host)
        self.start_button.setToolTip('')
        self.start_button.clicked.connect(self.submit)
        submit_row.addWidget(self.start_button)
        root.addLayout(submit_row)
        self.setFixedHeight(TRANSLATION_PANEL_HEIGHT)
        self.message = QLabel('',self)
        self.message.hide()
        self.aux_dialog=None
        from .interaction_motion import spaced
        self.advanced = QWidget()
        self.advanced.setObjectName('translationAdvanced')
        advanced = QVBoxLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.setSpacing(10)

        # 1. Top Model & API Key Status Card
        self.model_card = ModelStatusCard(self.host)
        self.model_card.clicked.connect(self.configure_key)
        self.key_button = self.model_card
        advanced.addWidget(self.model_card)

        # 2. Side-by-side Output Directory & Archive Language
        self.editorial_captions = []
        self.editorial_switch_labels = []
        two_col = QHBoxLayout()
        two_col.setContentsMargins(0, 2, 0, 2)
        two_col.setSpacing(10)

        out_col = QVBoxLayout(); out_col.setSpacing(4)
        out_cap = QLabel('输出目录'); self.editorial_captions.append(out_cap)
        self.output = OutputPath(self.preferences.get('output', desktop_path()))
        self.output.set_host(self.host)
        self.output.setObjectName('translationOutput')
        self.output.setMinimumWidth(0)
        self.output.clicked.connect(self.choose_output)
        self.output_action = QAction('选择保存位置', self.output)
        self.output_action.triggered.connect(self.choose_output)
        out_col.addWidget(out_cap); out_col.addWidget(self.output)
        two_col.addLayout(out_col, 1)

        lang_col = QVBoxLayout(); lang_col.setSpacing(4)
        lang_cap = QLabel('归档语言'); self.editorial_captions.append(lang_cap)
        self.language = FontFamilyPicker(populate_fonts=False)
        self.language.setAccessibleName('归档语言')
        for label, value in [('自动识别', 'auto'), ('中文 / 中英混排', 'zh'), ('英文', 'en'), ('其他外文', 'other')]:
            self.language.addItem(label, value)
        self.language.setCurrentIndex(max(0, self.language.findData(self.preferences.get('language', 'auto'))))
        lang_col.addWidget(lang_cap); lang_col.addWidget(self.language)
        two_col.addLayout(lang_col, 1)
        advanced.addLayout(two_col)

        # 3. Clean open switch rows
        def switch_row(label_text, switch_widget):
            r = QHBoxLayout(); r.setContentsMargins(0, 2, 0, 2)
            lbl = QLabel(label_text); self.editorial_switch_labels.append(lbl)
            r.addWidget(lbl); r.addStretch(); r.addWidget(switch_widget)
            advanced.addLayout(r)

        self.repair = ClassicSwitch(self.host)
        self.repair.setAccessibleName('AI 修复 OCR 扫描断词')
        switch_row('AI 修复 OCR 扫描断词', self.repair)

        self.cleanup = ClassicSwitch(self.host)
        self.cleanup.setAccessibleName('完成后自动清理缓存')
        self.cleanup.setChecked(self.preferences.get('cleanup_success', True))
        self.cleanup.toggled.connect(lambda *_: self.save_preferences())
        switch_row('完成后自动清理缓存', self.cleanup)

        self._repair_by_mode = {'translate': True, 'chinese': True, 'archive': False}
        self._last_mode = None
        self.mode.currentIndexChanged.connect(self.draft_changed)
        self.mode.activated.connect(self.draft_changed)
        self.language.currentIndexChanged.connect(self.sync_options)
        self.repair.toggled.connect(self.repair_changed)
        self.sync_options()

        # Auxiliary areas (EPUB Chapters, API Key)
        self.chapter_area = QWidget(self)
        chapter_layout = QVBoxLayout(self.chapter_area)
        chapter_layout.setContentsMargins(0, 0, 0, 0)
        chapter_layout.setSpacing(8)
        chapter_hint = QLabel('分别勾选章节；父项不自动包含子章节。')
        chapter_hint.setObjectName('fieldNote')
        chapter_hint.setWordWrap(True)
        chapter_layout.addWidget(chapter_hint)
        self.chapter_list = QListWidget()
        self.chapter_list.setObjectName('chapterList')
        self.chapter_list.setFixedHeight(170)
        chapter_layout.addWidget(self.chapter_list)
        use_chapters = QPushButton('使用勾选章节')
        use_chapters.setObjectName('applyChapters')
        use_chapters.clicked.connect(self.apply_chapters)
        chapter_layout.addWidget(use_chapters, 0, Qt.AlignRight)
        self.chapter_area.hide()
        self.build_key_area()

        # 4. Divider + Task Header + Glossary link + Editorial Task Card Feed
        divider = QFrame(); divider.setObjectName('editorialDivider'); divider.setFixedHeight(1)
        advanced.addSpacing(2); advanced.addWidget(divider); advanced.addSpacing(2)

        task_head = QHBoxLayout(); task_head.setContentsMargins(0, 0, 0, 0)
        self.task_heading = QLabel('任务记录 · 0')
        task_head.addWidget(self.task_heading)
        task_head.addStretch()
        self.glossary_button = QPushButton('术语表 ↗')
        self.glossary_button.setObjectName('amberLink')
        self.glossary_button.setAccessibleName('打开术语表')
        self.glossary_button.clicked.connect(self.open_glossary)
        task_head.addWidget(self.glossary_button)
        advanced.addLayout(task_head)

        self.table = TaskCardList(self.host)
        self.table.setFixedHeight(196)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.task_context_menu)
        self.table.itemSelectionChanged.connect(self.show_details)
        self.table.itemDoubleClicked.connect(lambda *_: self.details())
        advanced.addWidget(self.table)
        self.details_area = QWidget(self)
        details_layout = QVBoxLayout(self.details_area)
        details_layout.setContentsMargins(0,0,0,0)
        details_layout.setSpacing(spaced(6))
        self.details_text = QPlainTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setFixedHeight(300)
        details_layout.addWidget(self.details_text)
        detail_actions = QHBoxLayout()
        detail_actions.setSpacing(8)
        self.detail_buttons={}
        for label,kind in [('打开输出文件夹','output'),('打开诊断与快照','diagnostics')]:
            button = QPushButton(label)
            button.setObjectName('taskDetailAction')
            self.detail_buttons[kind]=button
            button.clicked.connect(lambda _=False,k=kind:self.open_task_directory(k))
            detail_actions.addWidget(button,0,Qt.AlignLeft)
        detail_actions.addStretch()
        details_layout.addLayout(detail_actions)
        self.details_notice=QLabel()
        self.details_notice.setTextFormat(Qt.PlainText)
        self.details_notice.setWordWrap(True)
        self.details_notice.hide()
        details_layout.addWidget(self.details_notice)
        self.details_area.hide()

        self.advanced.hide()
        self.board.changed.connect(self.board_changed)
        self.board.selectionChanged.connect(self.board_selection_changed)
        self.board.rejected.connect(self.message.setText)
        saved = {item['path']:item for item in self.preferences.get('board',[]) if isinstance(item,dict) and 'path' in item}
        self._restoring_board = True
        self.board.add_paths(list(saved),saved=saved)
        self._restoring_board = False
        self.refresh_style()

    def refresh_style(self):
        if not self.embedded:
            return
        t = self.host.theme
        style_key = (self.host.theme_name, self.host.font_family, self.host.font_size, self.host.font_bold)
        if style_key != getattr(self, '_panel_style_key', None):
            from .classic_widgets import native_font, classic_title_font
            font = native_font(self.host.font_family, max(1, self.host.font_size - 1))
            self.setStyleSheet(f'QWidget {{background:transparent;color:{t["fg"]};}}')
            self.setFont(font)
            heading = classic_title_font()
            self.title_label.setFont(heading)
            self.fit_submission_row()
            # Optical inset: CJK ink starts inside its layout box. The right pixel
            # compensates the row's left outset, keeping the input's x unchanged.
            self.scope_label.setContentsMargins(0, 0, 1, 1)
            self.scope_label.setStyleSheet(f'color:{t["sub"]};background:transparent;')
            self.draft_label.setStyleSheet(f'color:{t["sub"]};background:transparent;')
            self._panel_style_key = style_key
            for item in self.board.entries.values():
                item.refresh_geometry()
                item.update()
        self.title_label.update()
        self.selection.update()
        self.mode.update()
        self.paper_stack.update()
        self.board.viewport().update()

    def fit_submission_row(self):
        if not self.embedded or not hasattr(self, 'draft_label') or getattr(self, '_fitting_submission', False):
            return
        fit_key = (self.width(), self.host.font_family, self.host.font_size)
        if fit_key == getattr(self, '_submission_fit_key', None):
            return
        self._fitting_submission = True
        try:
            from .classic_widgets import native_font
            size = max(7, self.host.font_size - 2)
            while True:
                font = native_font(self.host.font_family, size)
                metrics = QFontMetrics(font)
                label = metrics.horizontalAdvance('范围') + 1
                draft = metrics.horizontalAdvance('定稿')
                width = max(metrics.horizontalAdvance(text) for text, _ in FINAL_OPTIONS) + 30
                if label + draft + width + 30 + 24 + 16 + 10 <= self.width() or size <= 7:
                    break
                size -= 1
            for widget in (self.selection, self.scope_label, self.draft_label, self.mode):
                widget.setFont(font)
            self.scope_label.setFixedWidth(label)
            self.draft_label.setFixedWidth(draft)
            self.mode.setFixedWidth(width)
            self._submission_fit_key = fit_key
        finally:
            self._fitting_submission = False

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit_submission_row()

    def open_glossary(self):
        if not open_glossary_file(CONFIG_ROOT):
            self.message.setText('无法打开术语表文件，请检查 config/glossary.tsv。')

    def command(self, arguments, callback):
        return run_task_cli(self, ENGINE, STATE, PRODUCT_ROOT, CONFIG_ROOT, arguments, callback)

    def add_files(self, paths):
        if self.embedded:
            self.board.add_paths(paths)
            return
        rejected = []
        for value in paths:
            path = Path(value)
            if not path.is_file() or path.suffix.lower() not in FORMATS:
                rejected.append(path.name)
            elif str(path.resolve()) not in self.files:
                self.files.append(str(path.resolve()))
        self.render_files()
        if rejected:
            self.message.setText('未加入不支持的文件：'+'、'.join(rejected))
        elif self.files:
            self.message.setText(f'已选 {len(self.files)} 份文档，确认范围后开始。' if self.embedded else
                                 f'已选择 {len(self.files)} 份文档；相同范围会应用于全部选中文档。')

    def render_files(self):
        if self.embedded:
            return
        self.drop.clear()
        for path in self.files:
            self.drop.addItem(Path(path).name if self.embedded else path)
            item = self.drop.item(self.drop.count()-1)
            item.setData(Qt.UserRole, path)
            item.setToolTip(path)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self,'选择文档',self.preferences.get('input_dir',desktop_path()),
                     '文档 (*.pdf *.epub *.md *.txt *.doc *.docx);;所有文件 (*)')
        if paths:
            self.preferences['input_dir'] = str(Path(paths[0]).parent)
            self.add_files(paths)

    def remove_files(self):
        if self.embedded:
            self.board.remove_paths(self.board.selected_paths())
            return
        selected = {item.data(Qt.UserRole) or item.text() for item in self.drop.selectedItems()}
        self.files = [path for path in self.files if path not in selected]
        self.render_files()

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self,'保存位置',self.output.text())
        if path:
            self.output.setText(path)
            self.output.setToolTip(path)
            self.output.setCursorPosition(0)
            self.output.update()

    def sync_options(self):
        archive = (self.mode.currentData() or self.preferences.get('mode','translate')) == 'archive'
        if self.embedded:
            self.language.setEnabled(True)
            self.repair.setEnabled(True)
            mode=self.mode.currentData() or self.preferences.get('mode','translate')
            if self._last_mode!=mode:
                self._last_mode=mode
                self.repair.blockSignals(True)
                self.repair.setChecked(self._repair_by_mode[mode])
                self.repair.blockSignals(False)
                if archive and self.repair.isChecked() and self.language.currentData() not in ('en','other'):
                    self.language.setCurrentIndex(self.language.findData('en'))
            elif archive and self.language.currentData() not in ('en','other') and self.repair.isChecked():
                self.repair.blockSignals(True);self.repair.setChecked(False);self.repair.blockSignals(False)
                self._repair_by_mode['archive']=False
            self.repair.setToolTip('')
            self.start_button.setAccessibleName('开始批量归档' if archive else '开始批量翻译')
            self.start_button.setToolTip('')
            self.mode.setToolTip('')
            self.language.setToolTip('')
            return
        self.language.setEnabled(archive)
        enabled = archive and self.language.currentData() in ('en','other')
        self.repair.setEnabled(enabled)
        if not enabled:
            self.repair.setChecked(False)
        if self.embedded:
            self.start_button.setAccessibleName('开始批量归档' if archive else '开始批量翻译')
            self.start_button.setToolTip('')

    def repair_changed(self,checked):
        mode=self.mode.currentData() or self.preferences.get('mode','translate')
        self._repair_by_mode[mode]=bool(checked)
        if checked and mode=='archive' and self.language.currentData() not in ('en','other'):
            self.language.setCurrentIndex(self.language.findData('en'))

    def add_repair_arguments(self,arguments,*,mode=None,repair=None):
        if self.embedded and not self.cleanup.isChecked():arguments.append('--keep-task-data')
        mode=mode or self.mode.currentData()
        repair=self.repair.isChecked() if repair is None else repair
        if mode=='archive' and repair:arguments.append('--repair')
        elif mode in ('translate','chinese') and not repair:arguments.append('--no-ocr-repair')

    def save_preferences(self):
        from .model import atomic_json
        PREFERENCES.parent.mkdir(parents=True,exist_ok=True)
        self.preferences.update(output=self.output.text(),language=self.language.currentData())
        if not self.embedded:self.preferences.update(mode=self.mode.currentData(),selection=self.selection.text().strip() or 'all')
        if self.embedded:self.preferences['cleanup_success']=self.cleanup.isChecked()
        atomic_json(PREFERENCES,self.preferences)

    def board_changed(self):
        self.files=list(self.board.entries)
        if getattr(self,'_restoring_board',False):
            return
        self.preferences['board']=self.board.snapshot()
        try:
            self.save_preferences()
        except OSError as error:
            self.message.setText('看板设置保存失败：'+str(error))

    def board_selection_changed(self):
        selected=self.board.selected_paths()
        scopes={self.board.entries[p].data['scope'] for p in selected}
        formats={self.board.entries[p].data['final_format'] for p in selected}
        self.selection.blockSignals(True)
        self.selection.setText(next(iter(scopes)) if len(scopes)==1 else '' if scopes else self.board.default_scope)
        self.selection.setPlaceholderText('多种范围' if len(scopes)>1 else '全文')
        self.selection.blockSignals(False)
        self.mode.blockSignals(True)
        value=next(iter(formats)) if len(formats)==1 else None if formats else self.board.default_final_format
        self.mode.setCurrentIndex(self.mode.findData(FORMAT_MODE[value]) if value in FORMAT_MODE else -1)
        self.mode.blockSignals(False);self.sync_options();self.mode.update()

    def draft_changed(self,*_):
        mode=self.mode.currentData()
        if mode not in FINAL_FORMAT:return
        selected=self.board.selected_paths();value=FINAL_FORMAT[mode]
        if not selected:
            self.preferences['mode']=mode;self.board.default_final_format=value
        for path in selected or list(self.board.entries):
            item=self.board.entries[path]
            if item.data['final_format']!=value:item.data.update(final_format=value,task_id='',status='');item.update()
        self.sync_options();self.board_changed()

    def save_selected_scope(self,value):
        selected=self.board.selected_paths()
        scope=value.strip() or 'all'
        if not selected:self.preferences['selection']=scope;self.board.default_scope=scope
        for path in selected or list(self.board.entries):
            item=self.board.entries[path]
            if item.data['scope']!=scope:
                item.data.update(scope=scope,task_id='',status='')
                item.update()
        self._scope_save_timer.start()

    def submit_board(self):
        if self._scope_save_timer.isActive():
            self._scope_save_timer.stop()
            self.board_changed()
        if self.action_process or getattr(self,'_board_plan',None):
            return
        if not self.board.entries:
            return
        selected=set(self.board.selected_paths())
        targets=[(path,item) for path,item in self.board.entries.items() if not selected or path in selected]
        if not _is_valid_output_dir(self.output.text()):
            self.message.setText('保存文件夹不存在，请在翻译设置中选择。')
            for _,item in targets:
                item.data['status']='failed';item.setToolTip(self.message.text());item.update()
            return
        try:
            self.board_changed()
        except OSError:
            return
        groups={}
        needs_online = any(
            item.data['final_format'] != 'original' or self._repair_by_mode.get(FORMAT_MODE[item.data['final_format']], False)
            for _, item in targets
        )
        try:
            ms = self.model_settings()
            profile = ms.active_profile() if needs_online else ms.active_profile_optional()
        except (OSError,ValueError) as error:
            self.message.setText(str(error));return
        resumable={row['id']:row for row in self.rows if row['status'] in ('failed','partial','paused','blocked')}
        self._board_plan=[]
        self._board_settings={}
        for path,item in targets:
            fmt=item.data['final_format']
            mode=FORMAT_MODE[fmt];repair=self._repair_by_mode[mode]
            settings=[fmt,self.output.text(),self.language.currentData(),repair,item.data['scope'],self.cleanup.isChecked()]
            self._board_settings[path]=settings
            previous=resumable.get(item.data.get('task_id'))
            same_service=previous and (previous['spec'].get('service') or self.model_settings().default_profile())==profile
            if same_service and item.data.get('settings')==settings:
                self._board_plan.append(['resume',item.data['task_id']])
            else:
                groups.setdefault((item.data['scope'],fmt,repair),[]).append(path)
        for (scope,fmt,repair),paths in groups.items():
            args=['submit',*paths,'--mode','translate','--final-format',fmt,'--selection',scope,
                  '--output-dir',self.output.text(),'--language',self.language.currentData(),'--force']
            self.add_repair_arguments(args,mode=FORMAT_MODE[fmt],repair=repair)
            self._board_plan.append(args)
        self.next_board_submission()

    def next_board_submission(self):
        if not self._board_plan:
            self.action_process=None
            self.refresh()
            return
        arguments=self._board_plan.pop(0)
        self._submitting_paths=[p for p in arguments[1:] if p in self.board.entries]
        process=self.command(arguments,self.board_submitted)
        self.action_process=process
        if process is None:
            self._board_plan=[]

    def record_board_tasks(self,result):
        if result.get('error'):
            self.message.setText(result['error'])
            for path in getattr(self,'_submitting_paths',[]):
                item=self.board.entries.get(path)
                if item:
                    item.data['status']='failed';item.setToolTip(result['error']);item.update()
        for entry in result.get('tasks',[]):
            item=self.board.entries.get(entry['source'])
            if item:
                if entry.get('error'):
                    item.data['status']='failed';item.setToolTip(entry['error']);self.message.setText(entry['error'])
                else:
                    item.data.update(task_id=entry['id'],status=entry['status'],settings=self._board_settings.get(entry['source'],[]))
                    if entry['status']=='complete' and item.data['locked']:
                        item.data['completion_seen']=entry['id']
                item.update()
        self.board_changed()

    def board_submitted(self,result):
        self.action_process=None
        self.record_board_tasks(result)
        self.next_board_submission()

    def reconcile_board(self):
        rows={row['id']:row for row in self.rows}
        remove=[];changed=False;newly_completed=[]
        for path,item in self.board.entries.items():
            row=rows.get(item.data.get('task_id'))
            if not row:
                if '_progress' in item.data:
                    item.data.pop('_progress',None);item.update()
                continue
            if row['spec'].get('mode')=='translate' and 'ocr_repair' not in row['spec']:
                settings=item.data.get('settings')
                if isinstance(settings,list) and len(settings)==5 and not settings[3]:
                    settings[3]=True;changed=True
            if item.data.get('status')!=row['status']:
                item.data['status']=row['status'];changed=True
            ratio,progress_summary=compute_task_progress(row,STATUS,STAGE)
            item.data['_progress']=ratio
            tooltip=f'{path}\n{progress_summary}'
            if row.get('error'):
                tooltip+='\n'+row['error']
            item.setToolTip(tooltip)
            item.update()
            if row['status']=='complete' and item.data.get('completion_seen')!=row['id']:
                item.data['completion_seen']=row['id'];changed=True
                newly_completed.append(row)
                if not item.data['locked']:remove.append(path)
        if remove:
            self.board.remove_paths(remove)
        elif changed:
            self.board_changed()
        if self._initial_reconcile_done and newly_completed and hasattr(self,'host'):
            last=newly_completed[-1]
            if len(newly_completed)==1:
                label=f'《{Path(last["source"]).stem}》已完成'
            else:
                label=f'已完成 {len(newly_completed)} 份译稿'
            self.host.notice(label,undo=False,duration=6000,
                             undo_action=lambda target=last:open_translation_output(target),
                             undo_label='打开')
        self._initial_reconcile_done=True

    def submit(self):
        if self.embedded:
            self.submit_board()
            return
        if self.action_process:
            return
        if not self.files:
            self.message.setText('请先拖入或选择文档。')
            return
        if not _is_valid_output_dir(self.output.text()):
            self.message.setText('请选择存在的保存文件夹。')
            return
        try:
            self.save_preferences()
        except OSError as error:
            self.message.setText('设置保存失败：'+str(error))
            return
        arguments = ['submit',*self.files,'--mode','translate','--final-format',FINAL_FORMAT[self.mode.currentData()],
                     '--selection',self.selection.text().strip() or 'all','--output-dir',self.output.text(),
                     '--language',self.language.currentData()]
        if self.repair.isChecked():
            arguments.append('--repair')
        self.message.setText('正在检查文件并提交任务…')
        self.action_process = self.command(arguments,self.submitted)

    def submitted(self, result):
        if self.embedded:
            self.action_process=None
            self.record_board_tasks(result)
            self.refresh()
            return
        self.action_process = None
        if result.get('error'):
            self.message.setText(result['error'])
        else:
            entries = result.get('tasks',[])
            failures = [item for item in entries if item.get('error')]
            added = sum(bool(item.get('added')) for item in entries)
            existing = sum('error' not in item and not item.get('added') for item in entries)
            self.message.setText(f'新增 {added} 项；已有任务 {existing} 项，可选中继续或新版本重做。'+
                                 ('\n'+'；'.join(Path(item['source']).name+'：'+item['error'] for item in failures) if failures else ''))
            self.files = [item['source'] for item in failures]
            self.render_files()
        self.refresh()

    def selected(self):
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def refresh(self):
        self.task_monitor.refresh()

    def refresh_model_status_card(self):
        if not hasattr(self, 'model_card'):
            return
        try:
            backend = self.model_settings()
            data = backend.read_settings()
            selected = data.get('selected', 'deepseek')
            preset = next((item for item in backend.catalog() if item['id'] == selected), None)
            profile = backend.profile_for(selected, data)
            provider_name = preset['name'] if preset else selected
            model_id = profile.get('model', '')
            if preset and model_id == preset.get('model') and preset.get('model_name'):
                model_label = preset['model_name']
            else:
                model_label = model_id or '未设置模型'
            title = model_label if provider_name.lower() in model_label.lower() else f'{provider_name} · {model_label}'
            try:
                backend.resolve_key(profile)
                key_saved = True
            except ValueError:
                key_saved = False
            self.model_card.set_status(title, key_saved)
        except (OSError, ValueError):
            self.model_card.set_status('点击配置模型', False)

    def refreshed(self, result):
        if result.get('error'):
            self.message.setText(result['error'])
            return
        rows = result['tasks']
        if rows == self.rows:
            if self.embedded:
                self.reconcile_board()
            return
        selected = (self.selected() or {}).get('id')
        self.rows = rows
        if self.embedded:
            cards = []
            for row in self.rows:
                details = row.get('details') or {}
                ratio, progress_summary = compute_task_progress(row, STATUS, STAGE)
                scope_desc = row['spec'].get('description') or '全文'
                fmt = row['spec'].get('final_format', 'original' if row['spec'].get('mode') == 'archive' else 'bilingual')
                fmt_label = dict((FINAL_FORMAT[v], t) for t, v in FINAL_OPTIONS).get(fmt, '双语')
                stage_text = STAGE.get(row.get('stage', ''), row.get('stage', ''))
                if details.get('total'):
                    meta = f"{scope_desc} · {stage_text} {details.get('done', 0)}/{details['total']}"
                else:
                    meta = f"{scope_desc} · {fmt_label}"
                if row['status'] == 'running' and row.get('pause'):
                    badge = '暂停中'
                elif row['status'] == 'running' and ratio is not None:
                    badge = f'{round(ratio * 100)}%'
                else:
                    badge = STATUS.get(row['status'], row['status'])
                tip = f"{row['source']}\n{progress_summary}" + (f"\n{row['error']}" if row.get('error') else '')
                cards.append({
                    'id': row['id'],
                    'name': Path(row['source']).name,
                    'meta': meta,
                    'badge': badge,
                    'status': row['status'],
                    'progress': ratio,
                    'tooltip': tip,
                })
            self.task_heading.setText(f'任务记录 · {len(self.rows)}')
            self.table.set_tasks(cards, selected_id=selected)
        else:
            self.table.blockSignals(True)
            self.table.setRowCount(len(self.rows))
            for i, row in enumerate(self.rows):
                details = row['details']
                progress = f" {details.get('done', 0)}/{details['total']}" if details.get('total') else ''
                values = [Path(row['source']).name + (' · ' + row['spec']['description'] if row['spec']['description'] else ''),
                          '正在保存并暂停' if row['status'] == 'running' and row['pause'] else STATUS.get(row['status'], row['status']),
                          STAGE.get(row['stage'], row['stage']) + progress]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(i, column, item)
                if row['id'] == selected:
                    self.table.selectRow(i)
            self.table.blockSignals(False)
            if self.rows and not selected:
                self.table.selectRow(0)
        active = sum(row['status'] in ('queued','running') for row in self.rows)
        issues = sum(row['status'] in ('failed','partial','blocked') for row in self.rows)
        summary = f'翻译：{active} 项处理中' if active else f'翻译：{issues} 项需处理' if issues else '翻译任务已保存，可打开结果'
        if self.rows and summary != self._last_summary:
            self._last_summary = summary
            self.taskSummary.emit(summary)
        if self.embedded:
            self.reconcile_board()
            self.update_compact_status()

    def show_details(self):
        if self.embedded:
            self.update_compact_status()
            if self.details_area.isVisible():
                self.details_text.setPlainText(self.detail_text())
            return
        row = self.selected()
        if row:
            self.message.setText(row['error'] or '保存位置：'+row['output'])

    def update_compact_status(self):
        row=self.selected()
        if row:
            self.message.setText(row['error'] or STATUS.get(row['status'],row['status'])+' · '+Path(row['source']).name)

    def detail_text(self,row=None):
        row = row or self.selected()
        if not row:
            return ''
        warnings = '\n'.join(row['details'].get('warnings',[]))
        spec=row['spec']
        repair=spec.get('ocr_repair',True) if spec.get('mode','translate')=='translate' else spec.get('repair',False)
        model=(spec.get('service') or {}).get('model',spec.get('model','deepseek-flash'))
        fmt=spec.get('final_format','original' if spec.get('mode')=='archive' else 'bilingual')
        label=dict((FINAL_FORMAT[value],text) for text,value in FINAL_OPTIONS).get(fmt,'双语')
        coverage=row['details']
        check_line=(f"完整性检查：已核对 {coverage.get('coverage_checked',0)}/{coverage.get('coverage_expected',0)} 段\n"
                    if coverage.get('coverage_complete') else '完整性检查：仍有正文需要处理\n' if 'coverage_complete' in coverage else '')
        if fmt=='original' and not repair:model='未使用在线翻译'
        return (f"原文件：{row['source']}\n范围：{row['spec']['description'] or '全部'}\n输出：{row['output']}\n"
                f"定稿：{label}\n状态：{STATUS.get(row['status'])}\n{check_line}模型：{model}\nAI修复OCR扫描结果：{'开启' if repair else '关闭'}\n任务数据：{row['details'].get('cleanup_note','完成后自动清理' if spec.get('cleanup_success',False) else '保留')}\n\n{row['error']}\n{warnings}\n\n任务编号：{row['id']}\n"
                '续跑使用提交时的文件快照、术语和模型；新版本重做使用当前文件、术语与模型设置。')

    def open_task_directory(self, kind, row=None, dialog=None):
        if row is None:row = getattr(self,'_details_row',None) if self.embedded else self.selected()
        if not row:return
        path = Path(row['output']).parent if kind=='output' else STATE/'tasks'/row['id']
        if path.is_dir():
            message='' if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))) else '无法打开文件夹，请检查访问权限。'
        elif kind=='diagnostics':
            cleaned=row.get('details',{}).get('cleanup')=='done'
            message=('该任务完成后已自动清理，诊断日志和源文件快照已删除。' if cleaned else
                     '该任务的诊断与快照文件夹不存在，可能已被清理或移走。')
            message+='原文件和最终文稿不受影响。'
        else:
            message='输出文件夹不存在，可能已被移动或删除。'
        if self.embedded:
            self.details_notice.setText(message);self.details_notice.setVisible(bool(message))
            if self.aux_dialog is not None and self.aux_dialog.body is self.details_area:self.aux_dialog.refit()
        elif message:
            QMessageBox.information(dialog or self,'任务详情',message)

    def style_menu(self,menu):
        from .classic_widgets import editorial_palette
        pal=editorial_palette(self.host.theme_name)
        menu.setFont(self.font())
        menu.setStyleSheet(f'''QMenu {{background:{pal['surface']};color:{pal['fg']};border:1px solid {pal['border']};padding:4px;}}
            QMenu::item {{padding:5px 14px;border-radius:4px;}}
            QMenu::item:selected {{background:{pal['tint']};color:{pal['amber']};}}
            QMenu::item:disabled {{color:{pal['sub']};}}
            QMenu::separator {{height:1px;background:{pal['soft']};margin:4px 6px;}}''')

    def source_path(self,row):
        source=Path(row['source'])
        return source if source.is_file() else Path(row.get('spec',{}).get('snapshot',row['source']))

    def open_history_source(self,row):
        source=self.source_path(row)
        if source.is_file():QDesktopServices.openUrl(QUrl.fromLocalFile(str(source)))

    def build_task_menu(self,row):
        menu=QMenu(self.table)
        self.style_menu(menu)
        def action(label,key,callback,enabled=True):
            item=menu.addAction(label,callback);item.setData(key);item.setEnabled(enabled);return item
        action('查看原文','source',lambda:self.open_history_source(row),self.source_path(row).is_file())
        if Path(row['source']).suffix.lower()=='.epub':
            action('选择 EPUB 章节…','chapters',lambda:self.choose_task_chapters(row),Path(row['source']).is_file())
        menu.addSeparator()
        status=row['status'];idle=not bool(self.action_process)
        action('暂停','pause',lambda:self.task_action('pause',row['id']),idle and status in ('queued','running'))
        action('继续','resume',lambda:self.task_action('resume',row['id']),idle and status in ('paused','blocked'))
        action('重试','retry',lambda:self.task_action('resume',row['id']),idle and status in ('failed','partial'))
        action('新版本重做','redo',lambda:self.redo_task(row),idle and status not in ('queued','running'))
        action('删除记录','delete',lambda:self.task_action('delete',row['id']),idle and status not in ('queued','running'))
        menu.addSeparator()
        action('详情','details',lambda:self.details(row))
        action('打开输出文件夹','folder',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(row['output']).parent))))
        return menu

    def task_context_menu(self,position):
        index=self.table.indexAt(position)
        if index.isValid() and index.row()<len(self.rows):
            self.table.selectRow(index.row())
            menu=self.build_task_menu(self.rows[index.row()])
            menu.exec(self.table.viewport().mapToGlobal(position))
            menu.deleteLater()

    def choose_task_chapters(self,row):
        self.board.add_paths([row['source']])
        self.board.scene().clearSelection()
        item=self.board.entries.get(row['source'])
        if item:item.setSelected(True)
        self.inspect_source()

    def scope_context_menu(self,position):
        menu=self.selection.createStandardContextMenu()
        self.style_menu(menu)
        selected=self.board.selected_paths()
        if len(selected)==1 and Path(selected[0]).suffix.lower()=='.epub':
            menu.addSeparator();menu.addAction('选择 EPUB 章节…',self.inspect_source)
        menu.exec(self.selection.mapToGlobal(position));menu.deleteLater()

    def open_auxiliary(self,title,body,width):
        self.close_auxiliary()
        from .translation_widgets import TranslationAuxiliary
        dialog=TranslationAuxiliary(self,title,body,width)
        self.aux_dialog=dialog
        dialog.finished.connect(lambda:self.auxiliary_finished(dialog))
        from .classic_dialogs import place
        place(dialog,self.host)
        dialog.show()
        dialog.activateWindow()
        self.host.sync_dialog_controls()

    def auxiliary_finished(self,dialog):
        self.model_animation.stop()
        self.model_fields.setMaximumHeight(16777215);self.model_fields.setVisible(self.model_options.isChecked())
        self.model_effect.setOpacity(1.)
        if dialog.body is self.key_area:
            self.key_entry.clear();self._provider_drafts={}
        if self.aux_dialog is dialog:self.aux_dialog=None
        self.host.sync_dialog_controls()

    def close_auxiliary(self):
        if self.aux_dialog is not None:self.aux_dialog.close_immediately()

    def history_action(self, name):
        row = self.selected()
        if row:self.task_action(name,row['id'])

    def task_action(self,name,task_id):
        if not self.action_process:
            if name=='delete':self._deleting_task=task_id
            self.action_process=self.command([name,task_id],self.action_finished)

    def action_finished(self, result):
        self.action_process = None
        deleted=getattr(self,'_deleting_task',None);self._deleting_task=None
        if deleted and not result.get('error') and self.embedded:
            for item in self.board.entries.values():
                if item.data.get('task_id')==deleted:
                    for key in ('task_id','status','settings'):item.data.pop(key,None)
                    item.update()
            self.board_changed()
        self.message.setText(result.get('error','请求已提交。暂停会等待正在处理的页面或请求保存完成。'))
        self.refresh()

    def pause(self):
        self.history_action('pause')

    def resume(self):
        self.history_action('resume')

    def redo(self):
        self.redo_task(self.selected())

    def redo_task(self,row):
        if not row or self.action_process:
            return
        if row['status'] in ('queued','running'):
            self.message.setText('此任务正在处理，请先等待完成或暂停。')
            return
        spec = row['spec']
        scope = 'all' if spec['selected'] is None else ','.join(str(i+1) for i in spec['selected'])
        # Use the original source so updated content becomes a new version.
        arguments = ['submit',row['source'],'--mode',spec['mode'],'--selection',scope,
                     '--output-dir',str(Path(row['output']).parent),'--language',spec['language'],'--force']
        arguments+=['--final-format',spec.get('final_format','original' if spec['mode']=='archive' else 'bilingual')]
        if spec['repair']:
            arguments.append('--repair')
        if spec['mode']=='translate' and not spec.get('ocr_repair',True):
            arguments.append('--no-ocr-repair')
        if not spec.get('cleanup_success',True):arguments.append('--keep-task-data')
        if self.embedded:
            fmt=spec.get('final_format','original' if spec['mode']=='archive' else 'bilingual')
            repair=spec.get('repair',False) if fmt=='original' else spec.get('ocr_repair',True)
            self._board_settings[row['source']]=[fmt,str(Path(row['output']).parent),spec['language'],repair,scope,spec.get('cleanup_success',True)]
        self.action_process = self.command(arguments,self.submitted)

    def open_result(self):
        row = self.selected()
        if not row:
            return
        target = Path(row['output'])
        partial = target.with_name(target.stem+'-未完成.md')
        path = target if target.exists() else partial
        if path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            self.message.setText('当前尚未生成文稿，或文件已移走。可在详情中打开输出文件夹。')

    def details(self,row=None):
        row = row or self.selected()
        if not row:
            return
        if self.embedded:
            self.details_text.setPlainText(self.detail_text(row))
            self._details_row=row
            self.details_notice.clear();self.details_notice.hide()
            self.detail_buttons['diagnostics'].setEnabled(True)
            self.open_auxiliary('任务详情',self.details_area,282)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('任务详情')
        dialog.resize(360,460)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(self.detail_text(row))
        layout.addWidget(text)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for label,kind in [('打开输出文件夹','output'),('打开诊断与快照','diagnostics')]:
            button = QPushButton(label)
            button.setFixedWidth(button.fontMetrics().horizontalAdvance(label)+8)
            button.clicked.connect(lambda _=False,k=kind,r=row,d=dialog:self.open_task_directory(k,row=r,dialog=d))
            actions.addWidget(button,0,Qt.AlignLeft)
        actions.addStretch()
        layout.addLayout(actions)
        dialog.exec()

    def inspect_source(self):
        if not self.files or self.inspection_process:
            return
        if self.embedded:
            selected=self.board.selected_paths()
            path=selected[0] if selected else self.files[0]
        else:
            item = self.drop.currentItem()
            path = (item.data(Qt.UserRole) or item.text()) if item else self.files[0]
        self.inspection_process = self.command(['inspect',path],lambda result:self.inspected(path,result))

    def inspected(self, path, result):
        self.inspection_process = None
        if result.get('error'):
            self.message.setText(result['error'])
            return
        if 'chapters' in result:
            if self.embedded:
                self.chapter_list.clear()
                selected = self.selection.text().split(',')
                for chapter in result['chapters']:
                    self.chapter_list.addItem(f"{chapter['number']}. {'  '*chapter['depth']}{chapter['title']}")
                    item = self.chapter_list.item(self.chapter_list.count()-1)
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked if str(chapter['number']) in selected else Qt.Unchecked)
                self.open_auxiliary('选择 EPUB 章节',self.chapter_area,410)
                return
            dialog = QDialog(self)
            dialog.setWindowTitle('勾选 EPUB 章节')
            dialog.resize(550,460)
            layout = QVBoxLayout(dialog)
            layout.addWidget(QLabel('父项不会自动包含子章节；可分别勾选。'))
            listing = QListWidget()
            for chapter in result['chapters']:
                listing.addItem(f"{chapter['number']}. {'  '*chapter['depth']}{chapter['title']}")
                item = listing.item(listing.count()-1)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
            layout.addWidget(listing)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            if dialog.exec() == QDialog.Accepted:
                checked = [str(i+1) for i in range(listing.count()) if listing.item(i).checkState()==Qt.Checked]
                if checked:
                    self.selection.setText(','.join(checked))
        else:
            if 'pages' in result:
                self.message.setText(f"PDF 共 {result['pages']} 页；请使用包含封面的文件页序。")
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def apply_chapters(self):
        checked = [str(i+1) for i in range(self.chapter_list.count())
                   if self.chapter_list.item(i).checkState()==Qt.Checked]
        if checked:
            self.selection.setText(','.join(checked))
            if self.embedded:
                self.save_selected_scope(self.selection.text())
            self.chapter_area.hide()
            if self.embedded:self.close_auxiliary()
            self.message.setText('已选择 '+str(len(checked))+' 个章节。')
        else:
            self.message.setText('请至少选择一个章节。')

    def model_settings(self):
        if not hasattr(self,'_model_settings'):
            import importlib.util
            spec=importlib.util.spec_from_file_location('translation_model_settings',ENGINE/'model_settings.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            self._model_settings=module
        return self._model_settings

    def build_key_area(self):
        from .classic_dialogs import FontFamilyPicker
        self.key_area=QWidget(self)
        from .interaction_motion import spaced
        layout=QVBoxLayout(self.key_area);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
        layout.setAlignment(Qt.AlignTop)
        def key_row(widget,alignment=Qt.AlignmentFlag(0)):
            if layout.count():layout.addSpacing(spaced(5))
            policy=widget.sizePolicy();policy.setVerticalPolicy(QSizePolicy.Fixed);widget.setSizePolicy(policy)
            layout.addWidget(widget,0,alignment)
        def field_lbl(text):
            lbl=QLabel(text);lbl.setObjectName('fieldLabel');return lbl
        key_row(field_lbl('服务厂商'))
        self.provider_picker=FontFamilyPicker(populate_fonts=False)
        self.provider_picker.setAccessibleName('服务厂商')
        for item in self.model_settings().catalog():
            if item['id'] not in ('doubao','baidu','hunyuan'):self.provider_picker.addItem(item['name'],item['id'])
        key_row(self.provider_picker)
        key_row(field_lbl('API Key'))
        self.key_entry=QLineEdit();self.key_entry.setEchoMode(QLineEdit.Password);self.key_entry.setMinimumWidth(0)
        key_row(self.key_entry)
        self.provider_note=QLabel();self.provider_note.setObjectName('fieldNote');self.provider_note.setWordWrap(True);key_row(self.provider_note)
        self.model_options=QPushButton('▸ 自定义模型与接口');self.model_options.setObjectName('modelOptions')
        self.model_options.setCheckable(True)
        key_row(self.model_options,Qt.AlignLeft)
        self.model_fields=QWidget();fields=QVBoxLayout(self.model_fields);fields.setContentsMargins(0,spaced(6),0,0);fields.setSpacing(spaced(4))
        self.model_entry=QLineEdit();self.model_entry.setMinimumWidth(0);self.model_entry.setAccessibleName('模型名称')
        self.endpoint_entry=QLineEdit();self.endpoint_entry.setMinimumWidth(0);self.endpoint_entry.setAccessibleName('接口地址')
        for text,widget in [('模型名称',self.model_entry),('接口地址',self.endpoint_entry)]:
            fields.addWidget(field_lbl(text));fields.addWidget(widget)
        layout.addWidget(self.model_fields)
        self.model_fields.hide()
        self.model_effect=QGraphicsOpacityEffect(self.model_fields);self.model_fields.setGraphicsEffect(self.model_effect)
        self.model_effect.setOpacity(1.);self.model_effect.setEnabled(False)
        self.model_animation=SmoothAnimation(self);self.model_animation.setDuration(170)
        self.model_animation.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.model_animation.valueChanged.connect(self.model_reveal_frame)
        self.model_animation.finished.connect(self.finish_model_reveal)
        self._model_target=False
        self.key_error=QLabel();self.key_error.setObjectName('fieldError');self.key_error.setWordWrap(True);self.key_error.setContentsMargins(0,spaced(6),0,0);self.key_error.hide();layout.addWidget(self.key_error)
        self.save_key_button=QPushButton('保存密钥');self.save_key_button.setObjectName('saveProviderKey')
        self.save_key_button.clicked.connect(lambda:self.save_key(self.key_entry.text()))
        layout.addSpacing(8)
        key_row(self.save_key_button,Qt.AlignRight)
        self.provider_picker.currentIndexChanged.connect(self.provider_changed)
        self.model_options.toggled.connect(self.toggle_model_fields)
        self.model_entry.textEdited.connect(self.update_provider_note)
        self._provider_drafts={};self._editing_provider=None
        self.key_area.hide()

    def toggle_model_fields(self,visible):
        visible=bool(visible)
        if hasattr(self,'model_options'):
            self.model_options.setText('▾ 自定义模型与接口' if visible else '▸ 自定义模型与接口')
        dialog=self.aux_dialog if self.embedded else None
        if dialog is None or not dialog.isVisible():
            self.model_animation.stop();self._model_target=visible
            self.model_fields.setMaximumHeight(16777215);self.model_fields.setVisible(visible);self.model_effect.setOpacity(1.)
            return
        if visible==self._model_target:
            if self.model_animation.state()!=QAbstractAnimation.Running:self.refit_auxiliary()
            return
        self.model_animation.stop();self._model_target=visible
        self._model_start_height=dialog.height()
        self._model_start_section=self.model_fields.height() if self.model_fields.isVisible() else 0
        self._model_start_opacity=self.model_effect.opacity() if self.model_fields.isVisible() else 0.
        self.model_fields.layout().invalidate()
        self._model_end_section=self.model_fields.layout().sizeHint().height() if visible else 0
        self._model_end_height=dialog.fitted_height(exclude=self.model_fields)+self._model_end_section
        # Keep the top rows fixed. The section owns its reveal spacing, so
        # making it visible at height zero does not introduce an instant gap.
        self.model_fields.setMaximumHeight(self._model_start_section);self.model_fields.show()
        self.model_effect.setEnabled(True)
        self.model_effect.setOpacity(self._model_start_opacity)
        dialog.setFixedHeight(self._model_start_height)
        self.model_animation.setStartValue(0.);self.model_animation.setEndValue(1.);self.model_animation.start()

    def model_reveal_frame(self,value):
        if self.aux_dialog is None:return
        t=float(value)
        self.model_fields.setMaximumHeight(round(self._model_start_section+(self._model_end_section-self._model_start_section)*t))
        self.model_effect.setOpacity(self._model_start_opacity+((1. if self._model_target else 0.)-self._model_start_opacity)*t)
        self.aux_dialog.setFixedHeight(round(self._model_start_height+(self._model_end_height-self._model_start_height)*t))

    def finish_model_reveal(self):
        self.model_fields.setMaximumHeight(16777215);self.model_fields.setVisible(self._model_target)
        self.model_effect.setOpacity(1.);self.model_effect.setEnabled(False)
        self.refit_auxiliary()

    def refit_auxiliary(self):
        if self.aux_dialog and self.model_animation.state()!=QAbstractAnimation.Running:self.aux_dialog.refit()

    def provider_changed(self,*_):
        backend=self.model_settings();provider=self.provider_picker.currentData()
        if self._editing_provider:
            self._provider_drafts[self._editing_provider]=(self.model_entry.text(),self.endpoint_entry.text(),self.key_entry.text())
        self._editing_provider=provider
        try:
            data=backend.read_settings()
            profile=backend.profile_for(provider,data)
            model,endpoint,key=self._provider_drafts.get(provider,(profile['model'],profile['base_url'],''))
            self.model_entry.setText(model);self.endpoint_entry.setText(endpoint);self.key_entry.setText(key)
            try:backend.resolve_key(profile);saved=True
            except ValueError:saved=False
            self.key_entry.setPlaceholderText('已设置，留空沿用' if saved else '填写所选厂商的 API Key')
            self.update_provider_note()
            self.key_error.hide()
            self.model_options.setChecked(provider=='custom')
        except (OSError,ValueError) as error:self.key_error.setText(str(error));self.key_error.show()
        self.toggle_model_fields(self.model_options.isChecked())

    def update_provider_note(self,*_):
        preset=next(item for item in self.model_settings().catalog() if item['id']==self.provider_picker.currentData())
        model=self.model_entry.text().strip()
        label=preset.get('model_name',model) if model==preset['model'] else model
        self.provider_note.setText('模型：'+(label or '请展开填写')+('\n'+preset['note'] if preset.get('note') else ''))

    def configure_key(self):
        if not hasattr(self,'key_area'):self.build_key_area()
        self._provider_drafts={};self._editing_provider=None;self.key_entry.clear()
        try:profile=self.model_settings().active_profile()
        except (OSError,ValueError) as error:
            self.message.setText(str(error));return
        self.provider_picker.blockSignals(True)
        self.provider_picker.setCurrentIndex(max(0,self.provider_picker.findData(profile['provider'])))
        self.provider_picker.blockSignals(False);self.provider_changed()
        if self.embedded:
            self.open_auxiliary('模型与密钥',self.key_area,324)
            self.key_entry.setFocus()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('翻译密钥')
        layout = QVBoxLayout(dialog)
        layout.addWidget(self.key_area);self.key_area.show();dialog.resize(340,dialog.sizeHint().height())
        self._key_dialog=dialog
        try:
            dialog.exec()
        finally:
            self._key_dialog=None
            if isValid(self.key_area) and isValid(self):
                layout.removeWidget(self.key_area)
                self.key_area.setParent(self)
                self.key_area.hide()

    def save_key(self, value):
        try:
            self.model_settings().save_profile({'provider':self.provider_picker.currentData(),
                'model':self.model_entry.text(),'base_url':self.endpoint_entry.text()},value)
        except (OSError,ValueError) as error:
            text=str(error) if isinstance(error,ValueError) else '密钥保存失败，请检查 data/settings 目录权限。'
            self.message.setText(text);self.key_error.setText(text);self.key_error.show()
            self.toggle_model_fields(self.model_options.isChecked())
            return
        self.key_entry.clear();self._provider_drafts={}
        self.refresh_model_status_card()
        if self.embedded:
            self.key_area.hide()
            self.close_auxiliary()
        elif getattr(self,'_key_dialog',None):self._key_dialog.accept()
        self.message.setText('已保存副本密钥；服务需处理的任务可继续。')

    def closeEvent(self, event):
        # Short CLI submissions finish before the panel closes; workers are detached.
        if self.action_process and self.action_process.state()!=QProcess.NotRunning:
            self.message.setText('正在提交操作，请稍候再收起。')
            event.ignore()
            return
        event.accept()

    def keyPressEvent(self, event):
        if self.embedded:
            # QDialog's Escape/Return shortcuts must not hide an embedded tool.
            QWidget.keyPressEvent(self,event)
        else:
            super().keyPressEvent(event)

    def shutdown_frontend(self):
        if self._scope_save_timer.isActive():
            self._scope_save_timer.stop()
            if self.embedded:
                self.board_changed()
        self._shutting_down=True
        self.task_monitor.stop()
        for process in list(self.processes):
            if process.state() != QProcess.NotRunning:
                process.terminate()
                process.waitForFinished(1000)
