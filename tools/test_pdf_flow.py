"""Regression cases for distinguishing printed line wrapping from lineation."""
import unittest

from pdf_layout import mark_lineated_text
from pdf_structure import join_rich


def rows(texts, right_edges, *, page=0, left=145, start=122, page_width=612):
    return [
        dict(t=text, p=page, x=left, x1=right, y=start+i*12, ph=792,
             pw=page_width, s=9, text_size=9, font='Body', source_block=0)
        for i,(text,right) in enumerate(zip(texts,right_edges))
    ]


class PdfFlowTests(unittest.TestCase):
    def test_justified_prose_in_wide_margins(self):
        page=rows([
            'This text fills the available space and reaches the right margin.',
            'The same alignment holds good for the rest of the paragraph as it',
            'continues from one line of printed type to the next without any',
            'kind of deliberate break. The recognition code should keep all',
            'these lines in a single paragraph.',
        ], [470,469,471,468,292])
        for width in (612, 840, 1100):
            document=[[dict(row,pw=width) for row in page]]
            blocks,_=join_rich(document)
            self.assertEqual(blocks,[' '.join(row['t'] for row in page)])

    def test_ragged_right_prose(self):
        page=rows([
            'The paragraphs in this printed volume use a ragged right border',
            'instead of justification, so that the exact location of the',
            'margin sometimes varies with the space required by the following',
            'word. This is still all part of the same paragraph.',
            'The closing sentence is shorter.',
        ], [457,452,467,441,326])
        mark_lineated_text([page])
        self.assertFalse(any(row.get('hard_line') for row in page))

    def test_intentional_lines_and_page_continuation(self):
        verse=rows(['The last train', 'through the southern valleys', 'falls quiet',
                    'beneath a sky we cannot touch,'],[200,320,195,316],start=690)
        continuation=rows(['and leaves us', 'under the rain.'],[199,214],page=1,start=61)
        blocks,pages=join_rich([verse,continuation])
        self.assertEqual(pages,[{0,1}])
        self.assertEqual(blocks,['> '+'  \n> '.join(r['t'] for r in verse+continuation)])

    def test_numbered_running_head_does_not_split_prose(self):
        from pdf_layout import analyze_pages
        body=rows(['After turning the page, the reader reaches a new sentence.',
                   'The preceding line is part of an ordinary paragraph that',
                   'continues without a structural break.'],[470,470,350],start=137)
        header=dict(body[0],t='24 A SHORT RUNNING HEAD',y=114,s=8,
                    text_size=8,font='Header',x1=330)
        blocks,_=join_rich(analyze_pages([[header,*body]]))
        self.assertEqual(blocks,[' '.join(row['t'] for row in body)])


if __name__=='__main__':
    unittest.main()
