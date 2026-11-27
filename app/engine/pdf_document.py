"""Share PDF block preparation and source coverage across output modes."""
import json

from book_frontmatter import merge_front_pages, prepare_book_pages
from document_policy import filter_material
from execution_context import cache_path, check
from pdf_extract import annotate_footnote_rules, damaged_text_layer, native_page_rows
from pdf_layout import analyze_pages, mark_lineated_text
from pdf_structure import assemble_rich, split_body_footnotes
from translation_progress import atomic_text


def preceding_verse(path, body, selected, do_footnotes):
    """Read only native layout from the page before a selected run."""
    selected_set = set(selected)
    starts = [i for i, rows in zip(selected, body)
              if i > 0 and i - 1 not in selected_set and rows
              and rows[0]['y'] < .15 * rows[0]['ph']
              and not rows[0].get('chinese_layout')]
    if not starts:
        return {}
    import pymupdf
    preceding = {}
    with pymupdf.open(path) as document:
        outline = document.get_toc()
        for i in starts:
            check()
            page = document[i - 1]
            rows = native_page_rows(page, i - 1)
            if (damaged_text_layer(' '.join(row['t'] for row in rows))
                    or any('glyphless' in font[3].lower() for font in page.get_fonts())):
                continue
            pages = analyze_pages([annotate_footnote_rules(page, rows)], outline=outline)
            previous_body, _ = split_body_footnotes(pages, do_footnotes)
            mark_lineated_text(previous_body)
            lines = previous_body[0]
            if lines and lines[-1].get('hard_line'):
                preceding[i] = lines[-1]
    return preceding


def prepare_pdf_blocks(path, pages, page_indices, do_footnotes, *, body_layout=None):
    selected = list(range(len(pages))) if page_indices is None else list(page_indices)
    pages, special, engine = prepare_book_pages(path, pages, selected)
    body, notes = split_body_footnotes(pages, do_footnotes)
    if body_layout:
        body = body_layout(body)
    preceding = preceding_verse(path, body, selected, do_footnotes)
    md, mapping = assemble_rich(body, notes, preceding=preceding)
    if special:
        md, mapping = merge_front_pages(md, mapping, special)
    md, mapping, excluded = filter_material(md, mapping)

    coverage = cache_path('selection-coverage.json')
    if coverage:
        retained = {p + 1 for pg in mapping for p in pg}
        front_pages = {i + 1 for i, units in special.items() if not units}
        section_pages = {p + 1 for item in excluded for p in item['pages']}
        selected_pages = [i + 1 for i in selected]
        unrepresented = set(selected_pages) - retained - front_pages - section_pages
        atomic_text(coverage, json.dumps({
            'selected_pages': selected_pages,
            'excluded_front_pages': sorted(front_pages),
            'retained_pages': sorted(retained),
            'excluded_sections': excluded,
            'pages_without_blocks': sorted(unrepresented),
        }, ensure_ascii=False, indent=2))

    if not md.strip() and (special or excluded):
        md = '（所选范围仅包含按规则跳过的前置材料或致谢内容。）'
        mapping = [set()]
    return md, mapping, pages, engine
