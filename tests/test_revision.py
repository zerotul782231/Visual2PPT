from io import BytesIO
from importlib.util import find_spec
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.render import render_deck
from visual2ppt.equations import EquationError, find_stylesheet
from visual2ppt.revision import LABEL_TEXT, MISSING_LABEL_TEXT, NS, RevisionConflict, RevisionError, apply_revision, snapshot_deck


def edit(op, object_id=None, slide_id="opening", **fields):
    return {"op": op, "slide_id": slide_id, "object_id": object_id, **fields}


def objects(snapshot):
    return {
        obj["id"]: obj
        for slide in snapshot["slides"]
        for obj in slide["objects"]
    }


def make_long_roundtrip_fixture(root):
    """Produce original and deliberately edited 12-page packages for integration checks."""
    root.mkdir(parents=True, exist_ok=True)
    source = root / "long-baseline.pptx"
    returned = root / "long-human-returned.pptx"
    checkpoint = root / "long-baseline.json"
    if any(path.exists() for path in (source, returned, checkpoint)):
        raise FileExistsError("Generate long-deck fixtures in a fresh folder.")
    render_deck({"slides": [{"id": f"page-{n}", "objects": [{
        "id": f"title-{n}", "type": "text", "box": [100, 100, 800, 100], "text": f"Title {n}",
    }]} for n in range(1, 13)]}, root, source)
    baseline = snapshot_deck(source)
    presentation = Presentation(source)
    slides = presentation.slides._sldIdLst
    removed = slides[4]
    page = presentation.slides.add_slide(presentation.slide_layouts[0])
    title = page.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(0.5))
    title.name, title.text = "human-added-title", "Human wrote this on a new page"
    presentation.part.drop_rel(removed.get(f"{{{NS['r']}}}id"))
    slides.remove(removed)
    presentation.save(returned)
    checkpoint.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    return source, returned, baseline


class NativeRoundTripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.original = cls.root / "original.pptx"
        Image.new("RGB", (102, 102), "blue").save(cls.root / "generated.png")
        Image.new("RGB", (40, 120), "red").save(cls.root / "actual.png")
        project = {
            "slides": [
                {
                    "id": "opening",
                    "notes": "Initial source notes",
                    "objects": [
                        {"type": "text", "id": "title", "box": [35, 40, 1200, 80],
                         "text": "Initial title"},
                        {"type": "image", "id": "asset", "box": [50, 200, 400, 400],
                         "path": "generated.png", "fit": "cover", "alt": LABEL_TEXT},
                        {"type": "text", "id": "asset-ai-label", "box": [50, 620, 800, 55],
                         "text": LABEL_TEXT},
                        {"type": "text", "id": "manual-note", "box": [660, 240, 400, 80],
                         "text": "source note"},
                    ],
                },
                {
                    "id": "details",
                    "objects": [
                        {"type": "text", "id": "detail-title", "box": [45, 40, 1100, 80],
                         "text": "Another slide"},
                        {"type": "equation", "id": "detail-equation", "box": [100, 200, 550, 80],
                         "tex": r"r_i = \frac{d_i}{n}"},
                        {"type": "shape", "id": "missing-slot", "box": [760, 250, 400, 400],
                         "kind": "roundRect", "style": {"fill": "#e4e3df"}},
                        {"type": "text", "id": "missing-slot-ai-label", "box": [760, 660, 600, 55],
                         "text": MISSING_LABEL_TEXT},
                    ],
                },
            ]
        }
        try:
            find_stylesheet()
            cls.have_equations = find_spec("latex2mathml") is not None
        except EquationError:
            cls.have_equations = False
        if not cls.have_equations:
            project["slides"][1]["objects"][1] = {
                "type": "shape", "id": "detail-equation", "box": [100, 200, 550, 80], "kind": "rect",
            }
        render_deck(project, cls.root, cls.original)
        cls.baseline = snapshot_deck(cls.original)

    def test_real_image_revision_preserves_human_edit_layers_and_unrelated_parts(self):
        human = self.root / "human.pptx"
        apply_revision(self.original, human, [
            edit("set_text", "title", text="人的标题\n新的一行"),
            edit("set_style", "title", style={"bold": True, "font_size": 25, "color": "#264052"}),
            edit("set_geometry", "manual-note", box=[800, 260, 400, 80]),
        ], self.root)
        output = self.root / "replacement.pptx"
        returned = snapshot_deck(human)
        report = apply_revision(human, output, [
            edit("replace_image", "asset", path="actual.png", fit="contain", real=True),
        ], self.root, baseline=self.baseline)
        after = snapshot_deck(output)
        self.assertEqual(after["slides"], report["snapshot"]["slides"])
        self.assertEqual(report["untouched_objects_verified"], 6)
        previous, current = objects(returned), objects(after)
        self.assertNotIn("asset-ai-label", current)
        self.assertEqual(current["title"], previous["title"])
        self.assertEqual(current["title"]["text"], "人的标题\n新的一行")
        self.assertEqual(current["title"]["style"]["color"], "264052")
        self.assertEqual(current["manual-note"], previous["manual-note"])
        self.assertEqual(current["asset"]["box_emu"], previous["asset"]["box_emu"])
        self.assertNotEqual(current["asset"]["image_sha256"], previous["asset"]["image_sha256"])
        with ZipFile(human) as old, ZipFile(output) as new:
            for part in old.namelist():
                if part not in report["changed_parts"]:
                    self.assertEqual(old.read(part), new.read(part), part)
            package_media = next(name for name in report["changed_parts"] if name.startswith("ppt/media/"))
            with Image.open(BytesIO(new.read(package_media))) as picture:
                self.assertEqual(picture.size, (120, 120))
                self.assertEqual(picture.getpixel((0, 0))[3], 0)
                self.assertEqual(picture.getpixel((60, 60)), (255, 0, 0, 255))

    def test_explicit_reflow_reorders_and_updates_both_formula_representations(self):
        if not self.have_equations:
            self.skipTest("Optional formula tests require latex2mathml and the installed Office stylesheet")
        output = self.root / "reordered.pptx"
        report = apply_revision(self.original, output, [
            edit("set_geometry", "title", box=[45, 50, 1200, 80]),
            edit("set_geometry", "detail-equation", slide_id="details", box=[120, 230, 560, 95]),
            {"op": "reorder_slides", "slide_ids": ["details", "opening"]},
        ], self.root, baseline=self.baseline, reflow=True)
        self.assertEqual([s["id"] for s in report["snapshot"]["slides"]], ["details", "opening"])
        self.assertEqual(report["snapshot"], snapshot_deck(output))
        with ZipFile(output) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide2.xml"))
            coordinates = slide.xpath(
                "//mc:AlternateContent/*/p:sp/p:spPr/a:xfrm/a:off/@x", namespaces=NS
            )
            self.assertEqual(len(coordinates), 2)
            self.assertEqual(len(set(coordinates)), 1)

    def test_human_changes_locked_objects_and_missing_targets_stop_transaction(self):
        human = self.root / "modified.pptx"
        apply_revision(self.original, human, [
            edit("set_text", "title", text="Manual wording"),
            edit("replace_image", "asset", path="actual.png", fit="cover", real=True),
        ], self.root)
        attempted = self.root / "protected.pptx"
        with self.assertRaises(RevisionConflict) as conflict:
            apply_revision(human, attempted, [
                edit("set_text", "title", text="Agent wording"),
                edit("replace_image", "asset", path="generated.png"),
                edit("set_geometry", "manual-note", box=[680, 200, 400, 80]),
                edit("set_text", "asset-ai-label", text="do not resurrect"),
            ], self.root, baseline=self.baseline, reflow=True, locked_ids=["manual-note"])
        self.assertEqual(len(conflict.exception.targets), 4)
        self.assertFalse(attempted.exists())
        human_state = objects(snapshot_deck(human))
        self.assertNotIn("asset-ai-label", human_state)
        self.assertEqual(human_state["title"]["text"], "Manual wording")
        with ZipFile(human) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
            crop = slide.xpath("//p:pic[.//p:cNvPr/@name='asset']//a:srcRect", namespaces=NS)[0]
            self.assertEqual(dict(crop.attrib), {"t": "33333", "b": "33333"})

    def test_adopted_human_content_and_slot_replacement_remain_protected_across_releases(self):
        returned = self.root / "manual-ownership-input.pptx"
        apply_revision(self.original, returned, [
            edit("set_text", "title", text="Human wording retained across two releases"),
            edit("replace_image", "asset", path="actual.png"),
        ], self.root)

        # Only the original pre-edit export is the checkpoint. The next operation adopts the human input.
        adopted = self.root / "adopted-ownership.pptx"
        first = apply_revision(returned, adopted, [
            edit("replace_image", "missing-slot", slide_id="details", path="actual.png", real=True),
        ], self.root, baseline=self.baseline, locked_ids=["manual-note"])
        expected = {"title": ["text"], "asset": ["image"], "missing-slot": ["image"], "manual-note": ["lock"]}
        self.assertEqual({
            item["object_id"]: item["protects"] for item in first["snapshot"]["ownership"]["objects"]
        }, expected)

        second_path = self.root / "second-ownership-version.pptx"
        second = apply_revision(adopted, second_path, [
            edit("set_geometry", "detail-title", slide_id="details", box=[45, 45, 1100, 80]),
        ], self.root, baseline=first["snapshot"])
        self.assertEqual(first["snapshot"]["ownership"], second["snapshot"]["ownership"])

        denied = self.root / "denied-ownership-reflow.pptx"
        with self.assertRaises(RevisionConflict) as conflict:
            apply_revision(second_path, denied, [
                edit("set_text", "title", text="Agent rewrite"),
                edit("replace_image", "asset", path="generated.png"),
                edit("replace_image", "missing-slot", slide_id="details", path="generated.png"),
                edit("set_geometry", "manual-note", box=[750, 250, 400, 80]),
            ], self.root, baseline=second["snapshot"], reflow=True)
        self.assertEqual(len(conflict.exception.targets), 4)
        self.assertFalse(denied.exists())

        moved = apply_revision(second_path, self.root / "permitted-ownership-reflow.pptx", [
            edit("set_geometry", "title", box=[60, 55, 1200, 80]),
            edit("set_geometry", "asset", box=[70, 210, 400, 400]),
            {"op": "reorder_slides", "slide_ids": ["details", "opening"]},
        ], self.root, baseline=second["snapshot"], reflow=True)
        before, after = objects(second["snapshot"]), objects(moved["snapshot"])
        self.assertEqual(after["title"]["text"], before["title"]["text"])
        self.assertEqual(after["asset"]["image_sha256"], before["asset"]["image_sha256"])
        self.assertEqual(after["manual-note"], before["manual-note"])
        self.assertEqual([slide["id"] for slide in moved["snapshot"]["slides"]], ["details", "opening"])

    def test_existing_output_and_human_caption_cannot_be_overwritten(self):
        human = self.root / "own-caption.pptx"
        apply_revision(self.original, human, [
            edit("set_text", "asset-ai-label", text="A comment written by the user")
        ], self.root)
        output = self.root / "new-ppt.pptx"
        with self.assertRaisesRegex(RevisionConflict, "associated illustration label"):
            apply_revision(human, output, [
                edit("replace_image", "asset", path="actual.png", real=True)
            ], self.root)
        self.assertFalse(output.exists())
        output.write_bytes(b"previous version")
        with self.assertRaisesRegex(RevisionError, "must be a new file"):
            apply_revision(human, output, [
                edit("set_text", "title", text="new title")
            ], self.root)
        self.assertEqual(output.read_bytes(), b"previous version")

    def test_missing_image_shape_can_be_replaced_on_a_returned_deck(self):
        output = self.root / "filled-missing-slot.pptx"
        report = apply_revision(self.original, output, [
            edit("replace_image", "missing-slot", slide_id="details",
                 path="actual.png", fit="contain", real=True),
        ], self.root, baseline=self.baseline)
        baseline = objects(self.baseline)
        changed = objects(report["snapshot"])
        self.assertEqual(changed["missing-slot"]["shape_id"], baseline["missing-slot"]["shape_id"])
        self.assertEqual(changed["missing-slot"]["type"], "image")
        self.assertEqual(changed["missing-slot"]["box_emu"], baseline["missing-slot"]["box_emu"])
        self.assertNotIn("missing-slot-ai-label", changed)
        self.assertEqual(report["untouched_objects_verified"], 6)

    def test_stable_object_names_recover_a_slide_after_names_and_native_ids_change(self):
        renamed = self.root / "renumbered.pptx"
        with ZipFile(self.original) as original, ZipFile(renamed, "w") as target:
            for part in original.namelist():
                data = original.read(part)
                if part == "ppt/presentation.xml":
                    xml = etree.fromstring(data)
                    for index, slide_id in enumerate(xml.findall("p:sldIdLst/p:sldId", NS), 701):
                        slide_id.set("id", str(index))
                    data = etree.tostring(xml)
                elif part in {"ppt/slides/slide1.xml", "ppt/slides/slide2.xml"}:
                    xml = etree.fromstring(data)
                    xml.find("p:cSld", NS).attrib.pop("name")
                    data = etree.tostring(xml)
                target.writestr(part, data)
        recovered = self.root / "recovered.pptx"
        result = apply_revision(renamed, recovered, [
            edit("set_text", "detail-title", slide_id="details", text="Renum detail")
        ], self.root, baseline=self.baseline)
        self.assertEqual(result["changes"][0]["slide_id"], "702")
        self.assertEqual(objects(result["snapshot"])["detail-title"]["text"], "Renum detail")
        self.assertEqual([slide.get("stable_id") for slide in result["snapshot"]["slides"]], ["opening", "details"])
        next_revision = apply_revision(recovered, self.root / "recovered-again.pptx", [
            edit("set_text", "title", text="Second continuation")
        ], self.root, baseline=result["snapshot"])
        self.assertEqual(objects(next_revision["snapshot"])["title"]["text"], "Second continuation")


class RevisionQualityTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def build(self, slides):
        path = self.root / "source.pptx"
        render_deck({"slides": slides}, self.root, path)
        return path

    def rich_deck(self):
        return self.build([{"id": "opening", "objects": [{
            "id": "rich", "type": "text", "box": [100, 100, 1000, 120],
            "runs": [
                {"text": "📊 Revenue ", "bold": True, "font_size": 26},
                {"text": "12M", "italic": True, "font_size": 18},
                {"text": " as reported", "font_size": 12},
            ],
        }]}])

    def runs(self, deck):
        with ZipFile(deck) as archive:
            root = etree.fromstring(archive.read("ppt/slides/slide1.xml"))
        runs = root.findall(".//p:sp/p:txBody/a:p/a:r", NS)
        return [(run.findtext("a:t", namespaces=NS), dict(run.find("a:rPr", NS).attrib)) for run in runs]

    def fit_rectangles(self, deck):
        with ZipFile(deck) as archive:
            root = etree.fromstring(archive.read("ppt/slides/slide1.xml"))
        blip = root.find(".//p:pic/p:blipFill", NS)
        source, destination = blip.find("a:srcRect", NS), blip.find("a:stretch/a:fillRect", NS)
        return (
            dict(source.attrib) if source is not None else {},
            dict(destination.attrib) if destination is not None else {},
        )

    def test_explicit_unicode_range_keeps_surrounding_emphasis_and_run_sizes(self):
        source = self.rich_deck()
        prior_runs = self.runs(source)
        prefix = len("📊 Revenue ")
        output = self.root / "range.pptx"
        apply_revision(source, output, [
            edit("set_text", "rich", text="17M", range={"start": prefix, "end": prefix + 3, "expected": "12M"}),
        ], self.root)
        self.assertEqual(
            self.runs(output),
            [prior_runs[0], ("17M", prior_runs[1][1]), prior_runs[2]],
        )
        self.assertNotEqual(prior_runs[0][1]["sz"], prior_runs[1][1]["sz"])

        inferred = self.root / "inferred.pptx"
        apply_revision(output, inferred, [edit("set_text", "rich", text="📊 Revenue 19M as reported")], self.root)
        self.assertEqual(
            self.runs(inferred),
            [prior_runs[0], ("19M", prior_runs[1][1]), prior_runs[2]],
        )

    def test_cross_format_or_stale_range_needs_explicit_resolution(self):
        source = self.rich_deck()
        prior_runs = self.runs(source)
        output = self.root / "mixed.pptx"
        prefix = len("📊 Revenue ")
        too_wide = edit("set_text", "rich", text="FY24 total", range={"start": 0, "end": prefix + 3})
        with self.assertRaisesRegex(RevisionConflict, "different text run formats"):
            apply_revision(source, output, [too_wide], self.root)
        self.assertFalse(output.exists())
        with self.assertRaisesRegex(RevisionConflict, "selected text has changed"):
            apply_revision(source, output, [
                edit("set_text", "rich", text="18M", range={"start": prefix, "end": prefix + 3, "expected": "15M"}),
            ], self.root)
        self.assertFalse(output.exists())
        apply_revision(source, output, [too_wide | {"inherit_style": "end"}], self.root)
        nonempty = [(text, style) for text, style in self.runs(output) if text]
        self.assertEqual(nonempty, [("FY24 total", prior_runs[1][1]), prior_runs[2]])

    def test_whole_text_can_keep_native_soft_breaks(self):
        source = self.rich_deck()
        returned = self.root / "soft-break.pptx"
        presentation = Presentation(source)
        paragraph = presentation.slides[0].shapes[0].text_frame.paragraphs[0]
        paragraph.add_line_break()
        extra = paragraph.add_run()
        extra.text = "vs target"
        extra.font.bold = True
        presentation.save(returned)
        output = self.root / "new-soft-break.pptx"
        report = apply_revision(returned, output, [
            edit("set_text", "rich", text="📊 Revenue 19M as reported\nvs target"),
        ], self.root)
        self.assertEqual(objects(report["snapshot"])["rich"]["text"], "📊 Revenue 19M as reported\nvs target")
        with ZipFile(output) as archive:
            slide = etree.fromstring(archive.read("ppt/slides/slide1.xml"))
        self.assertEqual(len(slide.findall(".//p:sp/p:txBody/a:p", NS)), 1)
        self.assertEqual(len(slide.findall(".//p:sp/p:txBody/a:p/a:br", NS)), 1)

    def picture_deck(self):
        Image.new("RGB", (400, 100), "red").save(self.root / "wide.png")
        return self.build([{"id": "opening", "objects": [{
            "id": "picture", "type": "image", "box": [100, 100, 200, 200], "path": "wide.png", "fit": "cover",
        }]}])

    def test_picture_geometry_recomputes_native_cover_or_contain_without_changing_media(self):
        source = self.picture_deck()
        original_picture = objects(snapshot_deck(source))["picture"]
        self.assertEqual(self.fit_rectangles(source)[0], {"l": "37500", "r": "37500"})
        resized = self.root / "cover.pptx"
        result = apply_revision(source, resized, [edit("set_geometry", "picture", box=[100, 100, 300, 100])], self.root)
        self.assertEqual(result["changes"][0]["picture_fit"], "cover")
        self.assertEqual(self.fit_rectangles(resized), ({"l": "12500", "r": "12500"}, {}))
        self.assertEqual(objects(result["snapshot"])["picture"]["image_sha256"], original_picture["image_sha256"])

        contain = self.root / "contain.pptx"
        contained = apply_revision(resized, contain, [
            edit("set_geometry", "picture", box=[100, 100, 200, 100], fit="contain"),
        ], self.root)
        self.assertEqual(self.fit_rectangles(contain), ({}, {}))
        self.assertEqual(contained["changes"][0]["picture_geometry"], {
            "mode": "contain",
            "frame_emu": [762000, 762000, 1524000, 762000],
            "visible_box_emu": [762000, 952500, 1524000, 381000],
        })
        widened = self.root / "contain-resize.pptx"
        result = apply_revision(contain, widened, [
            edit("set_geometry", "picture", box=[100, 100, 300, 100]),
        ], self.root)
        self.assertEqual(result["changes"][0]["picture_fit"], "contain")
        self.assertEqual(self.fit_rectangles(widened), ({}, {}))
        self.assertEqual(objects(result["snapshot"])["picture"]["box_emu"], [762000, 857250, 2286000, 571500])
        self.assertEqual(objects(result["snapshot"])["picture"]["image_sha256"], original_picture["image_sha256"])
        self.assertEqual(result["changed_parts"], ["ppt/slides/slide1.xml"])

    def test_geometry_rejects_off_slide_and_rotated_overflow_atomically(self):
        source = self.picture_deck()
        baseline = snapshot_deck(source)
        output = self.root / "out.pptx"
        with self.assertRaisesRegex(RevisionError, "outside the slide"):
            apply_revision(source, output, [
                edit("set_geometry", "picture", box=[1400, 100, 300, 100]),
            ], self.root, baseline=baseline, reflow=True)
        self.assertFalse(output.exists())
        with self.assertRaisesRegex(RevisionError, "outside the slide"):
            apply_revision(source, output, [
                edit("set_geometry", "picture", box=[0, 0, 300, 100], rotation=45),
            ], self.root)
        self.assertFalse(output.exists())

    def test_group_geometry_and_child_changes_respect_indirect_locks(self):
        source = self.rich_deck()
        returned = self.root / "grouped.pptx"
        presentation = Presentation(source)
        group = presentation.slides[0].shapes.add_group_shape()
        group.name = "human-group"
        child = group.shapes.add_textbox(Inches(2), Inches(2), Inches(3), Inches(1))
        child.name = "group-child"
        child.text = "Human text inside a native group"
        presentation.save(returned)
        output = self.root / "blocked-group.pptx"
        baseline = snapshot_deck(returned)
        with self.assertRaises(RevisionConflict) as error:
            apply_revision(returned, output, [
                edit("set_geometry", "human-group", box=[120, 200, 700, 400]),
            ], self.root, baseline=baseline, locked_ids=["group-child"])
        self.assertIn("locked group", error.exception.targets[0]["reason"])
        self.assertFalse(output.exists())
        with self.assertRaises(RevisionConflict):
            apply_revision(returned, output, [edit("set_text", "group-child", text="Cannot edit through the lock")],
                           self.root, baseline=baseline, locked_ids=["human-group"])
        self.assertFalse(output.exists())

    def test_adopts_inserted_and_deleted_pages_across_three_long_deck_turns(self):
        _, returned, baseline = make_long_roundtrip_fixture(self.root)

        # The first action adopts current shape and page state from the edited package.
        with self.assertRaises(RevisionConflict):
            apply_revision(returned, self.root / "deleted.pptx", [
                edit("set_text", "title-5", slide_id="page-5", text="Must not resurrect"),
            ], self.root, baseline=baseline)
        first = self.root / "first.pptx"
        round1 = apply_revision(returned, first, [
            edit("set_text", "title-1", slide_id="page-1", text="First revision"),
        ], self.root, baseline=baseline)
        adoption = round1["snapshot"]["page_adoption"]
        self.assertEqual(adoption["deleted"], ["page-5"])
        self.assertEqual(adoption["unresolved"], [])
        self.assertEqual(len(adoption["added"]), 1)
        manual_page = adoption["added"][0]
        self.assertTrue(round1["snapshot"]["slides"][-1]["user_added"])
        self.assertEqual(len(round1["snapshot"]["slides"]), 12)
        self.assertNotIn("title-5", objects(round1["snapshot"]))

        # Round two resolves current stable IDs and moves both authored and human-created pages.
        second = self.root / "second.pptx"
        other_pages = [f"page-{n}" for n in range(1, 13) if n != 5]
        new_order = [other_pages[-1], manual_page, *other_pages[:-1]]
        round2 = apply_revision(first, second, [
            {"op": "reorder_slides", "slide_ids": new_order},
            edit("set_geometry", "title-10", slide_id="page-10", box=[100, 120, 800, 100]),
        ], self.root, baseline=round1["snapshot"], reflow=True)
        self.assertEqual(
            [slide.get("stable_id", slide["id"]) for slide in round2["snapshot"]["slides"]],
            new_order,
        )

        # Round three preserves human ownership after saving and reopening the adopted checkpoint.
        third = self.root / "third.pptx"
        with self.assertRaises(RevisionConflict):
            apply_revision(second, third, [
                edit("set_text", "human-added-title", slide_id=manual_page, text="Attempted rewrite"),
            ], self.root, baseline=round2["snapshot"], reflow=True)
        self.assertFalse(third.exists())
        round3 = apply_revision(second, third, [
            edit("set_style", "title-11", slide_id="page-11", style={"color": "#143746"}),
        ], self.root, baseline=round2["snapshot"], reflow=True)
        self.assertEqual(objects(round3["snapshot"])["human-added-title"]["text"], "Human wrote this on a new page")
        self.assertEqual(objects(round3["snapshot"])["title-1"]["text"], "First revision")
        self.assertEqual(round3["untouched_objects_verified"], 11)

    def test_identical_copied_pages_are_not_guessed_after_native_ids_change(self):
        source = self.rich_deck()
        baseline = snapshot_deck(source)
        returned = self.root / "copies.pptx"
        pres = Presentation(source)
        copy = pres.slides.add_slide(pres.slide_layouts[0])
        shape = copy.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(0.5))
        shape.name, shape.text = "rich", "📊 Revenue 12M as reported"
        for index, entry in enumerate(pres.slides._sldIdLst, 705):
            entry.set("id", str(index))
        for slide in pres.slides:
            slide.element.find("p:cSld", NS).attrib.pop("name", None)
        pres.save(returned)

        output = self.root / "only-confirmed-copy.pptx"
        with self.assertRaises(RevisionConflict):
            apply_revision(returned, output, [edit("set_geometry", "rich", box=[80, 120, 850, 120])],
                           self.root, baseline=baseline)
        self.assertFalse(output.exists())
        accepted = apply_revision(returned, output, [{
            "op": "set_geometry", "slide_index": 2, "object_id": "rich", "box": [80, 120, 850, 120],
        }], self.root, baseline=baseline)
        self.assertEqual(accepted["page_adoption"]["unresolved"], ["opening"])
        self.assertEqual(accepted["changes"][0]["slide_id"], "706")
        self.assertEqual(accepted["changed_parts"], ["ppt/slides/slide2.xml"])

    def test_reused_native_id_without_surviving_page_anchor_is_unresolved(self):
        source = self.rich_deck()
        baseline = snapshot_deck(source)
        returned = self.root / "reused-native-id.pptx"
        pres = Presentation(source)
        current = pres.slides[0]
        current.element.find("p:cSld", NS).attrib.pop("name", None)
        current.shapes[0].name = "replaced-page-title"
        current.shapes[0].text = "Different page content with the same native ID"
        pres.save(returned)
        output = self.root / "reused-id-result.pptx"
        with self.assertRaises(RevisionConflict):
            apply_revision(returned, output, [
                edit("set_text", "replaced-page-title", text="Legacy alias should not match"),
            ], self.root, baseline=baseline)
        self.assertFalse(output.exists())
        checked = apply_revision(returned, output, [{
            "op": "set_text", "slide_index": 1, "object_id": "replaced-page-title", "text": "Explicitly selected",
        }], self.root, baseline=baseline)
        self.assertEqual(checked["page_adoption"]["unresolved"], ["opening"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--make-long-fixture":
        source, returned, _ = make_long_roundtrip_fixture(Path(sys.argv[2]))
        print(source)
        print(returned)
    else:
        unittest.main()
