"""纯文本格式读取；不发送文档图片，不启动宏。"""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import posixpath
from reference_rules import SECTION_BREAK
from heading_rules import heading_continues, join_heading_text, HEADING_WORD_RE, numbered_heading_level
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag
from xml.etree import ElementTree as ET


def decode_bytes_auto(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode('utf-8', errors='replace')


def read_text(path):
    data = Path(path).read_bytes()
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError('无法识别文本编码，请另存为 UTF-8 后重试。')


def strip_images(md):
    # 保留代码示例，仅移除实际 Markdown/HTML 图片和 Obsidian 图片嵌入。
    parts = re.split(r'(```.*?```|~~~.*?~~~|`[^`\n]*`)', md, flags=re.S)
    for i in range(0, len(parts), 2):
        text = re.sub(r'!\[[^\]]*\]\((?:[^()\n]|\([^()\n]*\))*\)', '', parts[i])
        text = re.sub(r'!\[[^\]]*\](?:\[[^\]]*\])?', '', text)
        text = re.sub(r'!\[\[[^\]]+\]\]', '', text)
        text = re.sub(r'<(?:img|image)\b[^>]*>', '', text, flags=re.I)
        parts[i] = text
    return ''.join(parts)


def clean_markdown_frontmatter(md):
    """提取白名单题录；转写工具的说明和附件索引不进入翻译正文。"""
    match = re.match(r'\A\ufeff?---\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)', md, re.S)
    metadata, raw = {}, {}
    if match:
        import yaml
        raw = yaml.safe_load(match[1]) or {}
        if not isinstance(raw, dict):
            raise ValueError('Markdown 题录必须是 YAML 键值格式。')
        for key in ('title', 'author', 'source', 'url'):
            value = raw.get(key)
            if isinstance(value, list):
                value = '、'.join(str(v) for v in value if isinstance(v, (str, int, float)))
            if isinstance(value, (str, int, float)) and str(value).strip():
                metadata[key] = re.sub(r'\s+', ' ', str(value)).strip()
        md = md[match.end():].lstrip()
    heading = re.match(r'\A#\s+([^\n]+)', md)
    if heading:
        hard_break=heading[1].rstrip('\r').endswith(('  ','\\'))
        title = heading[1].strip().rstrip('\\') if hard_break else heading[1].strip()
        end = heading.end()
        while True:
            remainder = md[end:]
            next_heading = re.match(r'\A([ \t]*\r?\n)*#\s+([^\n]+)', remainder)
            if not next_heading:
                plain=re.match(r'\A\r?\n([^\r\n]+)',remainder)
                if not plain or re.match(r'\s*(?:[#>|*`~<]|\[\^|[-+]\s|\d+[.)]\s)',plain[1]):break
                continuation=plain[1].strip();adjacent=True
                continuation_break=plain[1].endswith(('  ','\\'))
                consumed=plain.end()
            else:
                continuation = next_heading[2].strip()
                continuation_break=next_heading[2].rstrip('\r').endswith(('  ','\\'))
                adjacent = remainder.startswith(('\n#', '\r\n#'))
                consumed=next_heading.end()
            if not ((hard_break and adjacent) or heading_continues(title, continuation, adjacent)):
                break
            hard_break=continuation_break
            if hard_break:continuation=continuation.rstrip('\\')
            title = join_heading_text(title,continuation)
            end += consumed
        if not metadata.get('title'):
            metadata['title'] = title
        if metadata['title'] == title:
            md = md[end:].lstrip()
    # 仅对明确标记为转写导出的文档去掉正文之前的工具说明；普通文档引言保持原样。
    if raw.get('transcription_source') or raw.get('transcription_model'):
        body = re.search(r'(?m)^#{1,6}\s+(?:转录正文|转写正文|Transcript)\s*$', md, re.I)
        if body:
            md = md[body.start():]
    return md, metadata


def read_docx(path):
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    w = '{' + ns['w'] + '}'
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read('word/document.xml'))
        styles={}
        if 'word/styles.xml' in z.namelist():
            styles={el.get(w+'styleId'):el for el in ET.fromstring(z.read('word/styles.xml'))}
        notes = {}
        for kind in ('footnote', 'endnote'):
            name = f'word/{kind}s.xml'
            if name in z.namelist():
                for note in ET.fromstring(z.read(name)):
                    notes[kind, note.get(w+'id')] = ' '.join(t.text or '' for t in note.iter(w+'t'))

    def heading_level(el):
        style=el.find('w:pPr/w:pStyle',ns)
        ident=style.get(w+'val','') if style is not None else ''
        outline=el.find('w:pPr/w:outlineLvl',ns)
        visited=set()
        while True:
            if outline is not None:
                value=int(outline.get(w+'val','9'))
                return min(6,value+1) if 0<=value<9 else None
            node=styles.get(ident)
            name=node.find('w:name',ns) if node is not None else None
            label=name.get(w+'val','') if name is not None else ident
            match=re.fullmatch(r'(?:Heading|标题)\s*([1-9])',label,re.I)
            if match:return min(6,int(match[1]))
            if label.casefold() in ('title','标题'):return 1
            if node is None or ident in visited:return None
            visited.add(ident);outline=node.find('w:pPr/w:outlineLvl',ns)
            base=node.find('w:basedOn',ns);ident=base.get(w+'val','') if base is not None else ''

    def para(el):
        text, attached = [], []
        for node in el.iter():
            if node.tag == w+'t':
                text.append(node.text or '')
            elif node.tag in (w+'br', w+'cr'):
                text.append('  \n')
            elif node.tag == w+'tab':
                text.append('\t')
            elif node.tag in (w+'footnoteReference', w+'endnoteReference'):
                kind = node.tag.split('}')[1].replace('Reference', '')
                ident = node.get(w+'id')
                text.append(f'[{ident}]')
                if (kind, ident) in notes:
                    attached.append(f'> [!note] 注释 {ident}\n> {notes[kind, ident]}')
        value = ''.join(text).strip()
        level=heading_level(el)
        if level:
            value='#'*level+' '+re.sub(r'\s*\n\s*',' ',value)
        elif el.find('w:pPr/w:numPr', ns) is not None:
            value = '- ' + value
        return value, attached

    blocks = [];previous_title=False
    for el in root.find('w:body', ns):
        if el.tag == w+'p':
            text, attached = para(el)
            style=el.find('w:pPr/w:pStyle',ns)
            ident=style.get(w+'val','') if style is not None else ''
            node=styles.get(ident);name=node.find('w:name',ns) if node is not None else None
            kind=(name.get(w+'val','') if name is not None else ident).casefold()
            if text:
                if previous_title and kind in ('subtitle','副标题'):
                    blocks[-1]=join_heading_text(blocks[-1],text)
                else:blocks.append(text)
            previous_title=bool(text and not attached and kind in ('title','标题'))
            blocks.extend(attached)
        elif el.tag == w+'tbl':
            previous_title=False
            rows, attached = [], []
            for row in el.findall('w:tr', ns):
                cells = []
                for cell in row.findall('w:tc', ns):
                    values = []
                    for p in cell.findall('w:p', ns):
                        value, extra = para(p)
                        values.append(value.replace('|', '\\|').replace('\n', '<br>'))
                        attached.extend(extra)
                    cells.append('<br>'.join(values))
                rows.append(cells)
            if rows:
                width = max(map(len, rows))
                lines = ['| ' + ' | '.join(r + ['']*(width-len(r))) + ' |' for r in rows]
                lines.insert(1, '| ' + ' | '.join(['---']*width) + ' |')
                blocks.append('\n'.join(lines))
                blocks.extend(attached)
    return '\n\n'.join(blocks)


