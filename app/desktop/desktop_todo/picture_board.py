"""Persistent thumbnail board and a temporary, opaque-image lightbox."""
from collections import OrderedDict
from datetime import datetime
import math
import time
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QRectF, QPointF, QRunnable, QSize, QBuffer, QIODevice, QByteArray, QEvent, QEasingCurve, QThreadPool, QTimer, Signal
from PySide6.QtGui import QPainter, QColor, QImage, QImageIOHandler, QImageReader, QPixmap, QFontMetrics
from PySide6.QtWidgets import (QWidget, QLabel, QApplication, QDialog, QPushButton)
from shiboken6 import isValid
from .classic_widgets import ClassicModuleTitle, ClassicIcon, native_font, rgba, text_button_style
from .interaction_motion import native_fades
from .motion_engine import SmoothAnimation
from .picture_ocr import PictureOcrRunner
from .picture_store import PictureStore, EXTENSIONS, MAX_FILE_BYTES
from .model import DataError

def read_image(source, side=None):
    """Read a bounded preview; retain the untouched original bytes in storage."""
    buffer = None
    if isinstance(source, bytes):
        buffer = QBuffer()
        buffer.setData(QByteArray(source))
        buffer.open(QIODevice.ReadOnly)
        reader = QImageReader(buffer)
    else:
        reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    extension = '.' + bytes(reader.format()).decode('ascii', errors='ignore').lower()
    extension = {'.jpeg': '.jpg', '.tiff': '.tif'}.get(extension, extension)
    if extension not in EXTENSIONS or not reader.canRead():
        raise ValueError('无法读取图片，支持 PNG、JPEG、WebP、BMP、GIF 和 TIFF。')
    size = reader.size()
    if side and max(size.width(), size.height()) > side:
        reader.setScaledSize(size.scaled(QSize(side, side), Qt.KeepAspectRatio))
    elif not side and size.width() * size.height() > 24_000_000:
        scale = math.sqrt(24_000_000 / (size.width() * size.height()))
        reader.setScaledSize(QSize(max(1, int(size.width() * scale)), max(1, int(size.height() * scale))))
    image = reader.read()
    if image.isNull():
        raise ValueError('图片无法解码，文件可能已损坏。')
    return image, extension


