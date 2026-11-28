from __future__ import annotations

import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))

from dfs_demo_slides import backtrack, implementation, opener, presentation, rules, verification
from make_video_demo import append_slides, slide_rels_path


class VideoDemoTests(unittest.TestCase):
    def test_full_deck_reuses_edited_slide_parts_and_animation(self):
        with tempfile.TemporaryDirectory() as folder:
            approved = Path(folder) / "returned.pptx"
            final = Path(folder) / "full.pptx"
            returned = presentation([opener(), backtrack(), rules()])
            animated = next(shape for shape in returned.slides[1].shapes if shape.name == "next-visit")
            animated.text = "Visit next: E"
            returned.save(approved)
            additions = BytesIO()
            presentation([implementation(), verification()]).save(additions)

            lineage = append_slides(approved, additions, final)

            self.assertEqual([1, 2, 3], [entry["final_slide"] for entry in lineage])
            result = Presentation(final)
            self.assertEqual(5, len(result.slides))
            reused = next(shape for shape in result.slides[1].shapes if shape.name == "next-visit")
            self.assertEqual("Visit next: E", reused.text)
            timeline = result.slides[1]._element
            self.assertEqual([str(reused.shape_id)], timeline.xpath(".//p:spTgt/@spid"))
            with ZipFile(approved) as before, ZipFile(final) as after:
                for entry in lineage:
                    name = entry["part"]
                    self.assertEqual(before.read(name), after.read(name))
                    self.assertEqual(before.read(slide_rels_path(name)), after.read(slide_rels_path(name)))
