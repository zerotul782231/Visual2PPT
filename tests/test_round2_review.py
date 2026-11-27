import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.cli import record_wps
from visual2ppt.io import file_hash, read_json, write_json
from visual2ppt.review import SCORE_DIMENSIONS, record_review, validate_chart_sources


class WPSAndScienceChecks(unittest.TestCase):
    def test_unpadded_twelve_page_exports_are_bound_in_numeric_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "versions/v001"
            folder.mkdir(parents=True)
            deck = folder / "deck.pptx"
            deck.write_bytes(b"fixture for sequencing and exact hash checks")
            deck_hash = file_hash(deck)
            write_json(folder / "release.json", {"deck": "deck.pptx", "deck_sha256": deck_hash, "slide_count": 12})
            original = root / "exported"
            original.mkdir()
            for index in range(1, 13):
                Image.new("RGB", (36, 24), (index, 0, 0)).save(original / f"Slide{index}.png")
            report = root / "wps.json"
            write_json(report, {"application": "WPS", "input_deck_sha256": deck_hash, "rendered_slides": 12})
            record_wps(root, "v001", original, report)
            pages = read_json(folder / "wps.json")["pages"]
            self.assertEqual([entry["source_file"] for entry in pages],
                             [f"Slide{index}.png" for index in range(1, 13)])
            hashes = [entry["sha256"] for entry in pages]
            review = {"schema_version": 1, "reviewer": "review fixture", "input_deck_sha256": deck_hash,
                      "preview_sha256": hashes, "scores": {
                          name: {"score": 0, "observations": [{"slide_index": 12, "detail": "Example only"}]}
                          for name in SCORE_DIMENSIONS}, "issues": []}
            self.assertEqual(record_review(folder, review)["status"], "requires_changes")
            review["preview_sha256"] = list(reversed(hashes))
            with self.assertRaisesRegex(ValueError, "slide order"):
                record_review(folder, review)
            changed_preview = folder / "preview/slide-012.png"
            Image.new("RGB", (36, 24), (30, 0, 0)).save(changed_preview)
            review["preview_sha256"] = [*hashes[:-1], file_hash(changed_preview)]
            with self.assertRaisesRegex(ValueError, "WPS preview no longer matches"):
                record_review(folder, review)

    def test_source_id_without_matching_native_series_value_is_insufficient(self):
        sources = {"sources": [{"role": "content", "evidence": [
            {"id": "source-table", "text": "Latency (ms) \n Alpha 4.0 \n Beta 40."}
        ]}]}
        chart = {"id": "runtime", "type": "chart", "evidence": ["source-table"],
                 "data": {"categories": ["Alpha", "Beta"], "series": [{"name": "Latency", "values": [4, 40]}]},
                 "data_evidence": {"unit": "ms", "series": [{"name": "Latency", "points": [
                     {"category": "Alpha", "evidence_id": "source-table", "quote": "Alpha 4.0", "value_token": "4.0"},
                     {"category": "Beta", "evidence_id": "source-table", "quote": "Beta 40", "value_token": "40"},
                 ]}]}}
        design = {"quality_profile": "research", "slides": [{"objects": [chart]}]}
        validate_chart_sources(design, sources)
        chart["data"]["series"][0]["values"][0] = 400
        with self.assertRaisesRegex(ValueError, "plotted value differs"):
            validate_chart_sources(design, sources)
        chart.pop("data_evidence")
        with self.assertRaisesRegex(ValueError, "data_evidence"):
            validate_chart_sources(design, sources)