class PicturePreview(QDialog):
    def __init__(self, board, identifier):
        super().__init__(board.host, Qt.Dialog | Qt.FramelessWindowHint)
        self.board, self.host = board, board.host
        self.identifier = identifier
        self.asset_path = None
        self.pixmap = QPixmap()
        self.zoom = 1.
        self.fit_zoom = 1.
        self.pan = QPointF()
        self.drag_origin = None
        self._ocr_seq = 0
        self._ocr_mode = None
        self._ocr_status = ''
        self._closing = False
        self._finished = False
        self._close_result = QDialog.DialogCode.Rejected
        self.ocr_runner = PictureOcrRunner(self)
        self.ocr_runner.finished.connect(self._on_ocr_finished)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)
        self._open_fade = SmoothAnimation(self, target=self, prop=b'windowOpacity')
        self._open_fade.setDuration(130)
        self._open_fade.setEasingCurve(QEasingCurve.Type.OutQuart)
        self._close_fade = SmoothAnimation(self, target=self, prop=b'windowOpacity')
        self._close_fade.setDuration(100)
        self._close_fade.setEasingCurve(QEasingCurve.Type.InCubic)
        self._close_fade.finished.connect(lambda: self._finish_close(self._close_result))
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModal)
        self.setWindowTitle('图片预览')
        self.setFocusPolicy(Qt.StrongFocus)
        if native_fades():
            self.setWindowOpacity(0.)
        self.setGeometry(self.host.screen().availableGeometry())
        ui_font = native_font(self.host.font_family, max(9, self.host.font_size - 1))
        self.close_button = ClassicIcon('close', '关闭图片预览', self)
        self.ocr_copy_button = QPushButton('提取文字', self)
        self.ocr_todo_button = QPushButton('转为待办', self)
        self.fit_button = QPushButton('适应窗口', self)
        for btn in (self.ocr_copy_button, self.ocr_todo_button, self.fit_button):
            btn.setAutoDefault(False)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(text_button_style(self.theme))
            btn.setFont(ui_font)
        self.ocr_copy_button.clicked.connect(lambda: self._start_ocr('copy'))
        self.ocr_todo_button.clicked.connect(lambda: self._start_ocr('todo'))
        self.fit_button.clicked.connect(self.fit)
        self.close_button.clicked.connect(self.reject)
        try:
            self.load(identifier)
        except (OSError, ValueError, DataError):
            self.deleteLater()
            raise

    @property
    def theme(self):
        return self.host.theme

    def showEvent(self, event):
        self._closing = False
        self._finished = False
        super().showEvent(event)
        if native_fades():
            self._open_fade.stop()
            self.setWindowOpacity(0.)
            self._open_fade.setStartValue(0.)
            self._open_fade.setEndValue(1.)
            self._open_fade.start()

    def _finish_close(self, result):
        if self._finished:
            return
        self._finished = True
        self._ocr_seq += 1
        self._status_timer.stop()
        self._open_fade.stop()
        self._close_fade.stop()
        super().done(result)

    def done(self, result):
        if self._finished:
            return
        if native_fades() and self.isVisible() and not getattr(self.host, '_closing', False):
            if self._closing:
                return
            self._closing = True
            self._close_result = result
            self._open_fade.stop()
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._close_fade.setStartValue(self.windowOpacity())
            self._close_fade.setEndValue(0.)
            self._close_fade.start()
        else:
            self._finish_close(result)

    def closeEvent(self, event):
        event.ignore()
        self.done(QDialog.DialogCode.Rejected)

    def _clear_status(self):
        self._ocr_status = ''
        self.update()

    def _set_status(self, message, duration=3000):
        self._ocr_status = message
        self._status_timer.stop()
        if message and duration > 0:
            self._status_timer.start(duration)
        self.update()

    def _set_ocr_busy(self, busy):
        self.ocr_copy_button.setEnabled(not busy)
        self.ocr_todo_button.setEnabled(not busy)
        self.ocr_copy_button.setText('识别中…' if busy and self._ocr_mode == 'copy' else '提取文字')
        self.ocr_todo_button.setText('识别中…' if busy and self._ocr_mode == 'todo' else '转为待办')
        self._layout_controls()

    def _start_ocr(self, mode):
        if not self.asset_path:
            return
        self._ocr_seq += 1
        self._ocr_mode = mode
        self._set_ocr_busy(True)
        self._set_status('正在离线识别文字…', duration=0)
        self.ocr_runner.start(self._ocr_seq, self.asset_path)

    def _on_ocr_finished(self, seq, text, error):
        if not isValid(self) or seq != self._ocr_seq or self._finished:
            return
        mode = self._ocr_mode
        self._ocr_mode = None
        self._set_ocr_busy(False)
        if error:
            self._set_status(f'识别失败：{error}', duration=4000)
            return
        cleaned = (text or '').strip()
        if not cleaned:
            self._set_status('未识别到文字', duration=2800)
            return
        if mode == 'copy':
            QApplication.clipboard().setText(cleaned)
            count = len(cleaned.replace('\n', ''))
            self._set_status(f'已复制 {count} 字', duration=2800)
        elif mode == 'todo':
            snippet = cleaned[:10000]
            try:
                tid = self.host.store.save(snippet)
            except (OSError, ValueError) as exc:
                self._set_status(f'添加失败：{exc}', duration=4000)
                return
            self.host.auto_slots()
            self.host.rebuild()
            card = next((c for c in self.host.cards if c.task['id'] == tid), None)
            if card is not None:
                card.flash_created()
            self._set_status('已添加到待办', duration=2800)

    def _index_badge(self):
        entries = self.board.store.entries if self.board.store else []
        if len(entries) <= 1:
            return ''
        index = next((i for i, item in enumerate(entries) if item['id'] == self.identifier), -1)
        return f'{index + 1} / {len(entries)}' if index >= 0 else ''

    def load(self, identifier):
        entry = next(item for item in self.board.store.entries if item['id'] == identifier)
        asset = self.board.store.asset(entry)
        image, _ = read_image(asset)
        self.pixmap = QPixmap.fromImage(image)
        self.asset_path = asset
        self.identifier, self.caption = identifier, entry['name']
        self._ocr_seq += 1
        self._ocr_mode = None
        self._set_ocr_busy(False)
        self._clear_status()
        self.fit()

    def image_area(self):
        return QRectF(24, 54, max(1, self.width() - 48), max(1, self.height() - 108))

    def _logical_image_size(self):
        dpr = max(1.0, self.devicePixelRatioF())
        return self.pixmap.width() / dpr, self.pixmap.height() / dpr

    def image_rect(self):
        width, height = self._logical_image_size()
        rect = QRectF(0, 0, width * self.zoom, height * self.zoom)
        rect.moveCenter(self.image_area().center() + self.pan)
        return rect

    def fit(self):
        if self.pixmap.isNull():
            return
        area = self.image_area()
        width, height = self._logical_image_size()
        self.fit_zoom = min(area.width() / max(1.0, width), area.height() / max(1.0, height), 1.0)
        self.zoom = self.fit_zoom
        self.pan = QPointF()
        self.update()

    def _layout_controls(self):
        if not hasattr(self, 'close_button'):
            return
        self.close_button.move(self.width() - 40, 12)
        copy_w = max(72, self.ocr_copy_button.fontMetrics().horizontalAdvance(self.ocr_copy_button.text()) + 18)
        todo_w = max(72, self.ocr_todo_button.fontMetrics().horizontalAdvance(self.ocr_todo_button.text()) + 18)
        right = self.width() - 50
        self.ocr_todo_button.setGeometry(right - todo_w, 10, todo_w, 28)
        self.ocr_copy_button.setGeometry(right - todo_w - 6 - copy_w, 10, copy_w, 28)
        self.fit_button.setGeometry(self.width() - 120, self.height() - 42, 104, 30)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), rgba(self.theme['bg'], .96))
        title_font = native_font(self.host.font_family, self.host.font_size)
        sub_font = native_font(self.host.font_family, max(8, self.host.font_size - 1))
        p.setFont(title_font)
        p.setPen(QColor(self.theme['fg']))
        left_x = 24
        badge = self._index_badge()
        max_right = self.ocr_copy_button.x() - 14
        if badge:
            p.setFont(sub_font)
            badge_w = p.fontMetrics().horizontalAdvance(badge) + 16
            badge_rect = QRectF(left_x, 13, badge_w, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(rgba(self.theme['hover'], 0.9))
            p.drawRoundedRect(badge_rect, 11, 11)
            p.setPen(QColor(self.theme['sub']))
            p.drawText(badge_rect, Qt.AlignCenter, badge)
            left_x += int(badge_w) + 10
        p.setFont(title_font)
        p.setPen(QColor(self.theme['fg']))
        status_reserve = 0
        if self._ocr_status:
            p.setFont(sub_font)
            status_w = p.fontMetrics().horizontalAdvance(self._ocr_status) + 16
            status_rect = QRectF(max_right - status_w, 13, status_w, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(rgba(self.theme['accent'], 0.16))
            p.drawRoundedRect(status_rect, 11, 11)
            p.setPen(QColor(self.theme['accent']))
            p.drawText(status_rect, Qt.AlignCenter, self._ocr_status)
            status_reserve = int(status_w) + 10
            p.setFont(title_font)
            p.setPen(QColor(self.theme['fg']))
        caption_w = max(0, max_right - left_x - status_reserve)
        p.drawText(QRectF(left_x, 8, caption_w, 32), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(self.caption, Qt.ElideMiddle, caption_w))

        p.save()
        area = self.image_area()
        p.setClipRect(area)
        dst = self.image_rect()
        vis = dst.intersected(area)
        if not vis.isEmpty() and not self.pixmap.isNull() and dst.width() > 0 and dst.height() > 0:
            pw, ph = float(self.pixmap.width()), float(self.pixmap.height())
            src = QRectF(
                (vis.left() - dst.left()) / dst.width() * pw,
                (vis.top() - dst.top()) / dst.height() * ph,
                vis.width() / dst.width() * pw,
                vis.height() / dst.height() * ph,
            )
            p.drawPixmap(vis, self.pixmap, src)
        p.restore()

        p.setFont(sub_font)
        pct = f'{round(self.zoom * 100)}%'
        pct_w = p.fontMetrics().horizontalAdvance(pct) + 16
        pct_rect = QRectF(24, self.height() - 37, pct_w, 22)
        p.setPen(Qt.NoPen)
        p.setBrush(rgba(self.theme['hover'], 0.85))
        p.drawRoundedRect(pct_rect, 11, 11)
        p.setPen(QColor(self.theme['sub']))
        p.drawText(pct_rect, Qt.AlignCenter, pct)
        p.drawText(QRectF(16, self.height() - 42, max(0, self.width() - 140), 32),
                   Qt.AlignCenter, '滚轮缩放  拖动查看  Esc 关闭')

    def resizeEvent(self, event):
        if not hasattr(self, 'close_button'):
            return
        self._layout_controls()
        self.fit()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if not delta:
            return
        old = self.zoom
        self.zoom = max(self.fit_zoom * .5, min(max(8., self.fit_zoom), old * (1.2 ** (delta / 120))))
        anchor = event.position() - self.image_area().center()
        self.pan = anchor - (anchor - self.pan) * (self.zoom / old)
        self.update()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        point = event.position()
        if not self.image_area().contains(point) or not self.image_rect().contains(point):
            self.reject()
        else:
            self.drag_origin = (point, QPointF(self.pan))
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag_origin:
            self.pan = self.drag_origin[1] + event.position() - self.drag_origin[0]
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag_origin = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        self.fit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            entries = self.board.store.entries
            index = next(i for i, item in enumerate(entries) if item['id'] == self.identifier)
            index = (index + (1 if event.key() == Qt.Key_Right else -1)) % len(entries)
            try:
                self.load(entries[index]['id'])
            except (OSError, ValueError, DataError):
                self.host.notice('这张图片副本无法读取。', undo=False)
            event.accept()
        elif event.key() in (Qt.Key_0, Qt.Key_F):
            self.fit()
        else:
            super().keyPressEvent(event)


class _ThumbSignals(QObject):
    ready = Signal(str, QImage, bool)


class _ThumbDecodeTask(QRunnable):
    def __init__(self, identifier, path, signals):
        super().__init__()
        self._identifier = identifier
        self._path = path
        self._signals = signals

    def run(self):
        try:
            image, _ = read_image(self._path, 600)
            ok = not image.isNull()
        except (OSError, ValueError, DataError):
            image = QImage()
            ok = False
        try:
            self._signals.ready.emit(self._identifier, image, ok)
        except RuntimeError:
            pass


class PictureBoard(QWidget):
    def __init__(self,host):
        super().__init__(host.body)
        from .picture_canvas import PictureCanvas
        from .document_board import PaperStack
        from .classic_metrics import TRANSLATION_PANEL_HEIGHT,PAPER_STACK_INSET,TODO_SCROLLBAR_WIDTH
        from PySide6.QtWidgets import QVBoxLayout,QHBoxLayout
        from PySide6.QtCore import QTimer
        self.host=host;self.preview=None;self.cache=OrderedDict();self.error='';self.syncing=False
        self._closed=False;self._cleanup_failed=False;self._retry_at=None;self._retry_delay=1000
        self._thumb_in_flight=set()
        self._thumb_signals=_ThumbSignals(self)
        self._thumb_signals.ready.connect(self._on_thumbnail_ready, Qt.QueuedConnection)
        try:self.store=PictureStore(host.store.directory)
        except (OSError,ValueError,DataError):
            self.store=None;self.error='贴图记录读取失败，原文件已保留。'
        self.setFixedHeight(TRANSLATION_PANEL_HEIGHT)
        self.setFocusPolicy(Qt.StrongFocus);self.setAcceptDrops(True)
        self.setAccessibleName('贴图区：双击查看、右键锁定、拖动摆放与缩放')
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(6)
        self.title=ClassicModuleTitle('Image Board',host);root.addWidget(self.title)
        self.canvas=PictureCanvas(self)
        self.paper_stack=PaperStack(host,self.canvas,self);root.addWidget(self.paper_stack)
        row=QHBoxLayout();row.setContentsMargins(PAPER_STACK_INSET-1,0,TODO_SCROLLBAR_WIDTH,0)
        self.hint=QLabel();self.hint.setMinimumWidth(0);self.hint.installEventFilter(self)
        from PySide6.QtWidgets import QSizePolicy
        self.hint.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);row.addWidget(self.hint,1)
        self.undo_button=QPushButton('撤销');self.undo_button.setAutoDefault(False)
        self.undo_button.clicked.connect(self.undo_removal);self.undo_button.setCursor(Qt.PointingHandCursor)
        self.undo_button.setToolTip('恢复刚移除的图片；也可在图片区按 Ctrl+Z')
        row.addWidget(self.undo_button)
        self.footer=QWidget();self.footer.setFixedHeight(26);self.footer.setLayout(row);root.addWidget(self.footer)
        self.canvas.changed.connect(self.save_layout)
        self.canvas.rejected.connect(lambda text:host.notice(text,undo=False))
        self.cleanup_timer=QTimer(self);self.cleanup_timer.setSingleShot(True);self.cleanup_timer.setTimerType(Qt.PreciseTimer)
        self.cleanup_timer.timeout.connect(self.cleanup)
        self.undo_timer=QTimer(self);self.undo_timer.setSingleShot(True);self.undo_timer.setTimerType(Qt.PreciseTimer)
        self.undo_timer.timeout.connect(self.update_undo)
        self.set_progress(*host.store.daily_summary());self.refresh()

    def image_aspect(self, entry):
        """无像素解码的极速纵横比读取，避免 PictureItem 初始化阻塞主线程。"""
        identifier = entry['id']
        cached = self.cache.get(identifier)
        if cached is not None and not cached.isNull() and cached.height() > 0:
            return cached.width() / cached.height()
        if entry.get('w', 0) > 0 and entry.get('h', 0) > 0:
            return float(entry['w']) / float(entry['h'])
        if self.store is not None:
            try:
                reader = QImageReader(str(self.store.asset(entry)))
                size = reader.size()
                if size.isValid() and size.width() > 0 and size.height() > 0:
                    trans = reader.transformation()
                    rotated = bool(trans & QImageIOHandler.TransformationRotate90)
                    w, h = (size.height(), size.width()) if rotated else (size.width(), size.height())
                    return w / h
            except (OSError, ValueError, DataError):
                pass
        return 1.0

    def thumbnail_async(self, entry):
        """非阻塞缩略图获取：命中 LRU 即返 QPixmap；未命中派发后台解码并返回 None。"""
        identifier = entry['id']
        if identifier in self.cache:
            self.cache.move_to_end(identifier)
            return self.cache[identifier]
        if not self._closed and self.store is not None and identifier not in self._thumb_in_flight:
            try:
                path = self.store.asset(entry)
            except (OSError, ValueError, DataError):
                self.cache[identifier] = QPixmap()
                return self.cache[identifier]
            self._thumb_in_flight.add(identifier)
            QThreadPool.globalInstance().start(_ThumbDecodeTask(identifier, path, self._thumb_signals))
        return None

    def _on_thumbnail_ready(self, identifier, image, ok):
        self._thumb_in_flight.discard(identifier)
        if self._closed or not isValid(self) or not isValid(self.canvas):
            return
        pixmap = QPixmap.fromImage(image) if (ok and not image.isNull()) else QPixmap()
        self.cache[identifier] = pixmap
        self.cache.move_to_end(identifier)
        while len(self.cache) > 64:
            self.cache.popitem(last=False)
        item = self.canvas.entries.get(identifier)
        if item is not None and not pixmap.isNull() and pixmap.height() > 0:
            real_aspect = pixmap.width() / pixmap.height()
            if abs(real_aspect - item.aspect) > 1e-3:
                item.aspect = real_aspect
                item.refresh_geometry()
        self.canvas.viewport().update()

    def thumbnail(self,entry):
        identifier=entry['id']
        if identifier in self.cache:self.cache.move_to_end(identifier);return self.cache[identifier]
        try:image,_=read_image(self.store.asset(entry),600);pixmap=QPixmap.fromImage(image)
        except (OSError,ValueError,DataError):pixmap=QPixmap()
        self.cache[identifier]=pixmap
        while len(self.cache)>64:self.cache.popitem(last=False)
        return pixmap

    def refresh(self):
        self.syncing=True
        try:self.canvas.restore(self.store.entries if self.store else [])
        finally:self.syncing=False
        self.refresh_style();self.update_undo()

    def refresh_style(self):
        style_key = (self.host.theme_name, self.host.font_family, self.host.font_size)
        if style_key != getattr(self, '_board_style_key', None):
            font = native_font(self.host.font_family, max(7, self.host.font_size - 2))
            self.hint.setStyleSheet('background:transparent;color:' + self.host.theme['sub'])
            self.fit_progress_text()
            self.undo_button.setFont(font)
            self.undo_button.setStyleSheet(text_button_style(self.host.theme, flat=True))
            for item in self.canvas.entries.values():
                item.refresh_geometry()
                item.update()
            self._board_style_key = style_key
        self.title.update()
        self.paper_stack.update()
        self.canvas.viewport().update()

    def set_progress(self,completed,pending):
        self._progress_values=(completed,pending)
        self._progress_text=f'当日已完成 {completed} / 待办 {pending}'
        self.hint.setAccessibleName(self._progress_text);self.fit_progress_text()

    def fit_progress_text(self):
        text=getattr(self,'_progress_text','');width=max(0,self.hint.width())
        key=(text,width,self.host.font_family,self.host.font_size)
        if key==getattr(self,'_progress_font_key',None):return
        size=max(7,self.host.font_size-2);font=native_font(self.host.font_family,size)
        while size>7 and QFontMetrics(font).horizontalAdvance(text)>width:
            size-=1;font=native_font(self.host.font_family,size)
        if QFontMetrics(font).horizontalAdvance(text)>width:
            completed,pending=self._progress_values;text=f'完成 {completed} / 待办 {pending}'
        self.hint.setFont(font);self.hint.setText(QFontMetrics(font).elidedText(text,Qt.ElideRight,width))
        self._progress_font_key=key

    def eventFilter(self,watched,event):
        if watched is self.hint and event.type()==QEvent.Resize:self.fit_progress_text()
        return super().eventFilter(watched,event)

    def save_layout(self):
        if self.syncing or self.store is None:return
        try:self.store.commit(self.canvas.snapshot())
        except (OSError,ValueError,DataError) as error:self.host.notice('贴图位置保存失败：'+str(error),undo=False)

    def add_files(self,paths,point=None):
        if self.store is None:self.host.notice(self.error,undo=False);return
        failed=0
        for index,value in enumerate(paths):
            try:
                path=Path(value)
                if not path.is_file() or path.stat().st_size>MAX_FILE_BYTES:raise ValueError('图片无效或过大')
                data=path.read_bytes();_,extension=read_image(data,360)
                entry,created=self.store.add(data,extension,path.stem)
                self.cache.pop(entry['id'],None)
                if created and point is not None:self.place_new(entry['id'],point+QPointF(index*18,index*18))
            except (OSError,ValueError,DataError) as error:
                failed+=1
                if isinstance(error,OSError):self._cleanup_failed=True
        self.refresh();self.canvas.setFocus()
        if failed:self.host.notice(f'{failed} 张图片未能读取。',undo=False)

    def place_new(self,identifier,point):
        entries=[dict(entry) for entry in self.store.entries]
        for entry in entries:
            if entry['id']==identifier:entry.update(x=point.x()-40,y=point.y()-30)
        self.store.commit(entries)

    def add_mime_image(self,value,point=None):
        if self.store is None:self.host.notice(self.error,undo=False);return
        image=value.toImage() if isinstance(value,QPixmap) else QImage(value)
        data=QByteArray();buffer=QBuffer(data);buffer.open(QIODevice.WriteOnly)
        if image.isNull() or not image.save(buffer,'PNG'):self.host.notice('剪贴板中没有图片。',undo=False);return
        try:
            entry,created=self.store.add(bytes(data),'.png','剪贴板图片 '+datetime.now().strftime('%m-%d %H:%M'))
            if created and point is not None:self.place_new(entry['id'],point)
            self.refresh();self.canvas.setFocus()
        except (OSError,ValueError,DataError) as error:
            if isinstance(error,OSError):self._cleanup_failed=True;self.schedule_cleanup()
            self.host.notice('贴图保存失败：'+str(error),undo=False)

    def paste(self):
        clipboard=QApplication.clipboard();mime=clipboard.mimeData()
        if mime is not None and mime.hasUrls():
            paths=[url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
            if paths:self.add_files(paths);return
        self.add_mime_image(clipboard.image())

    def remove_entries(self,identifiers):
        if self.store is None:return
        self.save_layout()
        try:
            deleted=self.store.remove_many(identifiers)
            if not deleted:return
            from .document_board import DocumentBoard
            self.syncing=True
            try:DocumentBoard.remove_paths(self.canvas,[entry['id'] for entry in deleted])
            finally:self.syncing=False
            self.update_undo();self.canvas.setFocus()
            self.host.notice(f'已移除 {len(deleted)} 张',undo=False,duration=2500,undo_action=self.undo_removal,undo_label='撤销',fade=False)
            self.update_undo()
        except (OSError,ValueError,DataError) as error:self.host.notice('图片移除失败：'+str(error),undo=False)

    def undo(self):
        try:
            if self.store and self.store.undo():
                dismiss_notice=getattr(self.host,'_notice_undo_action',None)==self.undo_removal
                self.refresh();self.canvas.setFocus();self.host.clear_notice_undo(self.undo_removal)
                if dismiss_notice:
                    self.host.notice_timer.stop();self.host.fade_notice_out()
                return True
        except (OSError,ValueError,DataError) as error:self.host.notice('贴图撤销失败：'+str(error),undo=False)
        return False

    def undo_removal(self):
        import time
        if self.store is None or not any(record['expires']>time.time() for record in self.store.removed):
            self.update_undo();self.host.notice('图片撤销期已结束。',undo=False);return
        self.undo()

    def copy_selected(self):
        selected=self.canvas.selected_paths()
        if not selected:return
        try:
            entry=next(entry for entry in self.store.entries if entry['id']==selected[0])
            image,_=read_image(self.store.asset(entry));QApplication.clipboard().setImage(image)
        except (OSError,ValueError,DataError):self.host.notice('图片副本无法读取。',undo=False)

    def update_undo(self):
        import time
        pending=self.store.removed if self.store else []
        seconds=max(0,max((record['expires'] for record in pending),default=0)-time.time())
        self.undo_button.setVisible(seconds>0);self.undo_button.setText('撤销')
        self.undo_button.setAccessibleName('撤销')
        if getattr(self.host,'_notice_undo_action',None)==self.undo_removal:
            if seconds<=0:self.host.clear_notice_undo(self.undo_removal)
        self.undo_timer.stop()
        if seconds>0 and not self._closed:self.undo_timer.start(max(1,math.ceil(seconds*1000)))
        self.schedule_cleanup()

    def schedule_cleanup(self):
        self.cleanup_timer.stop()
        if self._closed or self.store is None:return
        now=time.time();retry=self._cleanup_failed or bool(self.store.cleanup_errors)
        if retry:
            if self._retry_at is None:self._retry_at=now+self._retry_delay/1000
        else:
            self._retry_at=None;self._retry_delay=1000
        deadlines=[record['expires'] for record in self.store.removed if record['expires']>now or not retry]
        if self._retry_at is not None:deadlines.append(self._retry_at)
        if deadlines:self.cleanup_timer.start(max(1,math.ceil((min(deadlines)-now)*1000)))

    def cleanup(self):
        if self._closed:return
        self._cleanup_failed=False
        if self.store:
            try:
                self.store.purge()
                keep={entry['id'] for entry in self.store.entries}|{record['entry']['id'] for record in self.store.removed}
                for identifier in list(self.cache):
                    if identifier not in keep:self.cache.pop(identifier,None)
            except (OSError,ValueError,DataError):self._cleanup_failed=True
            if self._cleanup_failed or self.store.cleanup_errors:
                self._retry_at=time.time()+self._retry_delay/1000
                self._retry_delay=min(30000,self._retry_delay*2)
            else:
                self._retry_at=None;self._retry_delay=1000
        self.update_undo()

    def open_preview(self,identifier):
        if self.preview is not None or self.host.has_open_dialog():return
        try:self.host.window_motion.finish_open();preview=PicturePreview(self,identifier)
        except (OSError,ValueError,DataError):self.host.notice('图片副本无法读取，请重新拖入原图。',undo=False);return
        self.preview=preview;preview.finished.connect(lambda:self.preview_finished(preview))
        preview.show();preview.activateWindow();preview.setFocus();self.host.sync_dialog_controls()

    def preview_finished(self,preview):
        if self.preview is preview:self.preview=None
        self.host.sync_dialog_controls()

    def dragEnterEvent(self,event):self.canvas.dragEnterEvent(event)
    def dragMoveEvent(self,event):self.canvas.dragEnterEvent(event)
    def dropEvent(self,event):
        mime=event.mimeData()
        if mime.hasUrls():self.add_files([url.toLocalFile() for url in mime.urls() if url.isLocalFile()])
        elif mime.hasImage():self.add_mime_image(mime.imageData())
        else:event.ignore();return
        event.acceptProposedAction()

    def cancel_drag(self):
        if hasattr(self,'canvas'):
            self.canvas.cancel_document_drag()
            for item in self.canvas.entries.values():item.resizing=None

    def shutdown(self,final=False):
        self.cancel_drag()
        if self.preview is not None:self.preview.close()
        if final:
            self._closed=True
            self.cleanup_timer.stop();self.undo_timer.stop()
            if self.store:
                try:self.store.close()
                except (OSError,ValueError,DataError):pass