def read_doc(path):
    """旧二进制 DOC 经 Word 只读转换，或用 LibreOffice 转换成 DOCX。"""
    # 部分软件仅把 DOCX 后缀改为 DOC。
    # OLE DOC 内可能嵌有 ZIP 主题包，is_zipfile 单独使用会把它误认成 DOCX。
    with open(path, 'rb') as stream:
        is_package = stream.read(4) == b'PK\x03\x04'
    if is_package:
        with zipfile.ZipFile(path) as z:
            if 'word/document.xml' in z.namelist():
                return read_docx(path)
    with tempfile.TemporaryDirectory(prefix='translate-doc-') as folder:
        target = Path(folder)/'converted.docx'
        env = dict(os.environ, TRANSLATE_DOC_SOURCE=str(Path(path).resolve()),
                   TRANSLATE_DOC_TARGET=str(target))
        error = ''
        if os.name == 'nt':
            script = '''$ErrorActionPreference = 'Stop'
$word = $null; $doc = $null
try {
  $word = New-Object -ComObject Word.Application
  $word.Visible = $false
  $word.DisplayAlerts = 0
  $word.AutomationSecurity = 3
  $doc = $word.Documents.Open($env:TRANSLATE_DOC_SOURCE, $false, $true, $false)
  $doc.SaveAs2($env:TRANSLATE_DOC_TARGET, 16)
} finally {
  if ($doc) { $doc.Close(0); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc) }
  if ($word) { $word.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($word) }
}'''
            try:
                result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                        env=env, capture_output=True, timeout=120,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode == 0 and target.exists():
                    return read_docx(target)
                error = 'Word 转换失败。'
            except (OSError, subprocess.TimeoutExpired):
                error = 'Word 不可用或转换超时。'
        soffice = shutil.which('soffice')
        if not soffice:
            for base in ('PROGRAMFILES', 'PROGRAMFILES(X86)'):
                candidate = Path(os.environ.get(base, ''))/'LibreOffice/program/soffice.exe'
                if candidate.is_file():
                    soffice = str(candidate)
                    break
        if soffice:
            profile = (Path(folder)/'profile').as_uri()
            subprocess.run([soffice, f'-env:UserInstallation={profile}', '--headless', '--convert-to',
                            'docx', '--outdir', folder, str(Path(path).resolve())],
                           capture_output=True, check=True, timeout=120,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            converted = Path(folder)/(Path(path).stem+'.docx')
            if converted.exists():
                return read_docx(converted)
        raise RuntimeError(error + '读取 .doc 需要本机安装 Microsoft Word 或 LibreOffice；也可另存为 .docx。')


def html_to_md(html):
    from bs4 import BeautifulSoup
    from markdownify import markdownify
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup.find_all(['img', 'svg', 'image', 'script', 'style', 'head', 'video', 'audio']):
        tag.decompose()
    return markdownify(str(soup), heading_style='ATX').strip()


class AnchorHTML(HTMLParser):
    """在原始 XHTML 中记录章节锚点，不依赖标题文字猜章节。"""
    def __init__(self, html):
        super().__init__(convert_charrefs=False)
        self.offsets, self.lines = {}, [0]
        for m in re.finditer('\n', html):
            self.lines.append(m.end())
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ('id', 'name') and value:
                line, col = self.getpos()
                self.offsets[value] = self.lines[line-1]+col

    handle_startendtag = handle_starttag


@dataclass
class Chapter:
    title: str
    href: str
    markdown: str
    depth: int = 0


def read_epub_chapters(path):
    """读取 EPUB 2 NCX / EPUB 3 nav；按 spine 顺序与同文件锚点分割。"""
    from bs4 import BeautifulSoup
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read('META-INF/container.xml'))
        opf_path = next(n.get('full-path') for n in container.iter() if n.tag.endswith('rootfile'))
        opf = ET.fromstring(z.read(opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {n.get('id'): n.attrib for n in opf.iter() if n.tag.endswith('}item')}
        spine = next(n for n in opf.iter() if n.tag.endswith('}spine'))

        def resolve(base_path, href):
            file, frag = urldefrag(unquote(href))
            return posixpath.normpath(posixpath.join(posixpath.dirname(base_path), file)), frag

        toc = []
        nav = next((m for m in manifest.values() if 'nav' in m.get('properties', '').split()), None)
        if nav:
            nav_path = posixpath.normpath(posixpath.join(base, unquote(nav['href'])))
            soup = BeautifulSoup(z.read(nav_path), 'html.parser')
            nav_el = next((n for n in soup.find_all('nav') if 'toc' in n.get('epub:type', '').split()
                           or n.get('role') == 'doc-toc'), None)
            if nav_el:
                for a in nav_el.find_all('a', href=True):
                    file, frag = resolve(nav_path, a['href'])
                    toc.append((file, frag, a.get_text(' ', strip=True), max(0, len(a.find_parents('ol'))-1)))
        if not toc:
            ncx = manifest.get(spine.get('toc')) or next((m for m in manifest.values()
                  if m.get('media-type') == 'application/x-dtbncx+xml'), None)
            if ncx:
                ncx_path = posixpath.normpath(posixpath.join(base, unquote(ncx['href'])))
                root = ET.fromstring(z.read(ncx_path))
                def walk(node, depth=0):
                    for n in node:
                        if n.tag.endswith('}navPoint'):
                            content = next((v for v in n if v.tag.endswith('}content')), None)
                            label = next((v for v in n if v.tag.endswith('}navLabel')), None)
                            if content is not None:
                                file, frag = resolve(ncx_path, content.get('src', ''))
                                toc.append((file, frag, ''.join(label.itertext()).strip() if label is not None else file, depth))
                            walk(n, depth+1)
                        elif not n.tag.endswith('}navPoint'):
                            walk(n, depth)
                walk(root)
        from epub_structure import book_context,to_markdown
        documents={}
        for ref in spine:
            item=manifest.get(ref.get('idref'))
            if item and item.get('media-type') in ('application/xhtml+xml','text/html'):
                file=posixpath.normpath(posixpath.join(base,unquote(item['href'])))
                documents[file]=decode_bytes_auto(z.read(file))
        documents,targets=book_context(documents,toc)
        chapters, seen = [], set()
        for ref in spine:
            item = manifest.get(ref.get('idref'))
            if not item or item.get('media-type') not in ('application/xhtml+xml', 'text/html'):
                continue
            if 'nav' in item.get('properties', '').split():
                continue
            file = posixpath.normpath(posixpath.join(base, unquote(item['href'])))
            if file in seen:
                continue
            seen.add(file)
            html = documents[file]
            anchors = AnchorHTML(html).offsets
            entries = []
            for target, frag, title, depth in toc:
                if target == file:
                    if frag and frag not in anchors:
                        raise ValueError(f'EPUB 目录锚点不存在：{file}#{frag}，无法可靠划分章节。')
                    entries.append((anchors[frag] if frag else 0, title, frag, depth))
            entries.sort(key=lambda x: x[0])
            unique = {e[0]: e for e in reversed(entries)}
            entries = [unique[k] for k in sorted(unique)]
            if not entries:
                soup = BeautifulSoup(html, 'html.parser')
                heading = soup.find(re.compile('^h[1-6]$')) or soup.find('title')
                entries = [(0, heading.get_text(' ', strip=True) if heading else Path(file).stem, '', 0)]
            elif entries[0][0] > 0:
                prefix = to_markdown(html[:entries[0][0]],file,targets,html_to_md)
                if prefix:
                    entries.insert(0, (0, '章节前文 · '+entries[0][1], '', 0))
            for i, (start, title, frag, depth) in enumerate(entries):
                end = entries[i+1][0] if i+1 < len(entries) else len(html)
                text = to_markdown(html[start:end],file,targets,html_to_md,include_file_anchor=i==0)
                if text:
                    chapters.append(Chapter(title, file+('#'+frag if frag else ''), text, depth))
        if not chapters:
            raise ValueError('EPUB 中没有可读取的文字章节（可能已加密或仅包含图片）。')
        return chapters


def read_document(path):
    suffix = path.suffix.lower()
    if suffix in ('.md', '.txt'):
        text = read_text(path)
        if suffix=='.md':return strip_images(text),'直接读取文字'
        lines=text.splitlines()
        for i,line in enumerate(lines):
            if ((i==0 or not lines[i-1].strip()) and (i+1==len(lines) or not lines[i+1].strip())
                    and len(line)<140 and not re.search(r'[.!;。！；]$',line)):
                numbered=numbered_heading_level(line)
                if HEADING_WORD_RE.match(line) or (numbered and (numbered>2 or re.match(
                        r'(?i)^(?:chapter|part|section|chapitre|kapitel|第)',line))):
                    lines[i]='#'*(numbered or 2)+' '+line
        return '\n'.join(lines),'直接读取文字'
    if suffix == '.docx':
        return read_docx(path), 'DOCX文字提取'
    if suffix == '.doc':
        return read_doc(path), 'DOC转换＋文字提取'
    if suffix == '.epub':
        return f'\n\n{SECTION_BREAK}\n\n'.join(c.markdown for c in read_epub_chapters(path)), 'EPUB目录／阅读顺序提取'
    raise ValueError(f'不支持的文件格式：{suffix}')
