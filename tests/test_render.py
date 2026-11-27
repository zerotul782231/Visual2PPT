from io import BytesIO
from importlib.util import find_spec
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.render import NS, RenderError, render_deck
from visual2ppt.equations import EquationError, NS as EQUATION_NS, find_stylesheet


XLSX_NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def obj(obj_type, identifier, box, **options):
    return {"type": obj_type, "id": identifier, "box": box, **options}


def project(objects, **slide):
    return {"title": "机器人汇报", "slides": [{"id": "method", "objects": objects, **slide}]}


class NativeRenderTest(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "report.pptx"

    def test_cover_and_contain_stay_independent_and_keep_original_media(self):
        image = self.root / "asset.png"
        Image.new("RGB", (600, 200), "red").save(image)
        objects = [
            obj("text", "title", [50, 20, 900, 100], z=0.5, text="可编辑文字"),
            obj("shape", "frame", [20, 20, 1520, 820], z=0.4, kind="roundRect",
                style={"fill": "#E0EEFC", "radius_px": 12}),
            obj("image", "cover", [60, 200, 300, 300], fit="cover", path=image.name),
            obj("image", "contain", [500, 200, 300, 300], path=image.name),
            obj("text", "cover-ai-label", [60, 520, 500, 50], text="AI 生成示意图，待替换为真实内容图片"),
            obj("path", "diagram-arrow", [365, 300, 120, 40],
                commands=[{"op": "moveTo", "points": [[365, 300]]}, {"op": "lnTo", "points": [[480, 340]]}],
                style={"end_arrow": "triangle"}),
        ]
        outcome = render_deck(project(objects, notes="证据来源：https://example.test/paper"), self.root, self.output)
        self.assertEqual(outcome["pictures"]["contain"]["rendered_box"], [500, 300, 300, 100])
        self.assertEqual(outcome["native_objects"], {"text": 2, "shape": 1, "image": 2, "path": 1})
        with ZipFile(self.output) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
            self.assertEqual(slide.find("p:cSld", NS).get("name"), "method")
            names = slide.xpath("//p:spTree/*/*/p:cNvPr/@name", namespaces=NS)
            self.assertLess(names.index("frame"), names.index("title"))
            cover = slide.xpath("//p:pic[.//p:cNvPr/@name='cover']//a:srcRect", namespaces=NS)[0]
            self.assertEqual(dict(cover.attrib), {"l": "33333", "r": "33333"})
            self.assertEqual(package.read("ppt/media/image1.png"), image.read_bytes())
            self.assertIn("证据来源".encode(), package.read("ppt/notesSlides/notesSlide1.xml"))

    def test_bundled_writer_builds_offline_with_native_gradient_and_stable_ids(self):
        gradient = {"type": "linear-gradient", "angle": 35,
                    "stops": [[0.2, "#6C3FC5"], [0.8, "#206FFF"]]}
        objects = [obj("text", "title", [60, 20, 900, 80], text="Bundled writer", z=1),
                   obj("shape", "backdrop", [20, 20, 1520, 820], z=0, style={"fill": gradient}),
                   obj("table", "status", [60, 170, 500, 180], z=2,
                       cells=[[{"text": "A", "style": {"fill": gradient}}, "B"]])]
        with patch.dict(os.environ, {"CODEX_HOME": str(self.root / "empty-codex"),
                                    "VISUAL2PPT_EDITPPT_SKILL": "", "MML2OMML_XSL": "absent.xsl"}):
            result = render_deck(project(objects), self.root, self.output)
        self.assertEqual(result["native_objects"], {"text": 1, "shape": 1, "table": 1})
        with ZipFile(self.output) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
        self.assertEqual(slide.xpath("//p:spTree/*/*/p:cNvPr/@name", namespaces=NS),
                         ["backdrop", "title", "status"])
        for native in slide.xpath("//a:gradFill", namespaces=NS):
            self.assertEqual(native.xpath("a:gsLst/a:gs/@pos", namespaces=NS),
                             ["0", "20000", "80000", "100000"])
            self.assertEqual(native.find("a:lin", NS).get("ang"), "2100000")
        self.assertEqual(len(slide.xpath("//a:gradFill", namespaces=NS)), 2)

    def test_native_table_and_charts_coexist(self):
        values = {"categories": ["起始", "完成"], "series": [{"name": "成功数", "values": [4, 9]}]}
        objects = [
            obj("chart", "summary", [50, 100, 650, 300], chart_type="column", data=values,
                title="实验结果", value_axis_title="次数"),
            obj("chart", "trend", [760, 100, 650, 300], chart_type="line", data=values),
            obj("table", "results", [50, 450, 650, 200], cells=[["项目", "次数"], ["完成", "9"]]),
        ]
        outcome = render_deck(project(objects), self.root, self.output)
        self.assertEqual(outcome["native_objects"], {"chart": 2, "table": 1})
        with ZipFile(self.output) as package:
            self.assertTrue(any("/embeddings/" in name for name in package.namelist()))
            for index, kind in enumerate(["barChart", "lineChart"], 1):
                chart = etree.fromstring(package.read(f"ppt/charts/chart{index}.xml"))
                self.assertIsNotNone(chart.find(f".//c:{kind}", NS))
                self.assertEqual(chart.xpath("//c:numCache/c:pt/c:v/text()", namespaces=NS), ["4", "9"])
                self.assertIsNone(chart.find(".//c:valAx/c:scaling/c:min", NS))
                self.assertIsNone(chart.find(".//c:valAx/c:scaling/c:max", NS))
                self.assertIsNone(chart.find(".//c:valAx/c:majorUnit", NS))
                self.assertIsNone(chart.find(".//c:dLbls", NS))
                rels = etree.fromstring(package.read(f"ppt/charts/_rels/chart{index}.xml.rels"))
                embedded = rels[0].get("Target").replace("../", "ppt/")
                with ZipFile(BytesIO(package.read(embedded))) as workbook:
                    sheet = etree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                    self.assertEqual(sheet.xpath("//x:c[@r='B3']/x:v/text()", namespaces=XLSX_NS), ["9"])

    def test_native_equation_keeps_whole_object_and_fallback_without_media(self):
        if find_spec("latex2mathml") is None:
            self.skipTest("Optional latex2mathml is missing.")
        try:
            find_stylesheet()
        except EquationError as error:
            self.skipTest(str(error))
        tex = r"e_i = \frac{\sqrt{d_i}}{n}"
        equation = obj("equation", "error", [760, 470, 650, 100], tex=tex,
                       style={"font_size": 22, "color": "#263652"})
        result = render_deck(project([equation]), self.root, self.output)
        self.assertEqual(result["native_objects"], {"equation": 1})
        self.assertEqual(result["equations"][0]["math"]["fractions"], 1)
        self.assertEqual(result["equations"][0]["math"]["radicals"], 1)
        with ZipFile(self.output) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
            self.assertFalse(any(member.startswith("ppt/media/") for member in package.namelist()))
        alternatives = slide.find(".//mc:AlternateContent", EQUATION_NS)
        self.assertEqual(alternatives[0].get("Requires"), "a14")
        self.assertEqual(alternatives[0].nsmap["a14"], EQUATION_NS["a14"])
        self.assertEqual(alternatives.xpath(".//p:cNvPr/@name", namespaces=EQUATION_NS), ["error", "error"])
        self.assertEqual(alternatives.xpath("mc:Fallback//a:t/text()", namespaces=EQUATION_NS), [tex])
        self.assertEqual(len(alternatives.xpath("mc:Choice//m:oMath", namespaces=EQUATION_NS)), 1)
        transforms = alternatives.xpath(".//a:xfrm", namespaces=EQUATION_NS)
        self.assertEqual(etree.tostring(transforms[0]), etree.tostring(transforms[1]))

    def test_nary_operand_placeholder_keeps_authored_term_boundaries(self):
        if find_spec("latex2mathml") is None:
            self.skipTest("Optional latex2mathml is missing.")
        try:
            find_stylesheet()
        except EquationError as error:
            self.skipTest(str(error))
        ungrouped = r"\sum_{i=1}^{N}(x_i-\mu)^2+b"
        grouped = r"\sum_{i=1}^{N}{(x_i-\mu)^2}+b"
        objects = [obj("equation", "ungrouped", [50, 120, 1450, 160], tex=ungrouped),
                   obj("equation", "grouped", [50, 460, 1450, 160], tex=grouped)]
        result = render_deck(project(objects), self.root, self.output)
        self.assertEqual(result["native_objects"], {"equation": 2})
        self.assertTrue(all("\u200b" not in item["math"]["linear_text"] for item in result["equations"]))
        with ZipFile(self.output) as package:
            slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))

        for identifier, tex, expected_operand in (("ungrouped", ungrouped, "\u200b"),
                                                    ("grouped", grouped, "(xi−μ)2")):
            with self.subTest(identifier=identifier):
                math, = slide.xpath(".//mc:Choice/p:sp[p:nvSpPr/p:cNvPr/@name=$name]//m:oMath",
                                    namespaces=EQUATION_NS, name=identifier)
                operator = math.find("m:nary", EQUATION_NS)
                for part, expected in (("sub", "i=1"), ("sup", "N"), ("e", expected_operand)):
                    text = "".join(operator.xpath(f"m:{part}//m:t/text()", namespaces=EQUATION_NS))
                    self.assertEqual(text, expected)
                outside = "".join(operator.xpath("following-sibling::*//m:t/text()", namespaces=EQUATION_NS))
                self.assertEqual(outside, "(xi−μ)2+b" if identifier == "ungrouped" else "+b")
                fallback, = slide.xpath(".//mc:Fallback/p:sp[p:nvSpPr/p:cNvPr/@name=$name]//a:t/text()",
                                        namespaces=EQUATION_NS, name=identifier)
                self.assertEqual(fallback, tex)

    def test_native_chart_readability_options_keep_chart_data_editable_and_identical(self):
        data = {"categories": ["直接训练", "控制基线（逐步优化）", "分阶段训练", "完整方法"],
                "series": [{"name": "未见任务", "values": [0, 7.5, 63.4, 100]},
                           {"name": "已见任务", "values": [0, 28.8, 77.2, 100]}]}
        objects = [
            obj("chart", "baseline", [50, 100, 650, 300], chart_type="column", data=data,
                title="任务完成率"),
            obj("chart", "compact", [760, 100, 650, 300], chart_type="column", data=data,
                value_axis_title="任务完成率 (%)",
                category_axis={"tick_font_size": 9.5},
                value_axis={"min": 0, "max": 100, "major_unit": 25, "tick_font_size": 10},
                legend_font_size=11, data_labels={"font_size": 9, "number_format": '0.0"%"',
                                                 "position": "outside_end"}),
            obj("chart", "growth", [50, 450, 650, 300], chart_type="line", value_axis_title="增长率 (%)",
                data={"categories": ["开始", "结束"], "series": [{"name": "变化", "values": [-12.5, 125]}]},
                value_axis={"min": -20}, data_labels={"position": "above"}),
        ]
        result = render_deck(project(objects), self.root, self.output)
        self.assertEqual(result["native_objects"], {"chart": 3})
        sheets = []
        with ZipFile(self.output) as package:
            baseline, compact, growth = [etree.fromstring(package.read(f"ppt/charts/chart{index}.xml"))
                                         for index in (1, 2, 3)]
            for index, chart in enumerate((baseline, compact), 1):
                self.assertEqual(chart.xpath("//c:ser/c:tx//c:pt/c:v/text()", namespaces=NS),
                                 [series["name"] for series in data["series"]])
                self.assertEqual(chart.xpath("//c:ser/c:cat//c:pt/c:v/text()", namespaces=NS),
                                 data["categories"] * 2)
                self.assertEqual(chart.xpath("//c:ser/c:val//c:pt/c:v/text()", namespaces=NS),
                                 [str(value) for series in data["series"] for value in series["values"]])
                rels = etree.fromstring(package.read(f"ppt/charts/_rels/chart{index}.xml.rels"))
                embedded = rels[0].get("Target").replace("../", "ppt/")
                with ZipFile(BytesIO(package.read(embedded))) as workbook:
                    sheets.append([workbook.read(f"xl/{file}") for file in
                                   ("worksheets/sheet1.xml", "sharedStrings.xml")])
            self.assertEqual(sheets[0], sheets[1])
            sheet = etree.fromstring(sheets[1][0])
            self.assertEqual(sheet.xpath("//x:c[@r='B3' or @r='C3']/x:v/text()", namespaces=XLSX_NS),
                             ["7.5", "28.8"])

            self.assertEqual(baseline.xpath("//c:chart/c:title//a:t/text()", namespaces=NS), ["任务完成率"])
            self.assertIsNone(compact.find("c:chart/c:title", NS))
            self.assertEqual(compact.find("c:chart/c:autoTitleDeleted", NS).get("val"), "1")
            self.assertEqual(compact.xpath("//c:valAx/c:title//a:t/text()", namespaces=NS), ["任务完成率 (%)"])
            self.assertEqual(compact.find(".//c:valAx/c:scaling/c:min", NS).get("val"), "0.0")
            self.assertEqual(compact.find(".//c:valAx/c:scaling/c:max", NS).get("val"), "100.0")
            self.assertEqual(compact.find(".//c:valAx/c:majorUnit", NS).get("val"), "25.0")
            for tag, size in (("catAx", "950"), ("valAx", "1000"), ("legend", "1100"), ("dLbls", "900")):
                self.assertEqual(compact.xpath(f"//c:{tag}/c:txPr//a:defRPr/@sz", namespaces=NS), [size])
            labels = compact.find(".//c:dLbls", NS)
            self.assertEqual(labels.find("c:showVal", NS).get("val"), "1")
            self.assertEqual(labels.find("c:dLblPos", NS).get("val"), "outEnd")
            self.assertEqual(dict(labels.find("c:numFmt", NS).attrib),
                             {"formatCode": '0.0"%"', "sourceLinked": "0"})

            self.assertEqual(growth.find(".//c:valAx/c:scaling/c:min", NS).get("val"), "-20.0")
            self.assertIsNone(growth.find(".//c:valAx/c:scaling/c:max", NS))
            self.assertEqual(growth.find(".//c:dLblPos", NS).get("val"), "t")
            self.assertEqual(growth.xpath("//c:numCache/c:pt/c:v/text()", namespaces=NS), ["-12.5", "125"])

    def test_invalid_chart_options_cannot_clip_values_or_replace_previous_deck(self):
        data = {"categories": ["A", "B"], "series": [{"name": "start", "values": [-2, 90]},
                                                     {"name": "later", "values": [20, 125]}]}
        cases = [
            ({"value_axis": {"min": 0}}, r"chart: series 'start', category 'A' value -2 falls outside value_axis.min"),
            ({"value_axis": {"max": 100}}, r"chart: series 'later', category 'B' value 125 falls outside value_axis.max"),
            ({"value_axis": {"min": 100, "max": 100}}, r"chart: value_axis.min must be less than value_axis.max"),
            ({"value_axis": {"max": 10 ** 400}}, r"chart: value_axis.max must be a finite number"),
            ({"value_axis": {"min": False}}, r"chart: value_axis.min must be a finite number"),
            ({"value_axis": {"major_unit": 0}}, r"chart: value_axis.major_unit must be greater than zero"),
            ({"value_axis": {"major_unit": float("inf")}}, r"chart: value_axis.major_unit must be a finite number"),
            ({"category_axis": {"tick_font_size": 0}}, r"chart: category_axis.tick_font_size must be in 1..4000 points"),
            ({"legend_font_size": "10"}, r"chart: legend_font_size must be in 1..4000 points"),
            ({"category_axis": []}, r"chart: category_axis must be an object"),
            ({"data_labels": {"position": "outside_end"}}, r"chart: data_labels.position for a line chart"),
            ({"data_labels": {"number_format": 0}}, r"chart: data_labels.number_format must be a nonempty string"),
            ({"value_axis": {"maximum": 100}}, r"chart: unknown value_axis option\(s\): maximum"),
        ]
        self.output.write_bytes(b"previous-artifact")
        for options, error in cases:
            with self.subTest(options=options):
                chart = obj("chart", "chart", [10, 10, 300, 300], chart_type="line", data=data, **options)
                with self.assertRaisesRegex(RenderError, error):
                    render_deck(project([chart]), self.root, self.output)
                self.assertEqual(self.output.read_bytes(), b"previous-artifact")

    def test_invalid_chart_data_or_geometry_cannot_publish(self):
        bad_source = obj("chart", "invalid", [10, 10, 300, 300], chart_type="line",
                         data={"categories": ["A", "B"], "series": [{"name": "count", "values": [1]}]})
        with self.assertRaisesRegex(RenderError, "one finite value per category"):
            render_deck(project([bad_source]), self.root, self.output)
        self.assertFalse(self.output.exists())
        self.output.write_bytes(b"previous-artifact")
        beyond_canvas = obj("text", "stray", [1550, 0, 100, 100], text="off slide")
        with self.assertRaisesRegex(RenderError, "must fit inside"):
            render_deck(project([beyond_canvas]), self.root, self.output)
        self.assertEqual(self.output.read_bytes(), b"previous-artifact")


if __name__ == "__main__":
    unittest.main()
