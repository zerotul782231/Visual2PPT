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
        self.request = {"schema_version": 1, "presentation_preferences": {"change_scope": "within_slide"}, "sources": [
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

    def test_image_only_replica_can_build_and_archive_native_objects(self):
        request = {"schema_version": 1, "sources": [self.request["sources"][1]]}
        prepared = prepare_sources(self.root, request, self.root)
        self.assertEqual(prepared["status"], "ready")
        self.assertEqual(prepared["presentation_preferences"], {
            "priority": "fidelity_first", "change_scope": "replicate_only", "animation": "none", "keyframe_count": "auto",
        })
        source = prepared["sources"][0]
        draft = {"schema_version": 1, "title": "Image replica", "canvas": {"width": 1200, "height": 900},
                 "style": {"source_ids": ["reference"], "description": "Green visual reference."}, "slides": [
            {"id": "replica", "objects": [
                {"id": "reproduced-block", "type": "shape", "kind": "rect", "box": [70, 120, 340, 520],
                 "style": {"fill": "#008000"}},
                {"id": "source-visual", "type": "image", "box": [550, 120, 520, 390],
                 "path": source["artifacts"][0]["path"], "slot": {"kind": "source"}, "evidence": ["reference-image"]},
            ]},
        ]}
        draft_path = self.root / "replica-draft.json"
        write_json(draft_path, draft)
        built = build_deck(self.root, draft_path)
        self.assertEqual(built["presentation_preferences"], prepared["presentation_preferences"])
        self.assertEqual(built["operation"]["layout"]["max_repairs"], 0)
        folder = release(self.root, built["version"])
        snapshot = read_json(folder / "snapshot.json")
        self.assertEqual([obj["type"] for obj in snapshot["slides"][0]["objects"]], ["shape", "image"])
        self.assertIn("reference-image", read_json(folder / "design.json")["slides"][0]["notes"])
        archive = self.root / "replica-handoff.zip"
        make_handoff(self.root, folder, archive)
        self.assertEqual(verify_handoff(archive)["version"], built["version"])

    def test_staged_intake_applies_replica_defaults_when_reference_arrives(self):
        content = {"id": "unused-target", "role": "content", "kind": "text",
                   "file": True, "value": "missing-target.txt"}
        request = {"schema_version": 1, "sources": [content]}
        first = prepare_sources(self.root, request, self.root)
        self.assertEqual(first["missing_roles"], ["reference"])
        self.assertEqual(first["sources"], [])

        request["sources"].append(self.request["sources"][1])
        prepared = prepare_sources(self.root, request, self.root)
        self.assertEqual(prepared["status"], "ready")
        self.assertEqual(prepared["presentation_preferences"]["change_scope"], "replicate_only")
        self.assertEqual(list(prepared["source_versions"]), ["reference"])
        self.assertFalse((self.root / "sources" / "unused-target").exists())

    def test_written_style_retains_general_authoring(self):
        content = self.request["sources"][0]
        style = {"id": "reference", "role": "reference", "kind": "style", "value": "Native shapes on white"}
        prepared = prepare_sources(self.root, {"schema_version": 1, "sources": [content, style]}, self.root)
        self.assertEqual(prepared["status"], "ready")
        self.assertNotIn("presentation_preferences", prepared)
        self.assertEqual([item["role"] for item in prepared["sources"]], ["content", "reference"])


if __name__ == "__main__":
    unittest.main()
