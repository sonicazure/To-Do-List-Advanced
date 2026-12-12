"""Shared vector icon drawing; no legacy widget dependencies.

性能优化：
- 对纯平移/恒等变换下的图标绘制按 (name, 尺寸, 颜色, 线宽, DPI) 进行 @lru_cache 高 DPI 离屏 QPixmap 缓存，
  外扩抗锯齿边距杜绝线帽裁切，将每帧矢量路径重构开销降至单次 blit 级别。
"""
import math
from functools import lru_cache
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QPixmap, QTransform


def _draw_vector_icon(painter, name, w, h, ink, width):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(w / 16.0, h / 16.0)
    color = QColor(ink)
    painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)

    def line(x1, y1, x2, y2):
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    if name == 'translate':
        # Balanced 文 / A at toolbar sizes, with no enclosing square.
        line(1, 4, 9.2, 4)
        line(5.1, 1.8, 5.1, 4)
        path = QPainterPath(QPointF(7.6, 4.2))
        path.cubicTo(7, 7.5, 4.5, 10.1, 1.2, 11.6)
        path.moveTo(2.8, 6)
        path.cubicTo(3.7, 8, 5.4, 9.6, 7.3, 10.5)
        painter.drawPath(path)
        line(8.1, 14.1, 11.5, 6.1)
        line(11.5, 6.1, 14.9, 14.1)
        line(9.3, 11.5, 13.6, 11.5)
    elif name in ('eye', 'eye_off'):
        path = QPainterPath()
        if name == 'eye':
            path.moveTo(1, 8); path.cubicTo(4, 2, 12, 2, 15, 8); path.cubicTo(12, 14, 4, 14, 1, 8)
            painter.drawPath(path); painter.drawEllipse(QPointF(8, 8), 2, 2)
        else:
            path.moveTo(6.3, 3.9)
            path.cubicTo(10, 2.9, 13.2, 5, 15, 8)
            path.quadTo(14.5, 9.2, 13, 10.5)
            path.moveTo(10.9, 11.8)
            path.cubicTo(7.2, 13.4, 3.2, 11.8, 1, 8)
            path.quadTo(1.9, 6, 4.4, 4.4)
            painter.drawPath(path)
            line(2, 2, 14, 14)
    elif name == 'folder':
        painter.drawRoundedRect(QRectF(1.5, 5, 13, 8), 1, 1)
        line(1.5, 5, 1.5, 3); line(1.5, 3, 6, 3); line(6, 3, 8, 5)
    elif name == 'run_document':
        line(3, 2, 10, 2); line(10, 2, 13, 5); line(13, 5, 13, 14); line(13, 14, 3, 14); line(3, 14, 3, 2)
        line(10, 2, 10, 5); line(10, 5, 13, 5)
        path = QPainterPath(); path.moveTo(6, 6.5); path.lineTo(10, 9); path.lineTo(6, 11.5); path.closeSubpath()
        painter.setBrush(color); painter.drawPath(path)
    elif name == 'lock':
        painter.drawRoundedRect(QRectF(3, 7, 10, 7), 1, 1)
        path = QPainterPath(); path.moveTo(5, 7); path.lineTo(5, 5); path.cubicTo(5, 1, 11, 1, 11, 5); path.lineTo(11, 7)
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
        for y, x in ((5, 6), (11, 10)):
            line(1.5, y, x - 2, y); line(x + 2, y, 14.5, y)
            painter.drawEllipse(QRectF(x - 1.8, y - 1.8, 3.6, 3.6))
    elif name == "sort":
        line(4, 3, 4, 13); line(1.5, 10.5, 4, 13); line(4, 13, 6.5, 10.5)
        line(9, 4, 14, 4); line(9, 8, 12, 8); line(9, 12, 10, 12)
    elif name == "more":
        painter.setBrush(color); painter.setPen(Qt.PenStyle.NoPen)
        for x in (3, 8, 13):
            painter.drawEllipse(QPointF(x, 8), 1, 1)
    painter.restore()


@lru_cache(maxsize=256)
def _cached_icon_pixmap(name: str, w2: int, h2: int, rgba_int: int, width20: int, dpr100: int):
    w = w2 / 2.0
    h = h2 / 2.0
    stroke_w = width20 / 20.0
    dpr = max(1.0, dpr100 / 100.0)
    pad = max(2, math.ceil(stroke_w * max(w, h) / 16.0) + 1)
    tw = max(1, math.ceil((w + 2 * pad) * dpr))
    th = max(1, math.ceil((h + 2 * pad) * dpr))
    pm = QPixmap(tw, th)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.translate(pad, pad)
    _draw_vector_icon(p, name, w, h, QColor.fromRgba(rgba_int), stroke_w)
    p.end()
    return pm, pad


_CACHEABLE_TRANSFORMS = (QTransform.TransformationType.TxNone, QTransform.TransformationType.TxTranslate)


def paint_icon(painter, name, rect, ink, width=1.5):
    """A consistent 16-unit stroke icon set, drawn without font glyph fallbacks."""
    w = rect.width()
    h = rect.height()
    if w <= 0 or h <= 0:
        return
    if painter.transform().type() in _CACHEABLE_TRANSFORMS and w <= 64 and h <= 64:
        dev = painter.device()
        dpr = dev.devicePixelRatioF() if (dev is not None and hasattr(dev, 'devicePixelRatioF')) else 1.0
        color = ink if isinstance(ink, QColor) else QColor(ink)
        pm, pad = _cached_icon_pixmap(
            name,
            round(w * 2),
            round(h * 2),
            color.rgba(),
            round(width * 20),
            round(max(1.0, dpr) * 100),
        )
        painter.drawPixmap(QPointF(rect.x() - pad, rect.y() - pad), pm)
        return
    painter.save()
    painter.translate(rect.x(), rect.y())
    _draw_vector_icon(painter, name, w, h, ink, width)
    painter.restore()
