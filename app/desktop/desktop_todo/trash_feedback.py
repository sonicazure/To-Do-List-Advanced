"""Soft deletion feedback shared by the image and document paper surfaces.

性能优化：
- 将径向柔光 QRadialGradient 预烘焙为 128x128 缓存 QPixmap，每帧仅单次 SmoothPixmapTransform blit；
- TrashEdgeSpill.sync() 严格几何幂等守卫，仅在位置/可见性改变时更新父窗，平时只刷新自身 12px 条带。
"""
from functools import lru_cache
from PySide6.QtCore import Qt, QPoint, QPointF, QRect, QRectF
from PySide6.QtGui import QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget
from .classic_widgets import rgba
from .icons import paint_icon


@lru_cache(maxsize=32)
def _baked_radial_glow(ink_key, stops):
    size = 128
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    half = size / 2.0
    gradient = QRadialGradient(QPointF(half, half), half)
    for position, alpha in stops:
        gradient.setColorAt(position, rgba(ink_key, alpha))
    p.setPen(Qt.NoPen)
    p.setBrush(gradient)
    p.drawEllipse(QRectF(0.0, 0.0, float(size), float(size)))
    p.end()
    return pix


def soft_ellipse(painter, bounds, ink, stops):
    """A transparent radial falloff, drawn via pre-baked radial texture."""
    if bounds.isEmpty():
        return
    pix = _baked_radial_glow(str(ink), stops)
    painter.save()
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawPixmap(bounds, pix, QRectF(pix.rect()))
    painter.restore()


def glow_geometry(board):
    proximity = board.trash_proximity
    width = min(188, max(0, board.viewport().width() - 12))
    return width, .62 + .38 * proximity, .45 + .55 * proximity


def paint_edge(board, painter, above=False):
    if board.trash_alpha <= 0 or not board.trash_removable:
        return
    width, sx, sy = glow_geometry(board)
    radius = (11 if above else 22) * sy
    center = board.trash_rect().center().x()
    strength = board.trash_alpha * (.08 + .92 * board.trash_proximity)
    theme = board.host.theme
    painter.save()
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(strength)
    soft_ellipse(
        painter,
        QRectF(center - (width + 12) * sx / 2, -radius, (width + 12) * sx, 2 * radius),
        theme['accent'],
        ((0, .38 if board.host.theme_name == '暗色' else .46), (.3, .21), (.65, .05), (1, 0)),
    )
    painter.restore()


def paint_background(board, painter):
    if board.trash_alpha <= 0:
        return
    theme = board.host.theme
    center = board.trash_rect().center().x()
    width, sx, sy = glow_geometry(board)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(board.trash_alpha * (.2 + .5 * board.trash_proximity))
    soft_ellipse(
        painter,
        QRectF(center - 72, -69, 144, 132),
        theme['fg'],
        ((0, .18), (.36, .09), (.68, .03), (1, 0)),
    )
    if board.trash_removable:
        painter.setOpacity(board.trash_alpha * (.08 + .92 * board.trash_proximity))
        soft_ellipse(
            painter,
            QRectF(center - width * sx / 2, -7 - 88 * sy, width * sx, 176 * sy),
            theme['accent'],
            ((0, .6), (.24, .34), (.55, .12), (1, 0)),
        )
    if not board.trash_hover:
        painter.setOpacity(board.trash_alpha)
        side = min(18, board.trash_rect().width() * .4)
        paint_icon(
            painter, 'trash',
            QRectF(center - side / 2, board.trash_rect().top() + board.trash_rect().height() * .45 - side / 2, side, side),
            theme['sub'], 1.5,
        )
    painter.restore()


def paint_foreground(board, painter):
    if board.trash_alpha <= 0:
        return
    paint_edge(board, painter)
    if not board.trash_hover:
        return
    theme = board.host.theme
    rect = board.trash_rect()
    center = rect.center().x()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.setOpacity(board.trash_alpha)
    soft_ellipse(painter, QRectF(center - 73, -52, 146, 104), theme['accent'], ((0, .12), (.9, 0), (1, 0)))
    side = min(18, rect.width() * .4)
    icon = QRectF(center - side / 2, rect.top() + rect.height() * .45 - side / 2, side, side)
    soft_ellipse(painter, icon.adjusted(-4, -4, 4, 4), theme['accent'], ((0, .18), (1, 0)))
    paint_icon(painter, 'trash', icon, theme['accent'], 1.5)
    painter.restore()


class TrashEdgeSpill(QWidget):
    """Paint only the 12px above the viewport, without taking mouse input."""
    def __init__(self, board, paper, parent):
        super().__init__(parent)
        self.board, self.paper = board, paper
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAutoFillBackground(False)
        self.setStyleSheet('background:transparent;')
        self.hide()

    def sync(self):
        parent = self.parentWidget()
        board = self.board
        if parent is None:
            return
        origin = board.viewport().mapTo(parent, QPoint())
        old_geo = self.geometry()
        new_geo = QRect(origin.x(), origin.y() - 12, board.viewport().width(), 12)
        was_visible = self.isVisible()
        visible = (self.paper.isVisible() and board.isVisible()
                   and board.trash_alpha > 0 and board.trash_removable)
        geo_changed = (new_geo != old_geo)
        if geo_changed:
            self.setGeometry(new_geo)
        if visible != was_visible:
            self.setVisible(visible)
            if visible:
                self.raise_()
        if visible:
            self.update()
        # 仅当显示状态切换或几何迁移时补刷父窗区域，避免每像素拖累主窗重绘
        if geo_changed or visible != was_visible:
            parent.update(old_geo.united(new_geo))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.translate(0, self.height())
        paint_edge(self.board, painter, above=True)
