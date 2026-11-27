"""题记引语及署名的保守识别规则。"""
import re


def quote_opens(text):
    text = re.sub(r'^\s*>\s*', '', text).lstrip()
    return text.startswith(('“', '‘', '"', '«', '「', '『'))


def explicit_attribution(text):
    """独占一行的破折号署名或明确的来源标签。"""
    text = re.sub(r'^\s*>\s*', '', text).strip()
    if len(text) > 140:
        return False
    if re.match(r'(?i)^(?:source|quoted from|出处|引自)\s*[:：]\s*\S', text):
        return True
    match = re.match(r'^[—–―-]\s*(\S.*)$', text)
    if not match:
        return False
    source = match[1]
    return bool(source[0].isupper() or '\u4e00' <= source[0] <= '\u9fff'
                or re.match(r"[^\W\d_][\w’'-]+(?:\s+[^\W\d_][\w’'-]+){1,5},\s*[“\"«]",source))


def layout_attribution(text, quote_x, source_x, previous_text='', quote_region=False):
    """无破折号署名须同时短小、右移，且位于已识别的引语之后。"""
    text = text.strip()
    words = text.split()
    significant = [w.strip('.,:;()[]“”"\'') for w in words
                   if w.lower().strip('.,:;()[]“”"\'') not in
                   {'a', 'an', 'and', 'as', 'at', 'by', 'for', 'from', 'in', 'of', 'on', 'or', 'the', 'to'}]
    offset = (source_x >= quote_x + 12
              or (quote_region and len(words) <= 4 and text.endswith(')')
                  and re.search(r'[.!?"”’]$', previous_text.strip())))
    return (offset and len(text) <= 100
            and 1 <= len(words) <= 12 and bool(significant)
            and all(w and w[0].isupper() for w in significant)
            and not re.search(r'[.!?。！？]$', text))


def split_inline_attribution(line):
    """OCR/转写把闭引号与署名放在同一行时拆开。"""
    if not quote_opens(line):
        return None
    # 同一 OCR 行中有多则带署名题记；仅在明确的闭引号—署名—开引号处切开。
    separated = re.sub(r'([”»」』])\s+([—–―-]\s+[^“«「『\n]{1,140}?)\s+(?=[“«「『])',
                       r'\1\n\2\n', line)
    if separated != line:
        parts = []
        for part in separated.splitlines():
            parts.extend(split_inline_attribution(part) or (part,))
        return tuple(parts)
    match = re.match(r'^(\s*>\s*)?(.*[”"’»」』])\s+([—–―-]\s*.+)$', line)
    if match and explicit_attribution(match[3]):
        prefix = match[1] or ''
        return prefix + match[2], prefix + match[3]
    return None


def split_epigraph_blocks(blocks):
    """文本格式中以署名为界，分开连续题记和后续正文。"""
    out = []
    for block in blocks:
        if block.startswith(('```', '~~~', '> [!')) or block.lstrip().startswith('#'):
            out.append(block)
            continue
        lines = []
        for line in block.splitlines():
            lines.extend(split_inline_attribution(line) or (line,))
        if not any(quote_opens(line) for line in lines):
            out.append(block)
            continue
        pieces, current = [], []
        quote_seen = False
        for line in lines:
            if quote_opens(line):
                if current and quote_seen and re.search(r'[”"’»」』]\s*$', current[-1]):
                    pieces.append('\n'.join(current))
                    current = []
                quote_seen = True
            if quote_seen and explicit_attribution(line) and current:
                pieces.append('\n'.join(current))
                pieces.append(line)
                current = []
                quote_seen = False
            else:
                current.append(line)
        if current:
            pieces.append('\n'.join(current))
        out.extend(pieces)
    return out
