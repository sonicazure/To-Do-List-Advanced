"""原文归档与译稿共用的输出文件命名规则（严格 Windows MAX_PATH UTF-16 预算与保留名防护）。"""
import hashlib
import re
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from bibliographic_credit import first_author, filename_credit, pdf_catalog_credit, pdf_credit, text_value, usable_author

_WINDOWS_RESERVED_NAMES = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def _value(value):
    text = text_value(value)
    if re.fullmatch(r'(?i)(?:untitled(?:[- ]\d+)?|unknown|anonymous|author|user|admin(?:istrator)?|Microsoft Word.*|document\d*)', text):
        return ''
    return text if not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', text) else ''


def _author_credit(value):
    if isinstance(value, (list, tuple)):
        return '、'.join(filter(None, (_author_credit(v) for v in value)))
    if isinstance(value, dict):
        return _author_credit(value.get('name', ''))
    return str(value or '').strip()


def _extract_pdf_metadata(doc, metadata, fallback):
    raw_meta = doc.metadata or {}
    for key in ('title', 'author'):
        metadata[key] = _value(raw_meta.get(key, ''))
    metadata['author'] = usable_author(metadata['author'])
    if not metadata['author']:
        # XMP can carry the actual creators even when the PDF Info field is empty.
        xmp = doc.get_xml_metadata()
        if xmp:
            try:
                root = ET.fromstring(xmp)
                metadata['author'] = usable_author('、'.join(
                    text_value(''.join(item.itertext()))
                    for creator in root.iter('{http://purl.org/dc/elements/1.1/}creator')
                    for item in creator.iter('{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li')))
            except ET.ParseError:
                pass
    if not metadata['author'] or not metadata['title']:
        catalog = pdf_catalog_credit(doc)
        credit = catalog or pdf_credit(doc, metadata, fallback)
        if not metadata['author']:
            metadata['author'] = credit.get('author', '')
        if not metadata['title']:
            metadata['title'] = credit.get('title', '')
        if catalog and metadata['author'] == catalog['author']:
            metadata['author_role'] = catalog['author_role']


def document_metadata(path, *, pdf_doc=None):
    """Read whole-document bibliographic fields locally, regardless of the selected pages."""
    path = Path(path)
    fallback = filename_credit(path.stem)
    metadata = {}
    try:
        if path.suffix.lower() == '.pdf':
            if pdf_doc is not None:
                _extract_pdf_metadata(pdf_doc, metadata, fallback)
            else:
                import pymupdf
                with pymupdf.open(path) as doc:
                    _extract_pdf_metadata(doc, metadata, fallback)
        elif path.suffix.lower() == '.md':
            from document_readers import read_text, clean_markdown_frontmatter
            text = read_text(path)
            _, metadata = clean_markdown_frontmatter(text)
            # Preserve the first element of YAML author lists (including name mappings).
            front = re.match(r'\A\ufeff?---\r?\n(.*?)\r?\n(?:---|\.\.\.)\s*(?:\n|$)', text, re.S)
            if front:
                import yaml
                raw = yaml.safe_load(front[1])
                if isinstance(raw, dict) and raw.get('author'):
                    metadata['author'] = _author_credit(raw['author'])
        elif path.suffix.lower() in ('.docx', '.epub'):
            with zipfile.ZipFile(path) as archive:
                if path.suffix.lower() == '.docx':
                    member = 'docProps/core.xml'
                else:
                    container = ET.fromstring(archive.read('META-INF/container.xml'))
                    member = next(n.get('full-path') for n in container.iter() if n.tag.endswith('rootfile'))
                root = ET.fromstring(archive.read(member))
                for key, tag in (('title', 'title'), ('author', 'creator')):
                    values = [''.join(n.itertext()) for n in root.iter()
                              if n.tag == '{http://purl.org/dc/elements/1.1/}' + tag]
                    value = '、'.join(values) if key == 'author' else next(iter(values), '')
                    metadata[key] = value
    except (OSError, ValueError, KeyError, StopIteration, zipfile.BadZipFile, ET.ParseError):
        # Missing optional metadata never prevents translation; original files remain unchanged.
        pass
    metadata['author'] = usable_author(metadata.get('author'))
    result = {key: _value(metadata.get(key)) or fallback[key] for key in ('title', 'author')}
    if metadata.get('author_role'):
        result['author_role'] = metadata['author_role']
    return result


def _utf16_units(text):
    return len(str(text).encode('utf-16-le')) // 2


def _safe(text):
    text = unicodedata.normalize('NFC', str(text))
    text = text.translate(str.maketrans({':': '：', '/': '／', '\\': '＼', '?': '？',
                                         '*': '＊', '"': '＂', '<': '＜', '>': '＞', '|': '｜'}))
    cleaned = re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f\x7f]', '', text)).strip(' .')
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = '_' + cleaned
    return cleaned


def _short(text, units):
    if units <= 0:
        return ''
    if _utf16_units(text) <= units:
        return text
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:10]
    suffix = '-' + digest
    budget = max(1, units - _utf16_units(suffix))
    out, used = [], 0
    for ch in text:
        w = _utf16_units(ch)
        if used + w > budget:
            break
        out.append(ch)
        used += w
    head = ''.join(out).rstrip(' .-_')
    return (head + suffix) if head else digest[:units]


def _safe_filename_budget(directory):
    """按 UTF-16 代码单元计算安全文件名（不含 .md）预算，预留 -未完成.md / -v99 / 原子临时后缀。"""
    dir_units = _utf16_units(str(directory))
    # 259 (Windows MAX_PATH - 1) - 1 (\) - 3 (.md) - 26 (临时/版本/未完成余量) = 229
    return max(24, min(180, 229 - dir_units))


def make_output_path(path, directory, range_label='', kind='bilingual', metadata=None):
    path, directory = Path(path), Path(directory)
    budget = _safe_filename_budget(directory)
    if kind == 'bilingual':
        metadata = document_metadata(path) if metadata is None else metadata
        author = _safe(first_author(metadata.get('author'))) or '作者不详'
        title = _safe(metadata.get('title') or path.stem) or '未命名文稿'
        scope = range_label
        if scope.startswith('pages-'):
            scope = scope[6:].replace('_', ',')
        elif scope.startswith('chapters-'):
            scope = '章节' + scope[9:].replace('_', ',')
        prefix_core = _safe(scope) if scope else ''
        prefix = (_short(prefix_core, min(55, max(12, budget // 3))) + '_') if prefix_core else ''
        author = _short(author, min(42, max(12, budget // 3)))
        used = _utf16_units(prefix) + _utf16_units(author) + 1  # 全角冒号
        title = _short(title, max(12, budget - used))
        return directory / f'{prefix}{author}：{title}.md'
    # Original-text archives retain their separate, explicit naming convention.
    # 非 PDF 带格式名，防止同名 PDF/EPUB/TXT 覆盖彼此。
    ext_tag = ('-' + path.suffix[1:].lower()) if path.suffix.lower() != '.pdf' else ''
    base = (_safe(path.stem) or '未命名文稿') + ext_tag
    suffix = ('-' + _safe(range_label)) if range_label else ''
    if _utf16_units(suffix) > 65:
        suffix = '-' + _short(suffix.lstrip('-'), 64)
    fixed_units = _utf16_units(f'-{kind}{suffix}')
    base = _short(base, max(16, budget - fixed_units))
    return directory / f'{base}-{kind}{suffix}.md'
