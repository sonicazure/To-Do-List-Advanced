"""EPUB layout headings, notes and book-local destinations without losing prose.

优化：单次构建每个 XHTML 的 BeautifulSoup DOM 并原地复用，减少重复解析开销。
"""
import hashlib
import posixpath
import re
from urllib.parse import unquote, urldefrag, urlsplit
from bs4 import BeautifulSoup, NavigableString


HEADING_CLASSES = {
    'partnum': 1, 'parttitle': 1, 'parttitle0': 1, 'partsubtitle': 1,
    'chapnum': 2, 'chapnum10': 2, 'chaptitle': 2, 'chaptitle0': 2,
    'head1': 3, 'head2': 4, 'head3': 5, 'head4': 6,
    'bmtitle': 2, 'bmhead1': 3, 'bmhead2': 4,
}
_STRIP_TAGS = ('img', 'svg', 'image', 'script', 'style', 'head', 'video', 'audio')
_H12_RE = re.compile('^h[12]$')
_H16_RE = re.compile('^h[1-6]$')
_EXCL_BEFORE_EPUB_RE = re.compile(r'(?<!\\)!(?=\[[^\]\n]*\]\(#epub-)')
_EXCL_BEFORE_ANCHOR_EPUB_RE = re.compile(r'(?<!\\)!(?=(?:<a\s+id="[^"]+"></a>)*\[[^\]\n]*\]\(#epub-)')
_ADJACENT_NOTE_RE = re.compile(r'\n>\s*(?=\[!note\])')
_NOTE_NUM_RE = re.compile(r'\s*(\d+)')


def target_id(file, fragment=''):
    return 'epub-' + hashlib.sha256((file + '#' + fragment).encode()).hexdigest()[:20]


def local_target(file, href):
    if urlsplit(href).scheme or href.startswith('//'):
        return None
    path, fragment = urldefrag(unquote(href))
    return (posixpath.normpath(posixpath.join(posixpath.dirname(file), path)) if path else file, fragment)


def _note_node(node):
    return (
        set(node.get('class', [])) & {'footnote', 'footnote-t', 'endnote'}
        or node.get('role') in ('doc-footnote', 'doc-endnote')
        or set(node.get('epub:type', '').split()) & {'footnote', 'endnote'}
    )


def book_context(documents, toc):
    """Only retain anchors actually referenced in the book; discard scan-position IDs.

    单次解析每个文档为 BeautifulSoup 并在原地完成标题/注脚改写，避免双重解析。
    """
    soups = {}
    known = set()
    referenced = set()
    prepared = {}

    for file, html in documents.items():
        soup = BeautifulSoup(html, 'html.parser')
        soups[file] = soup
        known.add((file, ''))
        known.update((file, str(t.get('id') or t.get('name'))) for t in soup.select('[id],a[name]'))
        for link in soup.find_all('a', href=True):
            target = local_target(file, link['href'])
            if target is not None:
                referenced.add(target)

    referenced.update((file, fragment) for file, fragment, *_ in toc)
    targets = {target: target_id(*target) for target in referenced & known}

    toc_by_file = {}
    for target_file, fragment, *_ in toc:
        if fragment:
            toc_by_file.setdefault(target_file, []).append(fragment)

    for file, soup in soups.items():
        for tag in list(soup.find_all(True)):
            classes = set(tag.get('class', []))
            levels = [level for name, level in HEADING_CLASSES.items() if name in classes]
            if levels and tag.name not in ('a', 'span'):
                tag.name = 'h' + str(min(levels))
        # Chapter number/title are one semantic heading, not two translated headings.
        for tag in list(soup.find_all(_H12_RE)):
            if tag.attrs is None:
                continue
            classes = set(tag.get('class', []))
            if not classes & {'chapnum', 'chapnum10', 'partnum'}:
                continue
            following = tag.find_next_sibling()
            while following is not None and following.name == tag.name and set(following.get('class', [])) & {
                    'chaptitle', 'chaptitle0', 'parttitle', 'parttitle0', 'partsubtitle'}:
                tag.append(NavigableString(' '))
                if following.get('id'):
                    alias = soup.new_tag('a', id=following['id'])
                    tag.append(alias)
                for child in list(following.contents):
                    tag.append(child.extract())
                next_tag = following.find_next_sibling()
                following.decompose()
                following = next_tag
        for fragment in toc_by_file.get(file, ()):
            anchor = soup.find(id=fragment) or soup.find('a', attrs={'name': fragment})
            if anchor is None:
                continue
            heading = anchor if _H16_RE.fullmatch(anchor.name or '') else anchor.find_parent(_H16_RE)
            if heading is not None and heading is not anchor:
                heading['id'] = fragment
                anchor.attrs.pop('id', None)
                anchor.attrs.pop('name', None)
        for tag in list(soup.find_all(['div', 'aside', 'section', 'li', 'p'])):
            classes = set(tag.get('class', []))
            if _note_node(tag):
                nested = tag.find(lambda node: node is not tag and node.name in ('div', 'aside', 'section', 'li', 'p') and _note_node(node))
                if nested is not None:
                    continue
                tag.name = 'blockquote'
                tag.insert_before(NavigableString('\n\nZXQEPUBNOTEBREAKQXZ\n\n'))
                number = _NOTE_NUM_RE.match(tag.get_text(' ', strip=True))
                header = soup.new_tag('p')
                header.string = '[!note] 注释' + (' ' + number[1] if number else '')
                tag.insert(0, header)
            elif classes & {'blockquote', 'blockquote1'}:
                tag.name = 'blockquote'
        prepared[file] = str(soup)
    return prepared, targets


def to_markdown(html, file, targets, converter=None, include_file_anchor=False):
    from markdownify import markdownify

    soup = BeautifulSoup(html, 'html.parser')
    for media in soup.find_all(list(_STRIP_TAGS)):
        media.decompose()
    anchors = []
    for tag in list(soup.select('[id],a[name]')):
        fragment = str(tag.get('id') or tag.get('name'))
        ident = targets.get((file, fragment))
        if ident:
            token = f'ZXQEPUBANCHOR{len(anchors)}QXZ'
            anchors.append((token, f'<a id="{ident}"></a>'))
            tag.insert_before(NavigableString(token))
        tag.attrs.pop('id', None)
        tag.attrs.pop('name', None)
    for link in soup.find_all('a', href=True):
        target = local_target(file, link['href'])
        if target in targets:
            link['href'] = '#' + targets[target]

    if converter is None or getattr(converter, '__name__', '') == 'html_to_md':
        text = markdownify(str(soup), heading_style='ATX').strip()
    else:
        text = converter(str(soup))
    # A sentence ending in ! immediately followed by a note must not become
    # Markdown's ![image] syntax. Actual images are still protected tokens here.
    text = _EXCL_BEFORE_EPUB_RE.sub(r'\\!', text)
    text = text.replace('ZXQEPUBNOTEBREAKQXZ', '\n\n<!-- -->\n\n')
    # markdownify joins adjacent blockquotes with quoted blank lines; separate
    # explicit note headers so one chapter's endnotes cannot become one request.
    text = _ADJACENT_NOTE_RE.sub('\n\n<!-- -->\n\n> ', text)
    for token, anchor in anchors:
        text = text.replace(token, anchor)
    text = _EXCL_BEFORE_ANCHOR_EPUB_RE.sub(r'\\!', text)
    if include_file_anchor and (file, '') in targets:
        text = f'<a id="{targets[file, ""]}"></a>\n\n' + text
    return text.strip()
