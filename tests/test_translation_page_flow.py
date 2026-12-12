import json
import tempfile
import unittest
from pathlib import Path

import fitz

from papers.translated_pdf import _place_translations, _visible_drawings
from papers.translation_flow import extend_page


def row(page, key, source, translation):
    box, = page.search_for(source)
    bounds = [v/d for v,d in zip(box, (page.rect.width,page.rect.height)*2)]
    return dict(id=key, kind="text", source=source, translation=translation, bounds=json.dumps(bounds))


class TranslationPageFlowTests(unittest.TestCase):
    def test_v5_completed_export_keeps_cached_translation_for_new_render(self):
        from infra.runtime_paths import RuntimePaths
        from papers.library import LibraryStore

        with tempfile.TemporaryDirectory() as root:
            paths = RuntimePaths.from_root(Path(root))
            store = LibraryStore(paths)
            with store.db() as db:
                db.execute("INSERT INTO documents(id,name,sha256,size_bytes,pages,created_at) VALUES('d','d','h',1,1,'now')")
                db.execute("INSERT INTO translation_jobs(document_id,state,updated_at,layout_ready) VALUES('d','complete','now',1)")
                db.execute("INSERT INTO translation_segments VALUES('d',1,'s','text','[]','source','cached')")
                db.execute("PRAGMA user_version=5")
            store = LibraryStore(paths)
            with store.db() as db:
                self.assertEqual(tuple(db.execute("SELECT state,layout_ready FROM translation_jobs").fetchone()),("idle",1))
                self.assertEqual(db.execute("SELECT translation FROM translation_segments").fetchone()[0],"cached")

    def test_body_below_ruled_algorithm_stays_in_its_column(self):
        for title in ("Short label", "Long translated caption " * 12):
            with self.subTest(title=title), fitz.open() as doc:
                page = doc.new_page(width=340, height=300)
                page.insert_text((24,57), "Algorithm 1 Routing", fontsize=10)
                box, = page.search_for("Algorithm 1 Routing")
                for y in (box.y0-1,box.y1+1):
                    page.draw_line((24,y),(200,y))
                page.draw_rect((24,70,200,175), fill=(.4,.4,.4))
                marker = fitz.Rect(30,80,190,170)
                before = page.get_pixmap(clip=marker).digest
                page.insert_text((24,205), "Following discussion", fontsize=11)
                _place_translations(page,[row(page,"caption","Algorithm 1 Routing",title),
                                          row(page,"body","Following discussion","Body after plot")])
                self.assertEqual(page.rect.height,300)
                self.assertEqual(page.get_pixmap(clip=marker).digest,before)
                self.assertTrue(page.search_for("Body after plot")[0].y0 > 175)
                label = "Algorithm 1 Routing" if len(title)>50 else title
                self.assertAlmostEqual(page.search_for(label)[0].y0,box.y0,delta=3)

    def test_clipped_chart_does_not_block_text_above_plot(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=300)
            page.draw_line((25,-170),(190,230))
            xref, = page.get_contents()
            # A publisher's plot clips a curve extending above the page.
            doc.update_stream(xref,b"q 20 60 180 60 re W n\n"+doc.xref_stream(xref)+b"\nQ")
            boxes = [p["rect"] for p in _visible_drawings(page)]
            self.assertTrue(boxes)
            self.assertTrue(all(r.y0>=180 and r.y1<=240 for r in boxes))
            page.insert_text((30,50),"Text above plot")
            _place_translations(page,[row(page,"body","Text above plot","Translated prose")])
            self.assertEqual(page.rect.height,300)
            self.assertLess(page.search_for("Translated")[0].y1,160)

    def test_real_overflow_precedes_a_single_selectable_footer(self):
        with fitz.open() as doc:
            page = doc.new_page(width=340, height=300)
            page.insert_text((30,55),"Original paragraph here.", fontsize=11)
            footer = "Authorized licensed use limited to: Example."
            page.insert_text((20,288),footer, fontsize=7)
            _place_translations(page,[row(page,"body","Original paragraph here.",
                                          "\n".join(f"Row {i:02d}." for i in range(34)))])
            self.assertGreater(page.rect.height,300)
            footer_box, = page.search_for(footer)
            self.assertLess(page.rect.height-footer_box.y1,20)
            regions = [a.rect for a in page.annots() if a.info["content"]=="body"]
            self.assertEqual(len(regions),2)
            for i in range(34):
                text_box, = page.search_for(f"Row {i:02d}.")
                self.assertLess(text_box.y1,footer_box.y0)
                self.assertTrue(any(r.contains((text_box.tl+text_box.br)/2) for r in regions))

    def test_footer_strip_moves_in_display_direction_on_cropped_rotated_pages(self):
        for rotation in (0,90,180,270):
            with self.subTest(rotation=rotation), fitz.open() as doc:
                page = doc.new_page(width=340,height=300)
                page.set_cropbox(fitz.Rect(10,10,330,290))
                page.set_rotation(rotation)
                footer_top = page.rect.height-35
                box = fitz.Rect(30,footer_top+8,48,footer_top+22)
                native = box*page.derotation_matrix
                page.set_rotation(0)
                page.insert_link({"kind":fitz.LINK_URI,"from":native,"uri":"https://example.org/license"})
                page = doc.reload_page(page)
                page.draw_rect(native,color=(.2,.3,.4),fill=(.4,.2,.3))
                page.set_rotation(rotation)
                page = doc.reload_page(page)
                before = page.get_pixmap(clip=box).digest
                extend_page(page,40,footer_top)
                self.assertEqual(page.get_pixmap(clip=box+(0,40,0,40)).digest,before)
                self.assertNotEqual(page.get_pixmap(clip=box).digest,before)
                link, = doc.reload_page(page).get_links()
                self.assertEqual(link["from"],box+(0,40,0,40))
