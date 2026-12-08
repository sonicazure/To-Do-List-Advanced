"""A bounded desktop-like file board. Removing an item never deletes a file."""
from pathlib import Path
import math
from PySide6.QtCore import Qt, QPointF, QRect, QRectF, QFileInfo, Signal, QEasingCurve, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPen, QFontMetrics, QDesktopServices, QBitmap, QRegion, QTextLayout, QTextOption, QPainterPath
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsObject,
                              QGraphicsItem, QFileIconProvider, QFrame, QApplication, QWidget, QHBoxLayout)
from .classic_metrics import MIN_WIDTH, PAPER_STACK_INSET, TODO_SCROLLBAR_WIDTH
from .classic_widgets import rgba, native_font
from .icons import paint_icon
from .trash_feedback import TrashEdgeSpill, paint_background, paint_foreground
from .motion_engine import SmoothAnimation

BOARD_HEIGHT = MIN_WIDTH
FORMATS = {'.pdf','.epub','.md','.txt','.doc','.docx'}


class DocumentItem(QGraphicsObject):
    def __init__(self, board, path, data=None):
        super().__init__()
        self.board, self.path = board, path
        self.data = dict(data or {})
        self.data.setdefault('scope',getattr(board,'default_scope','all'))
        self.data.setdefault('final_format',getattr(board,'default_final_format','bilingual'))
        self.data.setdefault('locked',False)
        if self.data.get('status')=='complete' and self.data.get('task_id'):
            # A restored completed item has already survived its completion event.
            self.data.setdefault('completion_seen',self.data['task_id'])
        self._bounds = QRectF()
        self._label_font = None
        self._label_text = ''
        self._label_height = 28
        self.refresh_geometry()
        self.icon = board.icon_provider.icon(QFileInfo(path))
        self._pixmaps = {}
        self.lift = 0.0
        self.hover_animation = SmoothAnimation(self)
        self.hover_animation.setDuration(110)
        self.hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hover_animation.valueChanged.connect(self.set_lift)
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(path)

    def boundingRect(self):
        return self._bounds

    def refresh_geometry(self):
        font = native_font(self.board.host.font_family, min(10, self.board.host.font_size))
        metrics = QFontMetrics(font)
        self._label_font = font
        self._label_height = metrics.height() * 2
        name = Path(self.path).name
        if metrics.horizontalAdvance(name) > 70:
            stem = metrics.elidedText(Path(name).stem, Qt.ElideRight, 70)
            self._label_text = stem + '\n' + Path(name).suffix
        else:
            self._label_text = metrics.elidedText(name, Qt.ElideRight, 70)
        bounds = QRectF(0, 0, 76, 55 + self._label_height + 4)
        if bounds != self._bounds:
            self.prepareGeometryChange()
            self._bounds = bounds
        if self.scene():
            self.setPos(self.board.clamp_position(self.pos(), self._bounds))

    def set_lift(self, value):
        self.lift = float(value)
        self.update()

    def hoverEnterEvent(self, event):
        self.hover_animation.stop()
        self.hover_animation.setStartValue(self.lift)
        self.hover_animation.setEndValue(1.)
        self.hover_animation.start()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.hover_animation.stop()
        self.hover_animation.setStartValue(self.lift)
        self.hover_animation.setEndValue(0.)
        self.hover_animation.start()
        super().hoverLeaveEvent(event)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene():
            return self.board.clamp_position(value, self.boundingRect())
        return super().itemChange(change, value)

    def paint(self,painter,option,widget=None):
        host=self.board.host;t=host.theme
        painter.setRenderHints(QPainter.Antialiasing|QPainter.TextAntialiasing)
        if self.isSelected() or self.lift:
            painter.setPen(QPen(rgba(t['accent'],.8 if self.isSelected() else .3),1))
            painter.setBrush(rgba(t['accent'],.15 if self.isSelected() else .06*self.lift))
            painter.drawRoundedRect(self.boundingRect().adjusted(1,1,-1,-1),4,4)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        pixels=round(48*self.board.devicePixelRatioF())
        if pixels not in self._pixmaps:
            pixmap=self.icon.pixmap(pixels,pixels)
            if not pixmap.isNull() and pixmap.hasAlphaChannel():
                bounds=QRegion(QBitmap.fromImage(pixmap.toImage().createAlphaMask())).boundingRect()
                if not bounds.isEmpty() and max(bounds.width(),bounds.height())<.6*max(pixmap.width(),pixmap.height()):
                    pixmap=pixmap.copy(bounds)
            self._pixmaps[pixels]=pixmap
        pixmap=self._pixmaps[pixels]
        painter.drawPixmap(QRectF(14,5-2*self.lift,48,48),pixmap,QRectF(pixmap.rect()))
        status=self.data.get('status','')
        if status in ('queued','running','paused'):
            bar_rect=QRectF(12,51.5,52,2.5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(rgba(t['border'],0.55))
            painter.drawRoundedRect(bar_rect,1.25,1.25)
            progress=self.data.get('_progress')
            if isinstance(progress,(int,float)) and progress>0:
                fill_w=max(4.0,bar_rect.width()*min(1.0,float(progress)))
                painter.setBrush(rgba(t['accent'],0.95 if status=='running' else 0.55))
                painter.drawRoundedRect(QRectF(bar_rect.left(),bar_rect.top(),fill_w,bar_rect.height()),1.25,1.25)
            elif status=='running':
                painter.setBrush(rgba(t['accent'],0.45))
                painter.drawRoundedRect(QRectF(bar_rect.left(),bar_rect.top(),bar_rect.width()*0.22,bar_rect.height()),1.25,1.25)
        painter.setPen(QColor(t['fg']))
        painter.setFont(self._label_font or native_font(host.font_family, min(10, host.font_size)))
        painter.drawText(QRectF(3, 56, 70, self._label_height), Qt.AlignHCenter | Qt.AlignTop, self._label_text)
        if self.data['locked']:
            paint_icon(painter,'lock',QRectF(3,3,16,16),t['accent'],1.4)
        status_rect=QRectF(58,self.boundingRect().height()-18,16,16)
        if status in ('queued','running','paused'):
            paint_icon(painter,'clock',status_rect,t['accent'],1.5)
        elif status in ('failed','partial','blocked'):
            painter.setPen(QPen(QColor(t['accent']),2));painter.drawText(status_rect,Qt.AlignCenter,'!')
        elif status=='complete':
            paint_icon(painter,'check',status_rect,t['accent'],1.8)

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:self.board.trash_drag_cancelled=False
        if event.button()==Qt.RightButton:
            self.data['locked']=not self.data['locked']
            self.update();self.board.changed.emit();event.accept();return
        self.setZValue(self.board.next_z())
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        super().mouseMoveEvent(event)
        if (event.buttons() & Qt.LeftButton and
                not self.board.trash_drag_cancelled and
                (event.scenePos()-event.buttonDownScenePos(Qt.LeftButton)).manhattanLength()>=QApplication.startDragDistance()):
            self.board.set_document_drag(True)
        selected=[i for i in self.scene().selectedItems() if isinstance(i,DocumentItem)]
        self.board.update_trash_drag(event.scenePos(),any(not item.data['locked'] for item in selected))

    def mouseReleaseEvent(self,event):
        remove=(event.button()==Qt.LeftButton and self.board.document_drag_active
                and self.board.trash_shape().contains(event.scenePos()))
        paths=[i.path for i in self.scene().selectedItems() if isinstance(i,DocumentItem)] if remove else []
        super().mouseReleaseEvent(event)
        self.board.trash_hover=False
        self.board.set_document_drag(False)
        if remove:
            self.board.remove_paths(paths or [self.path])
        self.board.changed.emit();self.board.viewport().update()

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.LeftButton:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.path));event.accept()
        else:super().mouseDoubleClickEvent(event)


