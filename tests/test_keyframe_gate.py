from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.assets import asset_signature
from visual2ppt.cli import make_parser, run
from visual2ppt.io import file_hash, read_json, write_json
from visual2ppt.project import compile_draft
from visual2ppt.sources import ingest_source


class KeyframeGateTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.request = self.root / "request.json"
        self.manifest = self.root / "frames.json"
        write_json(self.manifest, {"schema_version": 1, "frame_ids": ["visual-frame001"]})
        self.previews = self.root / "wps"
        self.previews.mkdir()
        Image.new("RGB", (32, 18), "navy").save(self.previews / "Slide1.png")
        self.sample = self.make_pptx("Original editable sample")
        self.reference = {"id": "visual", "role": "reference", "kind": "video",
                          "value": "https://example.org/style.mp4", "timestamps": [1]}
        self.content = {"id": "content", "role": "content", "kind": "text", "value": "Facts for authoring"}
        self.preferences = {"priority": "balanced", "change_scope": "within_slide", "animation": "explanatory",
                            "keyframe_count": "auto"}
        ingestion = patch("visual2ppt.sources.ingest_source", side_effect=self.ingest)
        self.ingestion = ingestion.start()
        self.addCleanup(ingestion.stop)

    def ingest(self, source, root, *, refresh=False):
        if source["kind"] != "video":
            return ingest_source(source, root, refresh=refresh)
        frames, artifacts = [], []
        for index, timestamp in enumerate(source["timestamps"], 1):
            name = f"sources/visual/{timestamp}.png"
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (32, 18), (timestamp, 30, 10)).save(target)
            frames.append({"id": f"visual-frame{index:03}", "path": name, "timestamp_seconds": timestamp,
                           "requested_seconds": timestamp, "timestamp_kind": "pts"})
            artifacts.append({"path": name, "kind": "video_frame", "sha256": file_hash(target)})
        return {"id": "visual", "kind": "video", "role": "reference", "origin": {"kind": "url", "url": source["value"]},
                "status": "ready", "artifacts": artifacts, "evidence": [], "frames": frames}

    def command(self, *args):
        return run(make_parser().parse_args(["--project", str(self.root), *map(str, args)]))

    def prepare(self, *, content=True, **settings):
        sources = [self.reference, self.content] if content else [self.reference]
        write_json(self.request, {"schema_version": 1, "sources": sources, **settings})
        return self.command("prepare", self.request)

    def make_pptx(self, text, *, count=1, picture=None):
        path = self.root / f"{text}.pptx"
        pptx = Presentation()
        for _ in range(count):
            slide = pptx.slides.add_slide(pptx.slide_layouts[6])
            box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
            box.text = text
            if picture:
                shape = slide.shapes.add_picture(str(picture), Inches(5), Inches(1))
                shape.name = "asset-picture"
        pptx.save(path)
        return path

    def register(self, deck=None):
        return self.command("register-keyframe-sample", deck or self.sample, self.manifest,
                            "--preview-dir", self.previews)

    def approve(self, sample, sha256=None):
        return self.command("approve-keyframe-sample", sample["sample_id"], "--sha256", sha256 or sample["deck_sha256"])

    def start(self, sample):
        return self.command("start-keyframe-adaptation", sample["sample_id"])

    def test_requires_exact_approval_and_binds_ready_content_when_added(self):
        prepared = self.prepare(content=False, keyframe_gate=True, presentation_preferences=self.preferences)
        self.assertEqual(prepared["missing_roles"], ["content"])
        registered = self.register()
        self.assertEqual(registered["pages"][0]["requested_seconds"], 1)
        self.assertEqual(registered["deck_sha256"], file_hash(self.sample))
        self.assertEqual(registered["sample_id"], self.register()["sample_id"])
        with self.assertRaisesRegex(ValueError, "Approve the exact"):
            self.start(registered)
        with self.assertRaisesRegex(ValueError, "exact SHA-256"):
            self.approve(registered, "0" * 64)
        self.approve(registered)
        with self.assertRaisesRegex(ValueError, "Source or reference input"):
            self.start(registered)
        full = self.prepare()
        self.assertEqual(self.ingestion.call_count, 2)
        self.assertEqual(full["presentation_preferences"], self.preferences)
        start = self.start(registered)
        self.assertEqual(start["source_versions"], full["source_versions"])
        self.assertEqual(start["adaptation_id"], self.start(registered)["adaptation_id"])
        self.assertEqual(file_hash(self.root / start["sample_path"]), registered["deck_sha256"])
        self.assertEqual(read_json(self.root / start["receipt_path"])["presentation_preferences"], self.preferences)
        self.assertEqual(self.command("status")["presentation_preferences"], self.preferences)
        with self.assertRaisesRegex(ValueError, "start-keyframe-adaptation"):
            self.command("build", self.root / "draft.json")

    def test_fresh_replica_video_ignores_target_and_requires_approval(self):
        self.content.update(file=True, value="missing-target-content.txt")
        prepared = self.prepare(asset_policy={"allow_ai_images": True})
        self.assertEqual(prepared["status"], "ready")
        self.assertEqual(list(prepared["source_versions"]), ["visual"])
        self.assertEqual(self.ingestion.call_count, 1)
        self.assertTrue(prepared["keyframe_gate"])
        self.assertEqual(prepared["presentation_preferences"], {
            "priority": "fidelity_first", "change_scope": "replicate_only", "animation": "none", "keyframe_count": "auto",
        })
        sample = self.register()
        with self.assertRaisesRegex(ValueError, "Approve the exact"):
            self.start(sample)
        with self.assertRaisesRegex(ValueError, "disabled in replicate_only"):
            self.command("generate-assets", self.root / "draft.json")
        with self.assertRaisesRegex(ValueError, "requires keyframe_gate approval"):
            self.prepare(keyframe_gate=False)
        self.approve(sample)
        started = self.start(sample)
        self.assertEqual(started["status"], "ready_for_replication")
        self.assertEqual(started["source_versions"], prepared["source_versions"])
        self.assertFalse(started["asset_policy"]["allow_ai_images"])
        self.assertEqual(file_hash(self.root / started["sample_path"]), sample["deck_sha256"])

        updated = self.prepare(presentation_preferences={"keyframe_count": 4})
        self.assertEqual(updated["presentation_preferences"], {**prepared["presentation_preferences"], "keyframe_count": 4})
        self.assertEqual(updated["source_versions"], prepared["source_versions"])
        self.assertEqual(self.ingestion.call_count, 1)
        with self.assertRaisesRegex(ValueError, "preferences changed"):
            self.start(sample)

    def test_explicit_preserve_layout_retains_content_authoring(self):
        prepared = self.prepare(content=False, presentation_preferences={"change_scope": "preserve_layout"})
        self.assertEqual(prepared["missing_roles"], ["content"])
        self.assertEqual(prepared["presentation_preferences"], {
            "priority": "fidelity_first", "change_scope": "preserve_layout", "animation": "none", "keyframe_count": "auto",
        })
        sample = self.register()
        self.approve(sample)
        with self.assertRaisesRegex(ValueError, "Source or reference input"):
            self.start(sample)
        prepared = self.prepare()
        self.assertEqual(set(prepared["source_versions"]), {"visual", "content"})
        self.assertEqual(self.start(sample)["status"], "ready_for_adaptation")

    def test_unchanged_legacy_scope_and_preferences_keep_approval(self):
        checkpoint = self.root / "checkpoints" / "01-sources.json"
        legacy = self.prepare(presentation_preferences={"change_scope": "preserve_layout"})
        del legacy["presentation_preferences"]
        write_json(checkpoint, legacy)
        sample = self.register()
        self.approve(sample)
        directory = self.root / sample["path"]
        manifest_hash = file_hash(directory / "sample.json")
        approval_hash = file_hash(directory / "approval.json")
        prepared = self.prepare()
        self.assertEqual(prepared["presentation_preferences"], {"keyframe_count": "auto"})
        self.assertEqual(self.start(sample)["status"], "ready_for_adaptation")
        self.assertEqual(file_hash(directory / "sample.json"), manifest_hash)
        self.assertEqual(file_hash(directory / "approval.json"), approval_hash)

    def test_edited_return_has_its_own_approval_and_immutable_files(self):
        self.prepare(keyframe_gate=True)
        original = self.register()
        self.approve(original)
        returned = self.make_pptx("User-edited sample")
        edited = self.register(returned)
        self.assertNotEqual(original["sample_id"], edited["sample_id"])
        with self.assertRaisesRegex(ValueError, "Approve the exact"):
            self.start(edited)
        self.approve(edited)
        started = self.start(edited)
        self.assertEqual(file_hash(self.root / started["sample_path"]), file_hash(returned))
        registered_deck = self.root / started["sample_path"]
        registered_deck.write_bytes(self.sample.read_bytes())
        with self.assertRaisesRegex(ValueError, "PPTX changed"):
            self.start(edited)
        registered_deck.write_bytes(returned.read_bytes())
        (self.root / edited["path"] / "preview" / "slide-001.png").write_bytes(b"changed preview")
        with self.assertRaisesRegex(ValueError, "preview changed"):
            self.start(edited)

    def test_changes_to_reviewed_scope_or_reference_require_a_matching_approval(self):
        self.prepare(keyframe_gate=True, presentation_preferences=self.preferences)
        first = self.register()
        self.approve(first)
        self.prepare()
        self.assertEqual(self.ingestion.call_count, 2)
        self.start(first)
        self.prepare(presentation_preferences={**self.preferences, "change_scope": "restructure"})
        self.assertEqual(self.ingestion.call_count, 2)
        with self.assertRaisesRegex(ValueError, "preferences changed"):
            self.start(first)
        second = self.register()
        self.approve(second)
        self.reference["timestamps"] = [2]
        self.prepare()
        self.assertEqual(self.ingestion.call_count, 3)
        with self.assertRaisesRegex(ValueError, "Visual references or presentation preferences changed"):
            self.start(second)

    def test_validates_preferences_and_prepared_frame_ids(self):
        with self.assertRaisesRegex(ValueError, "presentation_preferences.priority"):
            self.prepare(keyframe_gate=True, presentation_preferences={"priority": "random"})
        self.prepare(keyframe_gate=True)
        write_json(self.manifest, {"schema_version": 1, "frame_ids": ["unknown"]})
        with self.assertRaisesRegex(ValueError, "unprepared video frame"):
            self.register()

    def test_validates_fixed_counts_and_policies_as_typed_fields(self):
        for count in (True, 2, 9, "5", 5.0):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "presentation_preferences.keyframe_count"):
                self.prepare(keyframe_gate=True, presentation_preferences={"keyframe_count": count})
        with self.assertRaisesRegex(ValueError, "asset_policy.allow_ai_images"):
            self.prepare(keyframe_gate=True, asset_policy={"allow_ai_images": 0})
        with self.assertRaisesRegex(ValueError, "asset_policy must contain only"):
            self.prepare(keyframe_gate=True, asset_policy={"allow_unknown": True})

    def test_fixed_sample_count_is_separate_from_candidate_extraction(self):
        self.reference["max_frames"] = 12
        prepared = self.prepare(keyframe_gate=True, presentation_preferences={"keyframe_count": 3})
        self.assertEqual(prepared["keyframe_candidates"], {"available": 1, "required": 3, "status": "insufficient"})
        self.assertEqual(self.ingestion.call_args_list[0].args[0]["max_frames"], 12)
        with self.assertRaisesRegex(ValueError, "only 1 are prepared"):
            self.register()
        self.reference["timestamps"] = [1, 2, 3]
        self.assertEqual(self.prepare()["keyframe_candidates"]["status"], "ready")
        with self.assertRaisesRegex(ValueError, "register exactly 3 sample slides"):
            self.register()
        fixed = self.make_pptx("Three editable pages", count=3)
        for index in (2, 3):
            Image.new("RGB", (32, 18), "navy").save(self.previews / f"Slide{index}.png")
        ids = ["visual-frame003", "visual-frame001", "visual-frame002"]
        write_json(self.manifest, {"schema_version": 1, "frame_ids": ids})
        registered = self.register(fixed)
        self.assertEqual([page["frame_id"] for page in registered["pages"]], ids)
        self.approve(registered)
        self.assertEqual(self.start(registered)["presentation_preferences"]["keyframe_count"], 3)
        self.prepare(presentation_preferences={"keyframe_count": "auto"})
        with self.assertRaisesRegex(ValueError, "preferences changed"):
            self.start(registered)

    def test_equivalent_defaults_keep_legacy_sample_identity_and_approval(self):
        self.prepare(keyframe_gate=True, presentation_preferences=self.preferences)
        checkpoint = self.root / "checkpoints" / "01-sources.json"
        old = read_json(checkpoint)
        del old["asset_policy"]
        del old["presentation_preferences"]["keyframe_count"]
        write_json(checkpoint, old)
        sample = self.register()
        self.assertNotIn("keyframe_count", sample["context"]["presentation_preferences"])
        self.assertNotIn("asset_policy", sample["context"])
        self.approve(sample)
        version = self.root / sample["path"]
        original = {name: file_hash(version / name) for name in ("sample.json", "sample.pptx", "approval.json")}
        defaults = {"allow_source_crops": True, "allow_web_images": False, "allow_ai_images": False}
        updated = self.prepare(presentation_preferences=self.preferences, asset_policy=defaults)
        self.assertEqual(updated["asset_policy"], defaults)
        registered_again = self.register()
        self.assertEqual(registered_again["sample_id"], sample["sample_id"])
        self.assertEqual(registered_again["status"], "approved")
        self.assertEqual(self.start(sample)["asset_policy"], defaults)
        self.assertEqual({name: file_hash(version / name) for name in original}, original)
        self.prepare(asset_policy={"allow_ai_images": True})
        with self.assertRaisesRegex(ValueError, "asset policy"):
            self.start(sample)

    def test_declared_desktop_pictures_are_bound_to_native_object_and_policy(self):
        self.prepare(keyframe_gate=True)
        image = self.previews / "Slide1.png"
        pictured = self.make_pptx("Source picture page", picture=image)
        row = {"slide_index": 1, "object_id": "asset-picture", "origin": "source_crop", "locator": "visual-frame001"}
        manifest = {"schema_version": 1, "frame_ids": ["visual-frame001"], "asset_origins": [row]}
        write_json(self.manifest, manifest)
        registered = self.register(pictured)
        self.assertEqual(registered["asset_origins"], [{**row, "image_sha256": file_hash(image)}])
        self.assertEqual(registered["undeclared_picture_count"], 0)
        for origin in ("web_image", "ai_image"):
            with self.subTest(origin=origin), self.assertRaisesRegex(ValueError, "disabled by asset_policy"):
                write_json(self.manifest, {**manifest, "asset_origins": [{**row, "origin": origin}]})
                self.register(pictured)
        write_json(self.manifest, {**manifest, "asset_origins": [{**row, "object_id": "missing"}]})
        with self.assertRaisesRegex(ValueError, "identify one embedded picture"):
            self.register(pictured)
        self.prepare(asset_policy={"allow_source_crops": False, "allow_web_images": True})
        write_json(self.manifest, manifest)
        with self.assertRaisesRegex(ValueError, "asset_policy.allow_source_crops"):
            self.register(pictured)
        write_json(self.manifest, {**manifest, "asset_origins": [{**row, "origin": "web_image",
                                                                  "locator": "https://example.org/source.png"}]})
        self.assertEqual(self.register(pictured)["asset_origins"][0]["origin"], "web_image")

    def test_ai_opt_out_blocks_generation_and_cached_illustrations(self):
        slot = {"kind": "illustration", "prompt": "A presentation illustration"}
        body = {"schema_version": 1, "style": {"source_ids": ["visual"], "description": "Example"}, "slides": [
            {"id": "slide", "objects": [{"id": "image", "type": "image", "box": [10, 10, 200, 100], "slot": slot}]},
        ]}
        draft = self.root / "draft.json"
        write_json(draft, body)
        cache = self.root / "assets" / "image" / asset_signature(slot)
        cache.mkdir(parents=True)
        image = cache / "illustration.png"
        Image.new("RGB", (32, 18), "navy").save(image)
        record = {"object_id": "image", "status": "generated", "path": image.relative_to(self.root).as_posix(),
                  "sha256": file_hash(image)}
        write_json(cache / "asset.json", record)
        with patch("visual2ppt.cli.generate_asset", return_value=record) as adapter:
            legacy = self.prepare(keyframe_gate=False, presentation_preferences={"change_scope": "preserve_layout"})
            self.assertEqual(compile_draft(self.root, body, legacy)[1][0]["status"], "generated")
            self.command("generate-assets", draft, "--dry-run")
            adapter.assert_called_once()
            modern = self.prepare(keyframe_gate=True)
            self.assertEqual(compile_draft(self.root, body, modern)[1][0]["status"], "missing")
            with self.assertRaisesRegex(ValueError, "asset_policy.allow_ai_images"):
                self.command("generate-assets", draft, "--dry-run")
            adapter.assert_called_once()
            self.prepare(keyframe_gate=False, asset_policy={"allow_ai_images": False})
            with self.assertRaisesRegex(ValueError, "asset_policy.allow_ai_images"):
                self.command("generate-assets", draft)
            adapter.assert_called_once()
            self.prepare(asset_policy={"allow_ai_images": True})
            self.command("generate-assets", draft)
            self.assertEqual(adapter.call_count, 2)


if __name__ == "__main__":
    unittest.main()
