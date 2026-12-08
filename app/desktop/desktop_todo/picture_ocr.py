"""Offline local OCR helper for Image Board previews, reusing bundled RapidOCR."""
import threading
from pathlib import Path
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

_ENGINE_LOCK = threading.RLock()
_ENGINE = None


def _get_engine():
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _ENGINE = RapidOCR()
        return _ENGINE


def _load_png_bytes(image_path):
    reader = QImageReader(str(image_path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        raise ValueError('无法读取图片文件。')
    max_side = 2400
    if max(image.width(), image.height()) > max_side:
        image = image.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    # Composite onto white so dark text on transparent PNG screenshots stays legible.
    flattened = QImage(image.size(), QImage.Format.Format_RGB32)
    flattened.fill(QColor('#FFFFFF'))
    painter = QPainter(flattened)
    painter.drawImage(0, 0, image)
    painter.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not flattened.save(buf, 'PNG'):
        raise ValueError('图片编码失败。')
    return bytes(data)


def _join_boxes_reading_order(results):
    items = []
    for box, text, score in results or []:
        cleaned = (text or '').strip()
        if not cleaned:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        items.append((y0, y1, (y0 + y1) / 2.0, max(1.0, y1 - y0), x0, x1, cleaned))
    if not items:
        return ''
    items.sort(key=lambda item: (item[2], item[4]))
    lines = []
    for item in items:
        placed = False
        for line in lines:
            ref = line[0]
            tolerance = max(ref[3], item[3]) * 0.55
            if abs(item[2] - ref[2]) <= tolerance:
                line.append(item)
                placed = True
                break
        if not placed:
            lines.append([item])
    output_lines = []
    for line in lines:
        line.sort(key=lambda item: item[4])
        parts = [line[0][6]]
        for prev, curr in zip(line, line[1:]):
            gap = curr[4] - prev[5]
            char_w = max(4.0, prev[3] * 0.6)
            prev_ascii = prev[6][-1].isascii() and prev[6][-1].isalnum()
            curr_ascii = curr[6][0].isascii() and curr[6][0].isalnum()
            sep = ' ' if (gap > char_w * 0.35 or (prev_ascii and curr_ascii)) else ''
            parts.append(sep + curr[6])
        output_lines.append(''.join(parts).strip())
    return '\n'.join(line for line in output_lines if line)


def recognize_image_file(image_path):
    path = Path(image_path)
    if not path.is_file():
        raise ValueError('图片副本不存在。')
    png_bytes = _load_png_bytes(path)
    engine = _get_engine()
    with _ENGINE_LOCK:
        results, _ = engine(png_bytes)
    return _join_boxes_reading_order(results)


class _OcrTask(QRunnable):
    def __init__(self, runner, seq, path):
        super().__init__()
        self.runner, self.seq, self.path = runner, seq, path

    def run(self):
        try:
            text = recognize_image_file(self.path)
            error = ''
        except Exception as exc:
            text = ''
            error = str(exc) or '离线识别失败。'
        try:
            self.runner.finished.emit(self.seq, text, error)
        except RuntimeError:
            pass


class PictureOcrRunner(QObject):
    finished = Signal(int, str, str)

    def start(self, seq, path):
        QThreadPool.globalInstance().start(_OcrTask(self, seq, path))
