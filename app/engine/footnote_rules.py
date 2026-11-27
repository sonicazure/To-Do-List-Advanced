"""把各格式的注释归到引用段后，成稿只使用普通的 [序号] 文字。"""
import re
from dataclasses import dataclass, field
from textwrap import dedent

from translation_rules import HTML_ANCHOR_RE, MARKDOWN_LINK_RE


DEFINITION_RE = re.compile(r'^ {0,3}\[\^([^\]\n]+)\]:\s*(.*)$')
REFERENCE_RE = re.compile(r'(?<!\\)\[\^([^\]\n]+)\]')
BLOCK_REFERENCE_RE = re.compile(r'\[\[#\^(fn-[\w-]+)\|([^\]]+)\]\]')
NOTE_HEADER_RE = re.compile(r'^>\s*\[!(?:note|warning)\]\s+(?:脚注|注释)(?:\s+([^\s（(:：]+))?(.*)$')
ANCHOR_RE = re.compile(r'<a\s+(?:id|name)=["\x27]([^"\x27<>]+)["\x27]\s*></a>', re.I)
CODE_RE = re.compile(r'(?<!`)(`+)(?!`)(.*?)\1(?!`)', re.S)


@dataclass(eq=False)
class Note:
    label: str
    text: str
    origin: int
    keys: list = field(default_factory=list)


def normalize_footnotes(blocks, pages_of=None):
    """返回分块、对应页码及注释块索引；不改写读取缓存或原文件。"""
    entries, notes, removed, back_targets = [], [], set(), set()
    continuation = None
    for origin, block in enumerate(blocks):
        # 代码中的脚注示例不是文档注释。
        if re.match(r'^\s*(?:`{3,}|~{3,}|---\s*\n|<!-- book-front:v1 )', block):
            entries.append((block, origin))
            continuation = None
            continue
        header = NOTE_HEADER_RE.match(block.splitlines()[0]) if block else None
        if header:
            label = header[1] or ''
            text = '\n'.join(re.sub(r'^> ?', '', line) for line in block.splitlines()[1:])
            keys = ['block:'+m[1] for m in re.finditer(r'(?m)^\s*\^(fn-[\w-]+)\s*$', text)]
            text = re.sub(r'(?m)^\s*\^fn-[\w-]+\s*$', '', text)
            keys.extend('anchor:'+m[1] for m in ANCHOR_RE.finditer(text))
            epub_note = any(key.startswith('anchor:') for key in keys)
            text = HTML_ANCHOR_RE.sub('', text).strip()
            # EPUB 的注释锚点位于 callout 前；只接管紧邻注释的锚点和分隔符。
            for previous in range(len(entries)-1, -1, -1):
                value, _ = entries[previous]
                if not isinstance(value, str):
                    break
                if value.strip() == '<!-- -->':
                    removed.add(previous)
                    epub_note = True
                elif ANCHOR_RE.fullmatch(value.strip()):
                    keys.append('anchor:'+ANCHOR_RE.fullmatch(value.strip())[1])
                    removed.add(previous)
                    epub_note = True
                else:
                    break
            leading = MARKDOWN_LINK_RE.match(text)
            removed_backlink = False
            if leading and leading['destination'].startswith('#epub-'):
                number = leading['label'].strip().strip('[] .)')
                if not label or number == label:
                    label = label or number
                    back_targets.add(leading['destination'][1:])
                    text = text[leading.end():].lstrip(' .)\t\n')
                    removed_backlink = True
            if label and epub_note and not removed_backlink:
                text = re.sub(r'^'+re.escape(label)+r'(?:[.)](?=\s)|(?=\s))\s*', '', text)
            if '未能唯一匹配' in header[2]:
                text += '\n（'+header[2].strip('（）：: ')+'）'
            note = Note(label, text, origin, keys)
            notes.append(note)
            entries.append((note, origin))
            continuation = None
            continue
        # Markdown 注释可有多个缩进续段，也可连续定义多条注释。
        if continuation is not None and all(not line.strip() or line.startswith(('    ', '\t'))
                                             for line in block.splitlines()):
            continuation.text += '\n\n'+dedent(block).strip()
            continue
        continuation = None
        plain, current = [], None
        for line in block.splitlines():
            definition = DEFINITION_RE.match(line)
            if definition:
                if plain:
                    entries.append(('\n'.join(plain), origin))
                    plain = []
                current = Note(definition[1] if definition[1].isdigit() else '', definition[2], origin,
                               ['md:'+definition[1].casefold()])
                notes.append(current)
                entries.append((current, origin))
            elif current is not None and (not line.strip() or line.startswith(('    ', '\t'))):
                current.text += '\n'+(line[4:] if line.startswith('    ') else line.lstrip('\t'))
            else:
                current = None
                plain.append(line)
        if plain:
            entries.append(('\n'.join(plain), origin))
        continuation = current

    used_labels = {note.label for note in notes if note.label}
    next_label = 1
    targets = {}
    for note in notes:
        if not note.label:
            while str(next_label) in used_labels:
                next_label += 1
            note.label = str(next_label)
            used_labels.add(note.label)
        for key in note.keys:
            targets.setdefault(key, note)

    attachments, rewritten, used = {}, {}, set()
    for index, (entry, _) in enumerate(entries):
        if index in removed or isinstance(entry, Note):
            continue
        if re.match(r'^\s*(?:`{3,}|~{3,}|---\s*\n|<!-- book-front:v1 )', entry):
            rewritten[index] = entry
            continue
        attached = []

        def reference(key, fallback):
            note = targets.get(key)
            if note is None:
                return fallback
            if note not in attached:
                attached.append(note)
            used.add(note)
            return '['+note.label+']'

        def rewrite(text):
            text = BLOCK_REFERENCE_RE.sub(lambda m: reference('block:'+m[1], '['+m[2]+']'), text)
            text = REFERENCE_RE.sub(lambda m: reference('md:'+m[1].casefold(), '['+m[1]+']'), text)
            return MARKDOWN_LINK_RE.sub(
                lambda m: reference('anchor:'+m['destination'][1:], m[0])
                if m['destination'].startswith('#') else m[0], text)

        # 不把行内代码中的 [^1] 当成一次引用。
        parts, end = [], 0
        for code in CODE_RE.finditer(entry):
            parts.extend((rewrite(entry[end:code.start()]), code[0]))
            end = code.end()
        parts.append(rewrite(entry[end:]))
        rewritten[index] = ''.join(parts)
        attachments[index] = attached

    remaining_targets = {m['destination'][1:] for text in rewritten.values()
                         for m in MARKDOWN_LINK_RE.finditer(text) if m['destination'].startswith('#')}
    obsolete = back_targets - remaining_targets
    out, mapping, note_indices = [], [] if pages_of is not None else None, {}

    def append(text, origin, note=None):
        if not text.strip():
            return
        if note is not None:
            note_indices[len(out)] = note.label
        out.append(text.strip())
        if mapping is not None:
            mapping.append(pages_of[origin])

    def append_note(note):
        append('['+note.label+'] '+note.text.strip(), note.origin, note)

    for index, (entry, origin) in enumerate(entries):
        if index in removed:
            continue
        if isinstance(entry, Note):
            if entry not in used:
                append_note(entry)
            continue
        text = ANCHOR_RE.sub(lambda m: '' if m[1] in obsolete else m[0], rewritten[index])
        append(text, origin)
        for note in attachments.get(index, []):
            append_note(note)
    return out, mapping, note_indices
