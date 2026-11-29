from __future__ import annotations

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from reportlab.pdfgen.canvas import Canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from test_sources import create_style_video
from visual2ppt import sources
from visual2ppt.io import file_hash, fingerprint, read_json, write_json
from visual2ppt.project import bind_draft_sources, compile_draft, load_ready_sources, prepare_sources


class SourceIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "project"
        Image.new("RGB", (32, 18), (255, 0, 0)).save(self.base / "cover.png")
        self.content = {"id": "source", "role": "content", "kind": "text", "value": "original"}
        self.reference = {"id": "cover", "role": "reference", "kind": "image", "value": "cover.png"}
        self.draft = {
            "schema_version": 1, "style": {"description": "test reference", "source_ids": ["cover"]},
            "slides": [{"id": "first", "objects": [
                {"id": "caption", "type": "text", "text": "text", "box": [15, 20, 200, 45]},
            ]}],
        }

    def prepare(self, *, refresh: bool = False) -> dict:
        request = {"schema_version": 1, "keyframe_gate": False,
                   "presentation_preferences": {"change_scope": "within_slide"},
                   "sources": [self.content, self.reference]}
        return prepare_sources(self.root, request, self.base, refresh=refresh)

    def write_paper(self, name: str, value: str) -> Path:
        path = self.base / name
        document = Canvas(str(path), pagesize=(595, 842), invariant=True)
        document.drawString(40, 842 - 90, f"Table 1: measured data {value}")
        document.setFillColorRGB(0, 0.4, 0.7)
        document.rect(35, 842 - 270, 205, 160, fill=1, stroke=0)
        document.save()
        return path

    def test_damaged_derived_artifact_is_rejected_then_repaired(self) -> None:
        prepared = self.prepare()
        source = prepared["sources"][1]
        saved = self.root / source["artifacts"][0]["path"]
        before = file_hash(saved)
        Image.new("RGB", (32, 18), (0, 0, 255)).save(saved)
        self.assertNotEqual(file_hash(saved), before)
        with self.assertRaisesRegex(ValueError, "Source artifacts changed.*cover"):
            load_ready_sources(self.root)
        repaired = self.prepare()
        self.assertEqual(repaired["status"], "ready")
        self.assertEqual(repaired["source_versions"], prepared["source_versions"])
        self.assertEqual(repaired["sources"][1]["artifacts"][0]["sha256"], before)
        self.assertEqual(file_hash(saved), before)

    def test_mutable_source_requires_review_or_previous_pinned_release(self) -> None:
        paper_a = self.write_paper("study-a.pdf", "15 percent")
        paper_b = self.write_paper("study-b.pdf", "25 percent")
        active = paper_a
        self.content.update(kind="paper", value="https://example.org/study.pdf")

        def download(url, output, **_):
            shutil.copyfile(active, output)
            return url, "application/pdf"

        with patch.object(sources, "_download", download):
            first = self.prepare()
            evidence_id = next(item["id"] for item in first["sources"][0]["evidence"] if item["kind"] == "table")
            self.draft["slides"][0]["objects"][0]["evidence"] = [evidence_id]
            pinned = bind_draft_sources(self.draft, first)
            write_json(self.root / "versions" / "v001" / "sources.json", first)
            active = paper_b
            updated = self.prepare(refresh=True)
        self.assertNotEqual(first["source_versions"]["source"], updated["source_versions"]["source"])
        self.assertTrue(any(evidence["id"] == evidence_id for evidence in updated["sources"][0]["evidence"]))
        with self.assertRaisesRegex(ValueError, "Draft source versions changed.*source"):
            compile_draft(self.root, pinned, updated)
        with self.assertRaisesRegex(ValueError, "Unbound draft has changed sources"):
            compile_draft(self.root, self.draft, updated)
        old = load_ready_sources(self.root, version="v001")
        restored, _ = compile_draft(self.root, pinned, old)
        self.assertEqual(restored["source_versions"], first["source_versions"])
        reviewed = bind_draft_sources(pinned, updated, reviewed=True)
        self.assertEqual(reviewed["source_versions"], updated["source_versions"])

    def test_history_survives_missing_roles(self) -> None:
        initial = self.prepare()
        self.content["value"] = "changed"
        updated = self.prepare()
        prepare_sources(self.root, {"schema_version": 1, "sources": [self.reference]}, self.base)
        recovered = self.prepare()
        self.assertEqual(recovered["source_history"]["source"],
                         [initial["source_versions"]["source"], updated["source_versions"]["source"]])
        with self.assertRaisesRegex(ValueError, "Unbound draft"):
            compile_draft(self.root, self.draft, recovered)

    def test_source_images_match_integrity_checked_evidence(self) -> None:
        self.content.update(kind="image", value="cover.png")
        prepared = self.prepare()
        evidence = prepared["sources"][0]["evidence"][0]
        obj = {"id": "figure", "type": "image", "slot": {"kind": "source"}, "box": [20, 20, 100, 100],
               "path": evidence["path"], "evidence": [evidence["id"]]}
        self.draft["slides"][0]["objects"].append(obj)
        _, assets = compile_draft(self.root, self.draft, prepared)
        self.assertEqual(assets[0]["sha256"], prepared["sources"][0]["artifacts"][0]["sha256"])
        Image.new("RGB", (32, 18), (0, 255, 0)).save(self.root / "unrelated.png")
        obj["path"] = "unrelated.png"
        with self.assertRaisesRegex(ValueError, "does not match its evidence"):
            compile_draft(self.root, self.draft, prepared)

    def test_paper_crop_has_a_portable_receipt(self) -> None:
        paper = self.write_paper("main.pdf", "15 percent")
        self.content.update(kind="paper", value=str(paper))
        prepared = self.prepare()
        paper_record = prepared["sources"][0]
        self.assertFalse(any(item["kind"] == "paper_page_preview" for item in paper_record["artifacts"]))
        locator = next(item["id"] for item in paper_record["evidence"] if item["kind"] == "table")
        receipt = sources.materialize_paper_region(self.root, paper_record, locator, [30, 105, 245, 275])
        self.draft["slides"][0]["objects"].append(
            {"id": "figure", "type": "image", "slot": {"kind": "source"}, "box": [20, 20, 100, 100],
             "path": receipt["path"], "evidence": [locator], "source_region": receipt}
        )
        pinned = bind_draft_sources(self.draft, prepared)
        compile_draft(self.root, pinned, prepared)
        portable = copy.deepcopy(prepared)
        raw_pdf, *retained = portable["sources"][0]["artifacts"]
        portable["sources"][0].update(artifacts=retained, deferred_artifacts=[raw_pdf])
        (self.root / raw_pdf["path"]).unlink()
        write_json(self.root / "versions" / "v001" / "sources.json", portable)
        loaded = load_ready_sources(self.root, version="v001")
        compile_draft(self.root, pinned, loaded)
        Image.new("RGB", (32, 18), (0, 255, 0)).save(self.root / receipt["path"])
        with self.assertRaisesRegex(ValueError, "does not match its evidence"):
            compile_draft(self.root, pinned, loaded)

    def test_historical_paper_crop_keeps_pinned_path_and_bytes(self) -> None:
        paper = self.write_paper("historical.pdf", "15 percent")
        self.content.update(kind="paper", value=str(paper))
        record = self.prepare()["sources"][0]
        record["origin"].pop("pdf_pipeline")
        caption = next(item for item in record["evidence"] if item["kind"] == "table")
        box = [30.0, 105.0, 245.0, 275.0]
        locator = {"evidence_id": caption["id"], "paper_sha256": record["origin"]["sha256"],
                   "page": caption["locator"]["page"], "bbox_pt": box}
        path = f".source-cache/clips/{locator['paper_sha256']}/{fingerprint(locator)}.png"
        previous = self.root / path
        previous.parent.mkdir(parents=True)
        Image.new("RGB", (430, 340), (0, 80, 180)).save(previous)
        receipt = {**locator, "path": path, "sha256": file_hash(previous)}
        obj = {"id": "figure", "path": path, "source_region": receipt, "evidence": [caption["id"]]}
        evidence = {caption["id"]: (record, caption)}
        sources.verify_source_image(self.root, obj, evidence)
        rebuilt = sources.materialize_paper_region(self.root, record, caption["id"], box)
        self.assertNotEqual(rebuilt["path"], path)
        self.assertNotEqual(rebuilt["sha256"], receipt["sha256"])
        self.assertEqual(file_hash(previous), receipt["sha256"])
        previous.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "does not match its evidence"):
            sources.verify_source_image(self.root, obj, evidence)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required for source identity")
    def test_changed_video_selection_reuses_original_and_repairs_bad_blob(self) -> None:
        media = self.base / "input.mp4"
        create_style_video(media)
        downloads = []
        self.reference.update(kind="video", value="https://example.org/movie.mp4", timestamps=[2])

        def download(url, output, **_):
            downloads.append(url)
            shutil.copyfile(media, output)
            return url, "video/mp4"

        with patch.object(sources, "_download", download):
            cold = self.prepare()
            self.reference["timestamps"] = [4.5]
            selected = self.prepare()
            self.assertEqual(len(downloads), 1)
            self.assertNotEqual(cold["source_versions"]["cover"], selected["source_versions"]["cover"])
            frame = selected["sources"][1]["frames"][0]
            self.assertEqual(frame["timestamp_kind"], "frame_pts")
            self.assertAlmostEqual(frame["timestamp_seconds"], 4.5, delta=0.06)
            raw = next((self.root / ".source-cache" / "blobs").glob("*/video.media"))
            raw.write_bytes(b"corrupt original")
            self.reference["timestamps"] = [2.25, 8.5]
            repaired = self.prepare()
            self.assertEqual(len(downloads), 2)
            self.assertEqual(file_hash(raw), file_hash(media))
        self.draft["style"]["frame_ids"] = [repaired["sources"][1]["frames"][0]["id"]]
        with self.assertRaisesRegex(ValueError, "Unbound draft"):
            compile_draft(self.root, self.draft, repaired)
        pinned = bind_draft_sources(self.draft, repaired, reviewed=True)
        normalized, _ = compile_draft(self.root, pinned, repaired)
        self.assertNotIn("frame_ids", normalized["style"])
        expected = repaired["sources"][1]["frames"][0]
        self.assertEqual(normalized["style"]["reference_frames"], [
            {"id": expected["id"], "timestamp_seconds": expected["timestamp_seconds"]},
        ])
        pinned["style"]["frame_ids"] = ["bad"]
        with self.assertRaisesRegex(ValueError, "Style frame does not match"):
            compile_draft(self.root, pinned, repaired)
        checkpoint = self.root / "checkpoints" / "01-sources.json"
        rewritten = read_json(checkpoint)
        first, second = rewritten["sources"][1]["frames"]
        self.assertNotEqual(file_hash(self.root / first["path"]), file_hash(self.root / second["path"]))
        first["path"], second["path"] = second["path"], first["path"]
        write_json(checkpoint, rewritten)
        with self.assertRaisesRegex(ValueError, "Source checkpoint version hash changed"):
            load_ready_sources(self.root)

    def test_source_version_metadata_rejects_manual_changes(self) -> None:
        prepared = self.prepare()
        checkpoint = self.root / "checkpoints" / "01-sources.json"
        mutated = read_json(checkpoint)
        mutated["sources"][0]["evidence"][0]["text"] = "new unreviewed claim"
        write_json(checkpoint, mutated)
        with self.assertRaisesRegex(ValueError, "Source checkpoint version hash changed"):
            load_ready_sources(self.root)
        self.assertEqual(prepared["sources"][0]["evidence"][0]["text"], "original")


if __name__ == "__main__":
    unittest.main()
