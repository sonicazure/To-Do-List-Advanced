"""原文归档与译稿共用的输出文件命名规则。"""
import hashlib
import re
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from bibliographic_credit import first_author, filename_credit, pdf_catalog_credit, pdf_credit, text_value, usable_author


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


def document_metadata(path):
    """Read whole-document bibliographic fields locally, regardless of the selected pages."""
    path = Path(path)
    fallback = filename_credit(path.stem)
    metadata = {}
    try:
        if path.suffix.lower() == '.pdf':
            import pymupdf
            with pymupdf.open(path) as doc:
                metadata = {key: _value(doc.metadata.get(key, '')) for key in ('title', 'author')}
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
                    if catalog and metadata['author']==catalog['author']:
                        metadata['author_role'] = catalog['author_role']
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
                              if n.tag == '{http://purl.org/dc/elements/1.1/}'+tag]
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


def _safe(text):
    text = unicodedata.normalize('NFC', str(text))
    text = text.translate(str.maketrans({':': '：', '/': '／', '\\': '＼', '?': '？',
                                      '*': '＊', '"': '＂', '<': '＜', '>': '＞', '|': '｜'}))
    return re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f\x7f]', '', text)).strip(' .')


def _short(text, units):
    if len(text.encode('utf-16-le')) <= units*2:
        return text
    digest = hashlib.sha256(text.encode()).hexdigest()[:10]
    return text.encode('utf-16-le')[:(units-12)*2].decode('utf-16-le', errors='ignore').rstrip(' .')+'-'+digest


def make_output_path(path, directory, range_label='', kind='bilingual', metadata=None):
    path, directory = Path(path), Path(directory)
    if kind == 'bilingual':
        metadata = document_metadata(path) if metadata is None else metadata
        author = _safe(first_author(metadata.get('author'))) or '作者不详'
        title = _safe(metadata.get('title') or path.stem) or '未命名文稿'
        scope = range_label
        if scope.startswith('pages-'):
            scope = scope[6:].replace('_', ',')
        elif scope.startswith('chapters-'):
            scope = '章节'+scope[9:].replace('_', ',')
        prefix = _short(_safe(scope), 60)+'_' if scope else ''
        # Leave space for version numbers, incomplete drafts and atomic-write temporary names.
        budget = max(55, min(180, 230-len(str(directory))))
        author = _short(author, min(45, budget//3))
        prefix = _short(prefix, min(65, budget//2))
        title = _short(title, max(15, budget-len(prefix)-len(author)-1))
        return directory / f'{prefix}{author}：{title}.md'
    # Original-text archives retain their separate, explicit naming convention.
    # 非 PDF 带格式名，防止同名 PDF/EPUB/TXT 覆盖彼此。
    base = path.stem + (('-'+path.suffix[1:].lower()) if path.suffix.lower() != '.pdf' else '')
    suffix = '-'+range_label if range_label else ''
    if len(suffix) > 90:
        suffix = suffix[:65]+'-'+hashlib.sha256(suffix.encode()).hexdigest()[:12]
    if len(base) > 110:
        base = base[:90]+'-'+hashlib.sha256(base.encode()).hexdigest()[:12]
    return directory / f'{base}-{kind}{suffix}.md'
