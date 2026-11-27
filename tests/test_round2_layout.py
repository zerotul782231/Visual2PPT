from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from lxml import etree
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.layout import diagnose_layout, issue_signature, repair_layout
from visual2ppt.render import NS, RenderError, render_deck


def item(obj_type, id_, box, **fields):
    return {"id": id_, "type": obj_type, "box": box, **fields}


def text(id_, box, **fields):
    return item("text", id_, box, text="Label", **fields)


def draft(*objects, **slide):
    return {"slides": [{"id": "content", "objects": list(objects), **slide}]}


class LayoutTest(unittest.TestCase):
    def test_frontmost_solid_background_hides_text_and_local_z_repair_resolves_it(self):
        source = draft(text("body", [100, 100, 200, 60], z=0),
                       item("shape", "page", [0, 0, 1600, 900], role="background",
                            style={"fill": "#FFFFFF"}, z=1))
        fixed, report = repair_layout(source)
        self.assertEqual(report["before"]["hard_count"], 1)
        problem, = report["before"]["issues"]
        self.assertEqual((problem["code"], problem["slide_id"], problem["object_ids"]),
                         ("hidden-text", "content", ["body", "page"]))
        self.assertEqual(report["after"]["issues"], [])
        self.assertEqual(report["accepted"][0]["object_id"], "page")
        self.assertLess(fixed["slides"][0]["objects"][1]["z"], 0)
        self.assertEqual(source["slides"][0]["objects"][1]["z"], 1)

    def test_explicit_overlap_and_parentage_are_valid_but_opaque_front_still_hides(self):
        joined = draft(text("label", [100, 150, 200, 60], allow_overlap_with=["note"]),
                       text("note", [150, 160, 200, 60]))
        self.assertEqual(diagnose_layout(joined)["issues"], [])
        layers = draft(text("label", [100, 150, 200, 60], parent_id="card", allow_overlap_with=["card"]),
                       item("shape", "card", [80, 140, 260, 80], role="container", locked=True,
                            style={"fill": "#FFFFFF"}))
        fixed, report = repair_layout(layers)
        self.assertEqual(fixed, layers)
        self.assertEqual(report["after"]["issues"][0]["code"], "hidden-text")

    def test_local_contrast_has_own_background_evidence_and_opt_in_only(self):
        local = draft(item("shape", "card", [100, 100, 350, 130], style={"fill": "#333333"}),
                      text("caption", [130, 140, 200, 50], style={"color": "#393939", "font_size": 12}))
        problem, = diagnose_layout(local)["issues"]
        self.assertEqual(problem["code"], "low-text-contrast")
        self.assertEqual(problem["evidence"]["background_object"], "card")
        self.assertLess(problem["evidence"]["contrast_ratio"], 1.2)
        self.assertEqual(repair_layout(local)[0], local)
        local["slides"][0]["objects"][1]["allow_recolor"] = True
        fixed, report = repair_layout(local)
        self.assertEqual(report["after"]["issues"], [])
        self.assertEqual(fixed["slides"][0]["objects"][1]["style"]["color"], "#FFFFFF")

    def test_off_canvas_and_estimated_text_fit_have_bounded_repairs(self):
        source = draft(text("bleed", [-7, 40, 220, 75]),
                       item("text", "tight", [40, 220, 270, 30], text="One\nTwo",
                            style={"font_size": 18}))
        fixed, report = repair_layout(source)
        self.assertEqual({issue["code"] for issue in report["before"]["issues"]},
                         {"off-canvas", "text-fit-risk"})
        self.assertEqual(report["after"]["issues"], [])
        self.assertEqual(fixed["slides"][0]["objects"][0]["box"], [0, 40, 220, 75])
        grown = fixed["slides"][0]["objects"][1]
        self.assertGreater(grown["box"][3], 30)
        self.assertEqual(grown["style"]["font_size"], 18)
        self.assertEqual(grown["text"], "One\nTwo")
        too_far = draft(text("bleed", [-400, 40, 220, 75]))
        self.assertEqual(repair_layout(too_far)[0], too_far)

    def test_ranked_separation_never_relocates_overlap_to_another_object(self):
        anchor = text("anchor", [400, 400, 200, 100], role="title")
        body = text("body", [500, 470, 200, 100])
        source = draft(anchor, body)
        first, _ = repair_layout(source, strategy="first")
        ranked, report = repair_layout(source)
        self.assertEqual(first["slides"][0]["objects"][1]["box"][:2], [601, 470])
        self.assertEqual(ranked["slides"][0]["objects"][1]["box"][:2], [500, 501])
        self.assertEqual(report["after"]["issues"], [])
        obstructed = draft(anchor, body, text("locked-neighbor", [500, 575, 200, 100], locked=True))
        old = {issue_signature(issue) for issue in diagnose_layout(obstructed)["issues"]}
        checked, report = repair_layout(obstructed)
        self.assertEqual(checked["slides"][0]["objects"][1]["box"][:2], [601, 470])
        self.assertGreater(report["regressions_rejected"], 0)
        self.assertTrue({issue_signature(issue) for issue in report["after"]["issues"]} <= old)

    def test_picture_info_and_declared_reading_order(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            Image.new("RGB", (600, 100), "white").save(root / "wide.png")
            source = draft(
                item("image", "figure", [100, 200, 250, 200], fit="cover", path="wide.png"),
                text("body", [650, 250, 600, 60], role="body"),
                text("heading", [650, 130, 600, 80], role="title"),
                reading_order=["body", "heading", "figure"],
            )
            issues = {issue["code"]: issue for issue in diagnose_layout(source, root)["issues"]}
            self.assertGreater(issues["picture-severe-crop"]["evidence"]["crop_fraction"], 0.7)
            self.assertEqual(issues["reading-order-role"]["object_ids"], ["body", "heading"])
            source["slides"][0]["reading_order"] = ["heading", "missing"]
            self.assertEqual(diagnose_layout(source, root)["hard_count"], 1)

    def test_caption_relation_does_not_require_inside_figure_and_respects_order(self):
        source = draft(item("image", "figure", [200, 120, 400, 210]),
                       text("caption", [210, 340, 350, 50], role="caption", caption_for="figure"),
                       reading_order=["figure", "caption"])
        self.assertEqual(diagnose_layout(source)["issues"], [])
        source["slides"][0]["reading_order"].reverse()
        self.assertEqual(diagnose_layout(source)["issues"][0]["code"], "reading-order-role")
        source["slides"][0]["objects"][1]["caption_for"] = "next-page-image"
        self.assertEqual(diagnose_layout(source)["issues"][0]["code"], "caption-target-invalid")

    def test_shape_alias_and_invalid_preset_in_actual_drawingml(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "out.pptx"
            source = draft(item("shape", "card", [80, 80, 230, 100], kind="roundedRect"))
            render_deck(source, root, output)
            with ZipFile(output) as package:
                slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
                self.assertEqual(slide.xpath(".//a:prstGeom/@prst", namespaces=NS), ["roundRect"])
            bad = deepcopy(source)
            bad["slides"][0]["objects"][0]["kind"] = "inventedCard"
            previous = output.read_bytes()
            self.assertEqual(diagnose_layout(bad)["issues"][0]["code"], "shape-preset-invalid")
            with self.assertRaisesRegex(RenderError, "card.*inventedCard"):
                render_deck(bad, root, output)
            self.assertEqual(output.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
