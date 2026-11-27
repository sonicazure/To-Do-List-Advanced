"""Shared vector icon drawing; no legacy widget dependencies."""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath


def paint_icon(painter, name, rect, ink, width=1.5):
    """A consistent 16-unit stroke icon set, drawn without font glyph fallbacks."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.x(), rect.y())
    painter.scale(rect.width() / 16, rect.height() / 16)
    painter.setPen(QPen(QColor(ink), width, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def line(x1, y1, x2, y2):
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    if name == 'translate':
        painter.drawRoundedRect(QRectF(1.5,2,13,12),1.5,1.5)
        line(4,5,9,5); line(6.5,3.5,6.5,5)
        line(5,5,9,10); line(9,5,4,10)
        line(10,8,12.5,12); line(10,12,12.5,8)
    elif name in ('eye','eye_off'):
        path = QPainterPath()
        if name == 'eye':
            path.moveTo(1,8);path.cubicTo(4,2,12,2,15,8);path.cubicTo(12,14,4,14,1,8)
            painter.drawPath(path);painter.drawEllipse(QPointF(8,8),2,2)
        else:
            path.moveTo(2,6);path.cubicTo(5,11,11,11,14,6)
            painter.drawPath(path);line(4,9,3,11);line(12,9,13,11);line(2,2,14,14)
    elif name == 'folder':
        painter.drawRoundedRect(QRectF(1.5,5,13,8),1,1)
        line(1.5,5,1.5,3);line(1.5,3,6,3);line(6,3,8,5)
    elif name == 'run_document':
        line(3,2,10,2);line(10,2,13,5);line(13,5,13,14);line(13,14,3,14);line(3,14,3,2)
        line(10,2,10,5);line(10,5,13,5)
        path=QPainterPath();path.moveTo(6,6.5);path.lineTo(10,9);path.lineTo(6,11.5);path.closeSubpath()
        painter.setBrush(QColor(ink));painter.drawPath(path)
    elif name == 'lock':
        painter.drawRoundedRect(QRectF(3,7,10,7),1,1)
        path=QPainterPath();path.moveTo(5,7);path.lineTo(5,5);path.cubicTo(5,1,11,1,11,5);path.lineTo(11,7)
        painter.drawPath(path)
    elif name == "plus":
        line(8, 3, 8, 13); line(3, 8, 13, 8)
    elif name == "close":
        line(4, 4, 12, 12); line(12, 4, 4, 12)
    elif name == "chevron":
        line(5, 6, 8, 9); line(8, 9, 11, 6)
    elif name == "right":
        line(6, 4, 10, 8); line(10, 8, 6, 12)
    elif name == "clock":
        painter.drawEllipse(QRectF(2, 2, 12, 12))
        line(8, 4.5, 8, 8); line(8, 8, 10.5, 9.5)
    elif name == "check":
        line(4, 8, 7, 11); line(7, 11, 12, 5)
    elif name == "trash":
        line(3, 4, 13, 4); line(6, 2, 10, 2)
        line(4, 4, 5, 14); line(5, 14, 11, 14); line(11, 14, 12, 4)
        line(7, 7, 7, 11); line(9, 7, 9, 11)
    elif name == "edit":
        line(3, 10, 10, 3); line(10, 3, 13, 6); line(13, 6, 6, 13)
        line(6, 13, 2, 14); line(2, 14, 3, 10); line(9, 4, 12, 7)
    elif name == "settings":
        for y, x in ((4, 6), (8, 11), (12, 5)):
            line(2, y, x - 2, y); line(x + 2, y, 14, y)
            painter.drawEllipse(QRectF(x - 1.8, y - 1.8, 3.6, 3.6))
    elif name == "sort":
        line(4, 3, 4, 13); line(1.5, 10.5, 4, 13); line(4, 13, 6.5, 10.5)
        line(9, 4, 14, 4); line(9, 8, 12, 8); line(9, 12, 10, 12)
    elif name == "more":
        painter.setBrush(QColor(ink)); painter.setPen(Qt.PenStyle.NoPen)
        for x in (3, 8, 13):
            painter.drawEllipse(QPointF(x, 8), 1, 1)
    painter.restore()
