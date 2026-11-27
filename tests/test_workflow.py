import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.cli import build_deck, release, update_authored_layout
from visual2ppt.handoff import make_handoff, verify_handoff
from visual2ppt.io import read_json, write_json
from visual2ppt.project import compile_draft, prepare_sources


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        Image.new("RGB", (48, 36), "green").save(self.root / "参考.png")
        self.request = {"schema_version": 1, "sources": [
            {"id": "content", "role": "content", "kind": "text", "value": "Verifiable test facts"},
            {"id": "reference", "role": "reference", "kind": "image", "value": "参考.png"},
        ]}
        self.draft = {"schema_version": 1, "title": "Test", "style": {
            "source_ids": ["reference"], "description": "Green with open whitespace.",
        }, "slides": [{"id": "slide-a", "objects": [
            {"id": "heading", "type": "text", "box": [60, 80, 600, 120],
             "text": "Verifiable test facts", "evidence": ["content-text"]},
            {"id": "picture-slot", "type": "image", "box": [820, 120, 440, 470],
             "slot": {"kind": "illustration", "prompt": "An isolated green circle."}},
        ]}]}

    def test_required_role_precedes_source_io_and_image_can_fill_both(self):
        self.request["sources"] = [
            {"id": "facts", "role": "content", "kind": "image", "value": "参考.png"},
        ]
        waiting = prepare_sources(self.root, self.request, self.root)
        self.assertEqual(waiting["missing_roles"], ["reference"])
        self.assertFalse((self.root / "sources").exists())
        self.request["sources"].append({"id": "style", "role": "reference", "kind": "image", "value": "参考.png"})
        prepared = prepare_sources(self.root, self.request, self.root)
        self.assertEqual(prepared["status"], "ready")
        self.assertEqual(prepared["sources"][0]["artifacts"][0]["sha256"],
                         prepared["sources"][1]["artifacts"][0]["sha256"])

    def test_frame_provenance_and_missing_picture_remain_explicit(self):
        prepared = prepare_sources(self.root, self.request, self.root)
        design, assets = compile_draft(self.root, self.draft, prepared)
        self.assertEqual(assets[0]["status"], "missing")
        self.assertEqual(design["slides"][0]["objects"][-1]["text"], "缺图，待补真实素材")
        self.draft["style"]["reference_frames"] = [{"id": "not-prepared", "timestamp_seconds": 12.0}]
        with self.assertRaisesRegex(ValueError, "Style frame does not match"):
            compile_draft(self.root, self.draft, prepared)

    def test_pinned_handoff_uses_its_sources_and_documents_revision(self):
        prepare_sources(self.root, self.request, self.root)
        draft_path = self.root / "draft.json"
        write_json(draft_path, self.draft)
        build_deck(self.root, draft_path)
        first = release(self.root, "v001")
        write_json(self.root / "checkpoints" / "01-sources.json", {"status": "different-request"})
        archive = self.root / "handoff.zip"
        make_handoff(self.root, first, archive)
        self.assertEqual(verify_handoff(archive)["version"], "v001")
        with ZipFile(archive) as zipped:
            self.assertEqual(json.loads(zipped.read("checkpoints/01-sources.json"))["status"], "ready")
            guide = zipped.read("README.md").decode()
            self.assertIn('"op":"replace_image"', guide)
            self.assertIn("revise $visualReturned $visualChanges --from-version v001", guide)
            self.assertIn("版本", guide)
        self.assertEqual(read_json(first / "release.json")["status"], "needs_wps")

    def test_replacement_updates_authored_checkpoint(self):
        prepared = prepare_sources(self.root, self.request, self.root)
        design, _ = compile_draft(self.root, self.draft, prepared)
        update_authored_layout(design, [{"op": "replace_image", "object_id": "picture-slot",
                                         "path": "assets/real.png", "real": True}])
        objects = {obj["id"]: obj for obj in design["slides"][0]["objects"]}
        self.assertNotIn("picture-slot-ai-label", objects)
        self.assertEqual(objects["picture-slot"]["path"], "assets/real.png")
        self.assertEqual(objects["picture-slot"]["type"], "image")
        self.assertEqual(objects["picture-slot"]["slot"]["kind"], "user")


if __name__ == "__main__":
    unittest.main()
