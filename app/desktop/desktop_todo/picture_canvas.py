"""Images reuse the document board's paper, selection, drag and trash behavior."""
from PySide6.QtCore import Qt,QRectF,QPointF
from PySide6.QtGui import QPainter,QColor,QPen,QPainterPath,QKeySequence
from PySide6.QtWidgets import QGraphicsItem
from .document_board import DocumentBoard,DocumentItem
from .classic_widgets import rgba
from .icons import paint_icon


class PictureItem(DocumentItem):
    def __init__(self,board,entry):
        self.aspect=board.owner.image_aspect(entry)
        self.layout_position=QPointF(entry.get('x',0),entry.get('y',0))
        self.resizing=None
        super().__init__(board,entry['id'],entry)
        self.setToolTip(entry['name'])

    def preferred_size(self):
        width=max(8,float(self.data.get('w',96 if self.aspect>=1 else 96*self.aspect)))
        return width,width/self.aspect

    def refresh_geometry(self):
        width,height=self.preferred_size()
        area=self.board.sceneRect()
        if area.width()>6 and area.height()>6:
            scale=min(1,(area.width()-6)/width,(area.height()-6)/height)
            width,height=width*scale,height*scale
        bounds=QRectF(0,0,max(8,width),max(8,height))
        if bounds!=self._bounds:self.prepareGeometryChange();self._bounds=bounds
        if self.scene():self.apply_view_layout()

    def apply_view_layout(self):
        previous=self.board._applying_layout;self.board._applying_layout=True
        try:self.setPos(self.board.clamp_position(self.layout_position,self.boundingRect()))
        finally:self.board._applying_layout=previous

    def itemChange(self,change,value):
        result=super().itemChange(change,value)
        if change==QGraphicsItem.ItemPositionHasChanged and not self.board._applying_layout:
            self.layout_position=QPointF(value)
            self.restore_position=None
        return result

    def resize_handle(self):
        return self.boundingRect().adjusted(max(0,self.boundingRect().width()-16),max(0,self.boundingRect().height()-16),0,0)

    def paint(self,painter,option,widget=None):
        theme=self.board.host.theme;bounds=self.boundingRect()
        painter.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
        pixmap=self.board.owner.thumbnail_async(self.data)
        if pixmap is None:
            painter.setPen(QPen(rgba(theme['border'], .45), 1))
            painter.setBrush(rgba(theme['panel'], .55))
            painter.drawRoundedRect(bounds.adjusted(.5, .5, -.5, -.5), 3, 3)
        elif not pixmap.isNull():
            painter.drawPixmap(bounds,pixmap,QRectF(pixmap.rect()))
        else:
            painter.setPen(QColor(theme['sub']));painter.drawText(bounds,Qt.AlignCenter,'图片缺失')
        if self.isSelected() or self.lift:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(rgba(theme['accent'],.55 if self.isSelected() else .22*self.lift),1))
            painter.drawRect(bounds.adjusted(.5,.5,-.5,-.5))
        if self.data['locked']:paint_icon(painter,'lock',QRectF(3,3,16,16),theme['accent'],1.4)
        path=QPainterPath();path.moveTo(bounds.right()-11,bounds.bottom()-2)
        path.lineTo(bounds.right()-2,bounds.bottom()-11);path.lineTo(bounds.right()-2,bounds.bottom()-2);path.closeSubpath()
        painter.setPen(Qt.NoPen);painter.setBrush(rgba(theme['accent'] if self.isSelected() else theme['sub'],.9 if self.isSelected() or self.lift else .5));painter.drawPath(path)

    def hoverMoveEvent(self,event):
        self.setCursor(Qt.SizeFDiagCursor if self.resize_handle().contains(event.pos()) else Qt.PointingHandCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and self.resize_handle().contains(event.pos()):
            if not self.isSelected():self.scene().clearSelection();self.setSelected(True)
            self.setZValue(self.board.next_z())
            self.resizing=(event.scenePos(),self.boundingRect().width(),self.boundingRect().height())
            event.accept();return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self.resizing:
            origin,width,height=self.resizing;delta=event.scenePos()-origin
            factor=max(.1,((width+delta.x())*width+(height+delta.y())*height)/(width*width+height*height))
            area=self.board.sceneRect()
            maximum=min((area.right()-self.x()-3)/width,(area.bottom()-self.y()-3)/height)
            factor=min(maximum,max(36/max(width,height),factor))
            if abs(factor-1)>1e-6:
                self.layout_position=QPointF(self.pos());self.restore_position=None
            self.data.update(w=width*factor,h=height*factor);self.refresh_geometry();self.update();event.accept();return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if self.resizing:
            self.resizing=None;self.board.changed.emit();event.accept();return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.LeftButton:
            self.resizing=None;self.board.owner.open_preview(self.path);event.accept()
        else:super().mouseDoubleClickEvent(event)


class PictureCanvas(DocumentBoard):
    def __init__(self,owner):
        self.owner=owner;self._applying_layout=False
        super().__init__(owner.host,owner)

    def hint_lines(self):
        return ('拖入或粘贴图片','双击查看  右键锁定','右下角缩放  拖至顶部移除')

    def add_paths(self,paths,point=None,saved=None):
        self.owner.add_files(paths,point)

    def remove_paths(self,paths):
        self.owner.remove_entries(paths)

    def resizeEvent(self,event):
        previous=self._applying_layout;self._applying_layout=True
        try:
            super().resizeEvent(event)
            for item in self.entries.values():item.refresh_geometry()
        finally:self._applying_layout=previous

    def restore_pending_positions(self):
        changed=False
        for item in self.entries.values():
            pending=getattr(item,'restore_position',None)
            if pending is not None:
                item.layout_position=QPointF(pending);item.refresh_geometry()
                item.restore_position=None;changed=True
        return changed

    def restore(self,entries):
        wanted={entry['id'] for entry in entries}
        for identifier in list(self.entries):
            if identifier not in wanted:
                item=self.entries.pop(identifier);self.scene().removeItem(item);item.deleteLater()
        for index,entry in enumerate(entries):
            item=self.entries.get(entry['id'])
            if item is None:
                item=PictureItem(self,entry);self.entries[entry['id']]=item;self.scene().addItem(item)
            item.data=dict(entry)
            destination=QPointF(entry.get('x',8+index%4*28),entry.get('y',8+index%5*26))
            item.layout_position=destination;item.refresh_geometry()
            item.restore_position=destination if not self.isVisible() else None
            item.setZValue(entry.get('z',self.next_z()));self._z=max(self._z,item.zValue())
        self.set_hint_opacity(0. if self.entries else 1.)
        self.viewport().update()

    def snapshot(self):
        return [dict(item.data,x=item.layout_position.x(),y=item.layout_position.y(),w=item.preferred_size()[0],h=item.preferred_size()[1],z=item.zValue())
                for item in sorted(self.entries.values(),key=lambda value:value.zValue())]

    def dragEnterEvent(self,event):
        if event.mimeData().hasImage() or event.mimeData().hasUrls():event.acceptProposedAction()
        else:event.ignore()

    def dropEvent(self,event):
        mime=event.mimeData();point=self.mapToScene(event.position().toPoint())
        if mime.hasUrls():self.owner.add_files([url.toLocalFile() for url in mime.urls() if url.isLocalFile()],point)
        elif mime.hasImage():self.owner.add_mime_image(mime.imageData(),point)
        else:event.ignore();return
        event.acceptProposedAction()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key_Delete:
            self.owner.remove_entries(self.selected_paths());event.accept()
        elif event.matches(QKeySequence.Copy):
            self.owner.copy_selected();event.accept()
        else:super().keyPressEvent(event)
