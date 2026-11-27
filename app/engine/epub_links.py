"""EPUB-only link handling; no PDF geometry or image export."""
import re


def resolve_subset_links(md):
    """A selected chapter must not promise a jump to an absent chapter."""
    from translation_rules import MARKDOWN_LINK_RE
    anchors=set(re.findall(r'<a\s+id=["\x27]([^"\x27]+)["\x27]',md))
    def rewrite(link):
        destination=link['destination']
        if destination.startswith('#epub-') and destination[1:] not in anchors:
            return link['label']+'〔链接目标位于本次未导出章节〕'
        return link[0]
    return MARKDOWN_LINK_RE.sub(rewrite,md)
