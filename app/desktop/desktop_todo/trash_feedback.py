"""Soft deletion feedback shared by the image and document paper surfaces."""
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF
from PySide6.QtGui import QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget
from .classic_widgets import rgba
from .icons import paint_icon


def soft_ellipse(painter, bounds, ink, stops):
    """A transparent radial falloff, stretched without a clipped outer rim."""
    if bounds.isEmpty():return
    painter.save()
    painter.translate(bounds.center())
    painter.scale(bounds.width()/2,bounds.height()/2)
    gradient=QRadialGradient(QPointF(),1.)
    for position,alpha in stops:gradient.setColorAt(position,rgba(ink,alpha))
    painter.setPen(Qt.NoPen);painter.setBrush(gradient)
    painter.drawEllipse(QRectF(-1,-1,2,2))
    painter.restore()


def glow_geometry(board):
    proximity=board.trash_proximity
    width=min(188,max(0,board.viewport().width()-12))
    return width,.62+.38*proximity,.45+.55*proximity


def paint_edge(board,painter,above=False):
    if board.trash_alpha<=0 or not board.trash_removable:return
    width,sx,sy=glow_geometry(board)
    radius=(11 if above else 22)*sy
    center=board.trash_rect().center().x()
    strength=board.trash_alpha*(.08+.92*board.trash_proximity)
    theme=board.host.theme
    painter.save();painter.setRenderHint(QPainter.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(strength)
    soft_ellipse(painter,QRectF(center-(width+12)*sx/2,-radius,(width+12)*sx,2*radius),
                 theme['accent'],((0,.38 if board.host.theme_name=='暗色' else .46),(.3,.21),(.65,.05),(1,0)))
    painter.restore()


def paint_background(board,painter):
    if board.trash_alpha<=0:return
    theme=board.host.theme;center=board.trash_rect().center().x()
    width,sx,sy=glow_geometry(board)
    painter.save();painter.setRenderHint(QPainter.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(board.trash_alpha*(.2+.5*board.trash_proximity))
    soft_ellipse(painter,QRectF(center-72,-69,144,132),theme['fg'],
                 ((0,.18),(.36,.09),(.68,.03),(1,0)))
    if board.trash_removable:
        painter.setOpacity(board.trash_alpha*(.08+.92*board.trash_proximity))
        soft_ellipse(painter,QRectF(center-width*sx/2,-7-88*sy,width*sx,176*sy),
                     theme['accent'],((0,.6),(.24,.34),(.55,.12),(1,0)))
    if not board.trash_hover:
        painter.setOpacity(board.trash_alpha)
        side=min(18,board.trash_rect().width()*.4)
        paint_icon(painter,'trash',QRectF(center-side/2,board.trash_rect().top()+board.trash_rect().height()*.45-side/2,side,side),theme['sub'],1.5)
    painter.restore()


def paint_foreground(board,painter):
    if board.trash_alpha<=0:return
    paint_edge(board,painter)
    if not board.trash_hover:return
    theme=board.host.theme;rect=board.trash_rect();center=rect.center().x()
    painter.save();painter.setRenderHint(QPainter.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(board.trash_alpha)
    soft_ellipse(painter,QRectF(center-73,-52,146,104),theme['accent'],((0,.12),(.9,0),(1,0)))
    side=min(18,rect.width()*.4)
    icon=QRectF(center-side/2,rect.top()+rect.height()*.45-side/2,side,side)
    soft_ellipse(painter,icon.adjusted(-4,-4,4,4),theme['accent'],((0,.18),(1,0)))
    paint_icon(painter,'trash',icon,theme['accent'],1.5)
    painter.restore()


class TrashEdgeSpill(QWidget):
    """Paint only the 12px above the viewport, without taking mouse input."""
    def __init__(self,board,paper,parent):
        super().__init__(parent)
        self.board,self.paper=board,paper
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoFillBackground(False)
        self.setStyleSheet('background:transparent;')
        self.hide()

    def sync(self):
        parent=self.parentWidget();board=self.board
        origin=board.viewport().mapTo(parent,QPoint())
        geometry=self.geometry()
        self.setGeometry(origin.x(),origin.y()-12,board.viewport().width(),12)
        visible=(self.paper.isVisible() and board.isVisible() and
                 board.trash_alpha>0 and board.trash_removable)
        self.setVisible(visible)
        if visible:self.raise_();self.update()
        parent.update(geometry.united(self.geometry()))

    def paintEvent(self,event):
        painter=QPainter(self);painter.translate(0,self.height())
        paint_edge(self.board,painter,above=True)
