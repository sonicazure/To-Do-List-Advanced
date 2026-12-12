"""Text layout for native task labels and the plain-text inline editor.

All tracking adjustments live on QTextLayout, outside the string, clipboard
and undo stack. Widths are logical pixels, text offsets in Qt are UTF-16.
"""
import re
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import (QFont, QFontMetricsF, QTextBlockFormat, QTextCharFormat,
                           QTextCursor, QTextLayout, QTextOption)

_OPEN = '【《〈「『（“‘〔〖'
_CLOSE = '。，、'
_IDEOGRAPHS = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]')
_BOUNDARY = re.compile(
    r'(?<=[a-zA-Z0-9])(?=[一-鿿])|(?<=[一-鿿])(?=[a-zA-Z0-9])'
)
_LONG = 1800


@lru_cache(maxsize=128)
def _metrics(font_key):
    font = QFont()
    font.fromString(font_key)
    fm = QFontMetricsF(font)
    em = fm.horizontalAdvance('中')
    # LineDistanceHeight adds leading below *every* line, including the last.
    leading = max(2, min(5, round(1.52 * em - fm.height())))
    hanging = {c: max(0, min(7, round(fm.tightBoundingRect(c).left() - 1))) for c in _OPEN}
    gaps = {}
    for char in _CLOSE:
        advance = fm.horizontalAdvance(char)
        free = advance - fm.tightBoundingRect(char).right()
        gaps[char] = max(0, min(.375 * em, free - .11 * em))
    return em, leading, hanging, gaps


def prepare_task_document(doc, font, text):
    """Set up a fresh document before attaching edit signals."""
    _, leading, hanging, _ = _metrics(font.toString())
    inset = hanging.get(text[:1], 0)
    doc.setUndoRedoEnabled(False)
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    option = QTextOption()
    option.setAlignment(Qt.AlignLeft)
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    option.setUseDesignMetrics(False)
    doc.setDefaultTextOption(option)
    doc.setPlainText(text)
    cursor = QTextCursor(doc)
    cursor.select(QTextCursor.Document)
    fmt = QTextBlockFormat()
    fmt.setLineHeight(leading, QTextBlockFormat.LineDistanceHeight.value)
    fmt.setLeftMargin(inset)
    cursor.mergeBlockFormat(fmt)
    if inset:
        cursor.setPosition(0)
        fmt.setTextIndent(-inset)
        cursor.setBlockFormat(fmt)
    doc.setUndoRedoEnabled(True)
    return inset, leading


@lru_cache(maxsize=512)
def _tracking(units):
    fmt = QTextCharFormat()
    fmt.setFontLetterSpacingType(QFont.AbsoluteSpacing)
    fmt.setFontLetterSpacing(units / 64)
    return fmt


def _ranges(spacing):
    # Qt stores glyph advances in 1/64 px units. Group adjacent equal values
    # to minimize formatting boundaries on long runs of Chinese text.
    ranges = []
    last = None
    for offset, units in sorted(spacing.items()):
        if units == last and offset == ranges[-1].start + ranges[-1].length:
            ranges[-1].length += 1
        elif units:
            run = QTextLayout.FormatRange()
            run.start, run.length = offset, 1
            run.format = _tracking(units)
            ranges.append(run)
        last = units if units else None
    return ranges


def _apply(doc, block, spacing):
    layout = block.layout()
    layout.setFormats(_ranges(spacing))
    doc.markContentsDirty(block.position(), block.length())
    doc.documentLayout().blockBoundingRect(block)


def _space_scripts(layout, text, em, spacing):
    """Allow a small optical gap where scripts meet without rewrapping."""
    for i in range(layout.lineCount()):
        line = layout.lineAt(i)
        start = line.textStart()
        chunk = text[start:start + line.textLength()].rstrip()
        boundaries = [start + m.start() - 1 for m in _BOUNDARY.finditer(chunk)]
        if boundaries:
            spare = max(0, int((line.width() - line.horizontalAdvance()) * 64))
            gap = min(round(.125 * em * 64), spare // len(boundaries))
            if gap:
                for pos in boundaries:
                    spacing[pos] = spacing.get(pos, 0) + gap


def layout_task(doc, width):
    """Use Qt's line breaking and shaping, then refine horizontal spacing."""
    doc.setTextWidth(width)
    em, _, _, gaps = _metrics(doc.defaultFont().toString())
    block = doc.begin()
    while block.isValid():
        text = block.text()
        layout = block.layout()
        if layout.preeditAreaText():
            block = block.next()
            continue
        # Keep UTF-16 offsets for emoji, never change a surrogate or combining mark.
        if len(text) + 1 != block.length():
            text = re.sub(r'[\U00010000-\U0010ffff]', '\ufffc\ufffc', text)
        # Keep tab stops exact. Avoid building thousands of shaping runs per
        # keystroke for a pasted wall of text.
        if doc.characterCount() > _LONG or '\t' in text:
            if layout.formats():
                _apply(doc, block, {})
            block = block.next()
            continue
        spacing = {i: -round(gaps[ch] * 64) for i, ch in enumerate(text) if ch in gaps}
        if layout.formats() or spacing:
            _apply(doc, block, spacing)
        else:
            doc.documentLayout().blockBoundingRect(block)
        count = layout.lineCount()
        # Try a small, bounded tightening only if it removes a stranded tail.
        if count > 1 and layout.lineAt(count - 1).horizontalAdvance() < em * 3.5:
            tighter = spacing.copy()
            for m in _IDEOGRAPHS.finditer(text):
                tighter[m.start()] = -round(.043 * em * 64)
            if tighter != spacing:
                _apply(doc, block, tighter)
                if layout.lineCount() < count:
                    spacing = tighter
                else:
                    _apply(doc, block, spacing)
        final = spacing.copy()
        _space_scripts(layout, text, em, final)
        if final != spacing:
            before = tuple(layout.lineAt(i).textLength() for i in range(layout.lineCount()))
            _apply(doc, block, final)
            # A font may reshape a ligature at a format boundary.
            if before != tuple(layout.lineAt(i).textLength() for i in range(layout.lineCount())):
                _apply(doc, block, spacing)
        block = block.next()
    return doc.size().height()