class PaperStack(QWidget):
    """Two quiet paper edges join the inset document face to the todo border."""
    def __init__(self,host,board,parent=None):
        super().__init__(parent)
        self.host,self.board=host,board
        self.setFixedHeight(BOARD_HEIGHT)
        self.setAcceptDrops(True)
        layout=QHBoxLayout(self)
        layout.setContentsMargins(PAPER_STACK_INSET,0,TODO_SCROLLBAR_WIDTH,0)
        layout.setSpacing(0)
        layout.addWidget(board)
        self.trash_spill=TrashEdgeSpill(board,self,parent or self)
        board.trash_spill=self.trash_spill

    def resizeEvent(self,event):
        super().resizeEvent(event);self.trash_spill.sync()

    def moveEvent(self,event):
        super().moveEvent(event);self.trash_spill.sync()

    def showEvent(self,event):
        super().showEvent(event);self.trash_spill.sync()

    def hideEvent(self,event):
        self.trash_spill.hide();super().hideEvent(event)

    def paintEvent(self,event):
        painter=QPainter(self)
        # 纯轴对齐纸叠矩形关闭 AA，直接走 Qt SIMD 极速光栅化，像素边更锐利
        painter.setRenderHint(QPainter.Antialiasing, False)
        theme=self.host.theme
        alpha=min(1,self.host.opacity/100+.2)
        width=self.width()-TODO_SCROLLBAR_WIDTH
        height=self.height()
        edge_pen=QPen(rgba(theme['paper_stack_edge'],alpha),1)
        painter.fillRect(1, 7, max(0, width - 2), max(0, height - 14), rgba(theme['paper_back'], alpha))
        painter.setPen(edge_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(0, 6, max(0, width - 1), max(0, height - 13))
        painter.fillRect(5, 4, max(0, width - 6), max(0, height - 8), rgba(theme['paper_middle'], alpha))
        painter.drawRect(4, 3, max(0, width - 5), max(0, height - 7))
        painter.fillRect(PAPER_STACK_INSET - 2, 1, 2, max(0, height - 2), rgba(theme['paper_spine'], alpha))

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls():event.acceptProposedAction()
        else:super().dragEnterEvent(event)

    def dragMoveEvent(self,event):
        if event.mimeData().hasUrls():event.acceptProposedAction()
        else:super().dragMoveEvent(event)

    def dropEvent(self,event):
        if event.mimeData().hasUrls():
            point=self.board.mapFrom(self,event.position().toPoint())
            self.board.add_paths([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()],
                                 self.board.mapToScene(point))
            event.acceptProposedAction()
        else:super().dropEvent(event)


class DocumentBoard(QGraphicsView):
    changed=Signal()
    selectionChanged=Signal()
    rejected=Signal(str)

    def __init__(self,host,parent=None):
        super().__init__(parent)
        self.host=host
        self.entries={}
        self.hint_opacity = 1.
        self.hint_animation = SmoothAnimation(self)
        self.hint_animation.setDuration(180)
        self.hint_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hint_animation.valueChanged.connect(self.set_hint_opacity)
        self.removing_items = set()
        self.icon_provider = QFileIconProvider()
        self._z = 0
        self.trash_hover = False
        self.document_drag_active = False
        self.trash_drag_cancelled = False
        self.trash_removable = True
        self.trash_proximity = 0.
        self._trash_proximity_target = 0.
        self._trash_pointer = None
        self.trash_spill = None
        self.trash_alpha = 0.
        self.trash_animation = SmoothAnimation(self)
        self.trash_animation.setDuration(280)
        self.trash_animation.setEasingCurve(QEasingCurve.Type.OutQuart)
        self.trash_animation.valueChanged.connect(self.set_trash_alpha)
        self.trash_proximity_animation = SmoothAnimation(self)
        self.trash_proximity_animation.setDuration(100)
        self.trash_proximity_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.trash_proximity_animation.valueChanged.connect(self.set_trash_proximity)
        self.setScene(QGraphicsScene(self))
        self.scene().selectionChanged.connect(self.selectionChanged)
        self.setFixedHeight(BOARD_HEIGHT)
        self.setFrameShape(QFrame.NoFrame)
        self.setAcceptDrops(True)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.IntersectsItemShape)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignLeft|Qt.AlignTop)
        self.setStyleSheet('background:transparent;border:none;')
        self.viewport().setAutoFillBackground(False)
        self.setRenderHint(QPainter.Antialiasing)

    def next_z(self):
        self._z+=1;return self._z

    def clamp_position(self,point,bounds):
        area=self.sceneRect().adjusted(3,3,-3,-3)
        return QPointF(max(area.left(),min(point.x(),area.right()-bounds.width())),
                       max(area.top(),min(point.y(),area.bottom()-bounds.height())))

    def trash_rect(self):
        width=min(64,max(0,self.viewport().width()-12))
        return QRectF((self.viewport().width()-width)/2,.5,width,width/2)

    def trash_shape(self):
        # Share the visible semicircle with hit testing; its flat edge joins the paper border.
        rect=self.trash_rect();path=QPainterPath()
        path.moveTo(rect.topLeft())
        path.arcTo(QRectF(rect.left(),rect.top()-rect.height(),rect.width(),rect.height()*2),180,180)
        path.closeSubpath()
        return path

    def set_trash_alpha(self,value):
        self.trash_alpha=float(value)
        if self.trash_alpha<=0 and not self.document_drag_active:
            self.trash_proximity_animation.stop()
            self.trash_proximity=self._trash_proximity_target=0.
        self.update_trash_surfaces()

    def set_trash_proximity(self,value):
        self.trash_proximity=float(value)
        self.update_trash_surfaces()

    def update_trash_surfaces(self):
        # 仅局部刷新顶部垃圾桶与柔光覆盖条带，避免全画布无谓重绘
        vw = self.viewport().width()
        vh = self.viewport().height()
        self.viewport().update(QRect(0, 0, vw, min(vh, 112)))
        if self.trash_spill is not None:
            self.trash_spill.sync()

    def update_trash_drag(self, point, removable=True):
        if not self.document_drag_active:
            return
        self._trash_pointer = QPointF(point)
        prev_hover = self.trash_hover
        prev_rem = self.trash_removable
        self.trash_removable = removable
        self.trash_hover = removable and self.trash_shape().contains(point)
        rect = self.trash_rect()
        distance = max(0, math.hypot(point.x() - rect.center().x(), point.y() - rect.top()) - rect.width() / 2)
        approach = 1. - min(1., distance / 100)
        target = approach * approach * (3 - 2 * approach) if removable else 0.
        target_changed = abs(target - self._trash_proximity_target) > .004
        if target_changed:
            self._trash_proximity_target = target
            self.trash_proximity_animation.stop()
            with QSignalBlocker(self.trash_proximity_animation):
                self.trash_proximity_animation.setStartValue(float(self.trash_proximity))
                self.trash_proximity_animation.setEndValue(float(target))
                self.trash_proximity_animation.setCurrentTime(0)
            self.trash_proximity_animation.start()
        if prev_hover != self.trash_hover or prev_rem != removable:
            self.update_trash_surfaces()

    def set_document_drag(self,active):
        if self.document_drag_active==active:
            return
        self.document_drag_active=active
        if not active:
            self.trash_hover=False;self._trash_pointer=None
            self.trash_proximity_animation.stop()
        self.trash_animation.stop()
        self.trash_animation.setDuration(340 if active else 220)
        self.trash_animation.setStartValue(self.trash_alpha)
        self.trash_animation.setEndValue(1. if active else 0.)
        self.trash_animation.start()

    def cancel_document_drag(self,immediate=False):
        self.trash_drag_cancelled=True
        self.set_document_drag(False)
        if immediate:
            self.trash_animation.stop();self.set_trash_alpha(0.)

    def drawBackground(self,painter,rect):
        t=self.host.theme;alpha=min(1,self.host.opacity/100+.2)
        sr=self.sceneRect()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        # 仅清空和填充本次脏区 clip 与 sceneRect 交集，避免大面积盲填
        fill_area = sr.intersected(rect) if not rect.isNull() else sr
        painter.fillRect(fill_area, rgba(t['paper'], alpha))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(rgba(t['paper_edge'],alpha),1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(int(sr.left()), int(sr.top()), max(0, int(sr.width()) - 1), max(0, int(sr.height()) - 1))
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.entries and not self.removing_items:
            painter.save();painter.setOpacity(self.hint_opacity)
            painter.setPen(QColor(t['sub']))
            self.draw_hint(painter)
            painter.restore()
        self.draw_trash(painter)
        painter.restore()

    def drawForeground(self,painter,rect):
        # Thin edge light can cross opaque content; the soft background stays underneath.
        paint_foreground(self,painter)

    def set_hint_opacity(self,value):
        self.hint_opacity=float(value);self.viewport().update()

    def draw_hint(self,painter):
        font=native_font(self.host.font_family,max(7,self.host.font_size-2));metrics=QFontMetrics(font)
        area=self.sceneRect().adjusted(8,8,-8,-8)
        key=(font.toString(),area.width())
        if key!=getattr(self,'_hint_layout_key',None):
            layouts=[];y=0.
            option=QTextOption(Qt.AlignHCenter);option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            for text in self.hint_lines():
                layout=QTextLayout(text,font);layout.setTextOption(option);layout.beginLayout()
                while True:
                    line=layout.createLine()
                    if not line.isValid():break
                    line.setLineWidth(area.width());line.setPosition(QPointF(0,y));y+=metrics.lineSpacing()*1.3
                layout.endLayout();layouts.append(layout)
            self._hint_layouts=layouts
            self._hint_height=y-metrics.lineSpacing()*.3
            self._hint_layout_key=key
        height=self._hint_height
        top=area.center().y()-height/2
        self.hint_bounds=QRectF(area.left(),top,area.width(),height)
        for layout in self._hint_layouts:layout.draw(painter,QPointF(area.left(),top))

    def hint_lines(self):
        return ('拖入文档，点击右下角开始翻译','单击选范围  双击打开','右键锁定  拖至顶部移除')

    def draw_trash(self,painter):
        paint_background(self,painter)

    def hideEvent(self,event):
        self.cancel_document_drag(immediate=True)
        super().hideEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Escape:
            self.cancel_document_drag()
        super().keyPressEvent(event)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.setSceneRect(0,0,self.viewport().width(),self.viewport().height())
        for item in self.entries.values():item.setPos(self.clamp_position(item.pos(),item.boundingRect()))
        if self.document_drag_active and self._trash_pointer is not None:
            self.update_trash_drag(self._trash_pointer,self.trash_removable)
        if self.trash_spill is not None:self.trash_spill.sync()

    def showEvent(self,event):
        super().showEvent(event)
        self.restore_pending_positions()

    def restore_pending_positions(self):
        changed=False
        for item in self.entries.values():
            pending=getattr(item,'restore_position',None)
            if pending is not None:
                item.setPos(self.clamp_position(pending,item.boundingRect()))
                item.restore_position=None;changed=True
        return changed

    def add_paths(self,paths,point=None,saved=None):
        rejected=[]
        for i,value in enumerate(paths):
            path=Path(value)
            if not path.is_file() or path.suffix.lower() not in FORMATS:
                rejected.append(path.name);continue
            key=str(path.resolve())
            if key in self.entries:continue
            data=(saved or {}).get(key,{})
            item=DocumentItem(self,key,data)
            self.entries[key]=item;self.scene().addItem(item)
            self.hint_animation.stop();self.set_hint_opacity(0.)
            destination=QPointF(data.get('x',point.x()-38+i*18 if point else 8+(len(self.entries)-1)*23),
                                data.get('y',point.y()-44+i*20 if point else 8+(len(self.entries)-1)*25))
            item.setPos(self.clamp_position(destination,item.boundingRect()))
            if data and not self.isVisible():item.restore_position=destination
            item.setZValue(self.next_z())
        if rejected:self.rejected.emit('未加入：'+'、'.join(rejected))
        self.changed.emit();self.viewport().update()

    def remove_paths(self,paths):
        for path in paths:
            item=self.entries.get(path)
            if item and item.data['locked']:
                continue
            item=self.entries.pop(path,None)
            if item:
                item.setSelected(False);item.setEnabled(False)
                item.setFlag(QGraphicsItem.ItemIsSelectable,False)
                item.setFlag(QGraphicsItem.ItemIsMovable,False)
                item.setToolTip('');self.removing_items.add(item)
                item.removal_fade = SmoothAnimation(item, target=item, prop=b'opacity')
                item.removal_fade.setDuration(200)
                item.removal_fade.setEasingCurve(QEasingCurve.Type.InOutCubic)
                item.removal_fade.setStartValue(item.opacity())
                item.removal_fade.setEndValue(0.)
                item.removal_fade.finished.connect(lambda value=item: self.finish_removing(value))
                item.removal_fade.start()
        self.changed.emit();self.viewport().update()

    def finish_removing(self,item):
        self.removing_items.discard(item)
        if item.scene() is self.scene():self.scene().removeItem(item)
        item.deleteLater();self.viewport().update()
        if not self.entries and not self.removing_items:
            self.hint_animation.stop();self.set_hint_opacity(0.)
            self.hint_animation.setStartValue(0.);self.hint_animation.setEndValue(1.);self.hint_animation.start()

    def selected_paths(self):
        return [i.path for i in self.scene().selectedItems() if isinstance(i,DocumentItem) and self.entries.get(i.path) is i]

    def snapshot(self):
        return [{k:v for k,v in item.data.items() if not k.startswith('_')} | {'path':path,'x':item.pos().x(),'y':item.pos().y()}
                for path,item in self.entries.items()]

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls():event.acceptProposedAction()
        else:super().dragEnterEvent(event)

    def dragMoveEvent(self,event):
        if event.mimeData().hasUrls():event.acceptProposedAction()
        else:super().dragMoveEvent(event)

    def dropEvent(self,event):
        if event.mimeData().hasUrls():
            self.add_paths([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()],
                           self.mapToScene(event.position().toPoint()))
            event.acceptProposedAction()
        else:super().dropEvent(event)
