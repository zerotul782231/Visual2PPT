"""Compile a Visual2PPT project into independently editable PPTX objects."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from pathlib import Path
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import zipfile

from lxml import etree
from PIL import Image, ImageOps

from .equations import EquationError, render_equations
from .native_backend import VENDOR_WRITER, native_backend_path


NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "dc": "http://purl.org/dc/elements/1.1/",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
OBJECT_TYPES = {"text", "shape", "path", "image", "table", "equation", "chart"}
TEXT_STYLE = {
    "font", "font_size", "color", "bold", "italic", "align", "valign", "wrap",
    "fit_text", "min_font_size", "max_font_size", "text_fit_safety", "line_height",
    "autofit", "rotation",
}
SHAPE_STYLE = {"fill", "stroke", "stroke_width", "dash", "start_arrow", "end_arrow"}
DEFAULT_FONT = "Microsoft YaHei"
_SHAPE_ALIASES = {"rectangle": "rect", "roundedRect": "roundRect", "roundedRectangle": "roundRect",
                  "oval": "ellipse"}
_VALUE_AXIS_PROPERTIES = {"min": "minimum_scale", "max": "maximum_scale", "major_unit": "major_unit"}
_DATA_LABEL_POSITIONS = {
    "column": ("center", "inside_base", "inside_end", "outside_end"),
    "line": ("above", "below", "center", "left", "right"),
}


class RenderError(ValueError):
    """The project cannot be built as an editable deck."""


def q(name):
    prefix, local = name.split(":", 1)
    return f"{{{NS[prefix]}}}{local}"


def finite_number(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def checked_box(obj, width, height):
    box = obj.get("box")
    if not isinstance(box, (list, tuple)) or len(box) != 4 or not all(map(finite_number, box)):
        raise RenderError(f"{obj['id']}: box must contain four finite numbers [x, y, width, height].")
    x, y, w, h = box
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise RenderError(f"{obj['id']}: box {box} must fit inside the {width}×{height} canvas.")
    return list(box)


def project_id(item, kind):
    if not isinstance(item, dict):
        raise RenderError(f"{kind} must be an object.")
    identifier = item.get("id")
    if not isinstance(identifier, str) or not identifier.strip() or identifier != identifier.strip():
        raise RenderError(f"{kind} must have a non-empty id without surrounding space.")
    return identifier


def color_value(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"#?[0-9A-Fa-f]{6}", value):
        raise RenderError(f"{label}: expected a six-digit RGB color.")
    return value.lstrip("#").upper()


@lru_cache(maxsize=1)
def _shape_presets():
    from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE

    # Connectors and inverted lines are valid DrawingML presets but not
    # available in python-pptx's auto-shape enum.
    connectors = {f"{family}Connector{segments}" for family in ("bent", "curved") for segments in range(2, 6)}
    return {value.xml_value for value in MSO_AUTO_SHAPE_TYPE if value.xml_value} | connectors | {
        "line", "lineInv", "straightConnector1",
    }


def shape_preset(obj):
    requested = obj.get("preset", obj.get("kind", "rect"))
    preset = _SHAPE_ALIASES.get(requested, requested) if isinstance(requested, str) else None
    if preset is None or preset not in _shape_presets():
        raise RenderError(f"{obj['id']}: invalid DrawingML shape preset {requested!r}.")
    return preset


def project_asset(project_dir, value, identifier):
    if not isinstance(value, str) or not value.strip() or Path(value).is_absolute():
        raise RenderError(f"{identifier}: an image path inside the project is required.")
    path = (project_dir / value).resolve()
    if not path.is_relative_to(project_dir) or not path.is_file():
        raise RenderError(f"{identifier}: image file is missing or outside the project: {value}")
    return path


def read_image(path, normalized_path):
    with Image.open(path) as image:
        orientation = image.getexif().get(274, 1)
        known_suffix = {"PNG": {".png"}, "JPEG": {".jpg", ".jpeg"}}
        if orientation == 1 and path.suffix.lower() in known_suffix.get(image.format, ()):
            image.load()
            return path, image.size
        corrected = ImageOps.exif_transpose(image).convert("RGBA")
        corrected.save(normalized_path, format="PNG")
        return normalized_path, corrected.size


def fit_picture(box, image_size, fit):
    x, y, width, height = box
    image_width, image_height = image_size
    if fit == "contain":
        scale = min(width / image_width, height / image_height)
        scaled_width, scaled_height = image_width * scale, image_height * scale
        return [x + (width - scaled_width) / 2, y + (height - scaled_height) / 2,
                scaled_width, scaled_height], {}
    if fit == "cover":
        scale = max(width / image_width, height / image_height)
        left_right = round((1 - width / (scale * image_width)) * 50000)
        top_bottom = round((1 - height / (scale * image_height)) * 50000)
        crop = {}
        if left_right:
            crop.update(l=str(left_right), r=str(left_right))
        if top_bottom:
            crop.update(t=str(top_bottom), b=str(top_bottom))
        return box, crop
    raise RenderError("Image fit must be contain or cover.")


def chart_spec(obj):
    kind = obj.get("chart_type")
    if kind not in ("column", "line"):
        raise RenderError(f"{obj['id']}: native chart_type must be column or line.")
    data = obj.get("data", {})
    if not isinstance(data, dict):
        raise RenderError(f"{obj['id']}: chart data must be an object.")
    categories = data.get("categories")
    series = data.get("series")
    if not isinstance(categories, list) or not categories or not all(
        isinstance(item, str) and item.strip() or finite_number(item) for item in categories
    ):
        raise RenderError(f"{obj['id']}: chart needs complete category labels.")
    if not isinstance(series, list) or not series:
        raise RenderError(f"{obj['id']}: chart needs at least one complete series.")
    for row in series:
        name = row.get("name") if isinstance(row, dict) else None
        values = row.get("values") if name else None
        if not isinstance(name, str) or not name.strip() or not isinstance(values, list) or (
            len(values) != len(categories) or not all(map(finite_number, values))
        ):
            raise RenderError(f"{obj['id']}: each chart series needs a name and one finite value per category.")
        if row.get("color") is not None:
            color_value(row["color"], f"{obj['id']} series {name}")
    validate_chart_options(obj, categories, series)
    return [str(label) for label in categories], series


def validate_chart_font_size(size, label):
    if not finite_number(size) or not 1 <= size <= 4000:
        raise RenderError(f"{label} must be in 1..4000 points.")


def validate_chart_options(obj, categories, series):
    identifier = obj["id"]
    for field, font_field, other_fields in (
        ("category_axis", "tick_font_size", set()),
        ("value_axis", "tick_font_size", _VALUE_AXIS_PROPERTIES.keys()),
        ("data_labels", "font_size", {"position", "number_format"}),
    ):
        options = obj.get(field, {})
        if not isinstance(options, dict):
            raise RenderError(f"{identifier}: {field} must be an object.")
        unknown = options.keys() - other_fields - {font_field}
        if unknown:
            raise RenderError(f"{identifier}: unknown {field} option(s): {', '.join(sorted(unknown))}.")
        if font_field in options:
            validate_chart_font_size(options[font_field], f"{identifier}: {field}.{font_field}")
    if "legend_font_size" in obj:
        validate_chart_font_size(obj["legend_font_size"], f"{identifier}: legend_font_size")

    value_axis = obj.get("value_axis", {})
    for key in _VALUE_AXIS_PROPERTIES:
        if key in value_axis and not finite_number(value_axis[key]):
            raise RenderError(f"{identifier}: value_axis.{key} must be a finite number.")
    if "major_unit" in value_axis and value_axis["major_unit"] <= 0:
        raise RenderError(f"{identifier}: value_axis.major_unit must be greater than zero.")
    minimum, maximum = value_axis.get("min"), value_axis.get("max")
    if minimum is not None and maximum is not None and minimum >= maximum:
        raise RenderError(f"{identifier}: value_axis.min must be less than value_axis.max.")
    if minimum is not None or maximum is not None:
        for row in series:
            for category, value in zip(categories, row["values"]):
                if minimum is not None and value < minimum:
                    bound = "min"
                elif maximum is not None and value > maximum:
                    bound = "max"
                else:
                    continue
                raise RenderError(f"{identifier}: series {row['name']!r}, category {category!r} value {value} "
                                  f"falls outside value_axis.{bound}={value_axis[bound]}.")

    data_labels = obj.get("data_labels", {})
    positions = _DATA_LABEL_POSITIONS[obj["chart_type"]]
    if "position" in data_labels and data_labels["position"] not in positions:
        raise RenderError(f"{identifier}: data_labels.position for a {obj['chart_type']} chart must be one of "
                          f"{', '.join(positions)}.")
    if "number_format" in data_labels:
        number_format = data_labels["number_format"]
        if not isinstance(number_format, str) or not number_format.strip():
            raise RenderError(f"{identifier}: data_labels.number_format must be a nonempty string.")


def convert_objects(slide, canvas, slide_size, directory, scratch, slide_index, object_ids):
    width, height = canvas
    manifest = {
        "source": {"width_px": width, "height_px": height},
        "slide": {**slide_size, "background": slide.get("background", "#FFFFFF")},
        "text_boxes": [], "shapes": [], "images": [], "tables": [],
    }
    color_value(manifest["slide"]["background"], f"{slide['id']} background")
    chart_objects, equations, pictures = [], [], {}
    objects = slide.get("objects", [])
    if not isinstance(objects, list):
        raise RenderError(f"{slide['id']}: objects must be a list.")
    layers = []
    for index, obj in enumerate(objects):
        identifier = project_id(obj, "Slide object")
        z = obj.get("z", index)
        if not finite_number(z):
            raise RenderError(f"{identifier}: z must be a finite number.")
        layers.append((z, index))
    for layer, (_, index) in enumerate(sorted(layers)):
        obj = objects[index]
        identifier = obj["id"]
        if identifier in object_ids:
            raise RenderError(f"Duplicate object id: {identifier}")
        object_ids.add(identifier)
        kind = obj.get("type")
        if kind not in OBJECT_TYPES:
            raise RenderError(f"{identifier}: unknown object type {kind!r}.")
        box = checked_box(obj, width, height)
        style = obj.get("style", {})
        if not isinstance(style, dict):
            raise RenderError(f"{identifier}: style must be an object.")
        style = dict(style)
        if "font_pt" in style:
            style.setdefault("font_size", style["font_pt"])
        base = {"id": identifier, "box_px": box, "z_index": layer}

        if kind == "text":
            text_style = {key: value for key, value in style.items() if key in TEXT_STYLE}
            if "font_size" in text_style and (not finite_number(text_style["font_size"])
                                               or not 1 <= text_style["font_size"] <= 4000):
                raise RenderError(f"{identifier}: font_size must be in 1..4000 points.")
            content = {key: obj[key] for key in ("text", "paragraphs", "runs") if key in obj}
            if not content:
                raise RenderError(f"{identifier}: expected text, paragraphs, or runs.")
            manifest["text_boxes"].append({**base, "font": DEFAULT_FONT, "wrap": "square",
                                            **text_style, **content})
        elif kind in ("shape", "path"):
            shape = {**base, "fill": "none", "stroke": "none",
                     **{key: value for key, value in style.items() if key in SHAPE_STYLE}}
            shape["type"] = "path" if kind == "path" else shape_preset(obj)
            if kind == "path":
                shape["path_px"] = obj.get("commands", obj.get("path_px"))
            else:
                shape["preset"] = shape["type"]
                if shape["type"] == "line":
                    x, y, w, h = box
                    shape["points_px"] = obj.get("points_px", [x, y, x + w, y + h])
                if "radius_px" in style:
                    shape["source_corner_radius_px"] = style["radius_px"]
            if shape["type"] in ("line", "path") and "stroke" not in style:
                shape["stroke"] = "#263652"
            manifest["shapes"].append(shape)
        elif kind == "image":
            source = project_asset(directory, obj.get("path"), identifier)
            normalized = scratch / f"asset-{slide_index}-{index}.png"
            try:
                path, pixel_size = read_image(source, normalized)
            except (Image.DecompressionBombError, OSError, ValueError) as err:
                raise RenderError(f"{identifier}: cannot open image {obj.get('path')}: {err}") from err
            fit = obj.get("fit", "contain")
            fitted_box, crop = fit_picture(box, pixel_size, fit)
            manifest["images"].append({**base, "path": str(path), "box_px": fitted_box,
                                      "alt": obj.get("alt", "")})
            pictures[identifier] = {"fit": fit, "source_size": list(pixel_size),
                                    "rendered_box": fitted_box, "crop": crop}
        elif kind == "table":
            table_fields = {key: obj[key] for key in ("cells", "column_widths", "row_heights") if key in obj}
            manifest["tables"].append({**base, **table_fields,
                                       "style": {"font": DEFAULT_FONT, "wrap": "square", **style}})
        elif kind == "equation":
            tex = obj.get("tex")
            if not isinstance(tex, str) or not tex.strip():
                raise RenderError(f"{identifier}: native equation requires nonempty tex.")
            manifest["shapes"].append({**base, "type": "rect", "fill": "none", "stroke": "none"})
            equation = {"id": identifier, "slide_index": slide_index, "tex": tex,
                        "font_pt": style.get("font_size", 18), "color": style.get("color", "#000000")}
            if "math_script" in style:
                equation["math_script"] = style["math_script"]
            equations.append(equation)
        elif kind == "chart":
            categories, series = chart_spec(obj)
            chart_objects.append((slide_index, obj, categories, series))
            manifest["shapes"].append({**base, "type": "rect", "fill": "none", "stroke": "none"})

    return manifest, chart_objects, equations, pictures


def add_native_charts(base_path, output_path, chart_objects):
    try:
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.dml.color import RGBColor
        from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
        from pptx.util import Pt
    except ImportError as err:
        raise RenderError("Install the project python-pptx dependency to build native charts.") from err

    presentation = Presentation(str(base_path))
    for slide_index, obj, categories, series in chart_objects:
        slide = presentation.slides[slide_index - 1]
        placeholder, = [shape for shape in slide.shapes if shape.name == obj["id"]]
        chart_type = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE}[obj["chart_type"]]
        data = CategoryChartData()
        data.categories = categories
        for row in series:
            data.add_series(row["name"], row["values"])
        frame = slide.shapes.add_chart(chart_type, placeholder.left, placeholder.top,
                                       placeholder.width, placeholder.height, data)
        frame.name = obj["id"]
        chart = frame.chart
        chart.has_legend = len(series) > 1
        if obj.get("title"):
            chart_title = chart.chart_title.text_frame
            chart_title.text = obj["title"]
            chart_title.paragraphs[0].font.name = DEFAULT_FONT
        else:
            chart.has_title = False
        for axis, field in ((chart.category_axis, "category_axis"), (chart.value_axis, "value_axis")):
            axis.tick_labels.font.name = DEFAULT_FONT
            options = obj.get(field, {})
            if "tick_font_size" in options:
                axis.tick_labels.font.size = Pt(options["tick_font_size"])
            axis_title = obj.get(f"{field}_title")
            if axis_title:
                axis.axis_title.text_frame.text = axis_title
        value_axis_options = obj.get("value_axis", {})
        for field, attribute in _VALUE_AXIS_PROPERTIES.items():
            if field in value_axis_options:
                setattr(chart.value_axis, attribute, value_axis_options[field])
        if "data_labels" in obj:
            options = obj["data_labels"]
            plot = chart.plots[0]
            plot.has_data_labels = True
            labels = plot.data_labels
            labels.font.name = DEFAULT_FONT
            if "font_size" in options:
                labels.font.size = Pt(options["font_size"])
            if "position" in options:
                labels.position = XL_LABEL_POSITION[options["position"].upper()]
            if "number_format" in options:
                labels.number_format = options["number_format"]
        if chart.has_legend:
            chart.legend.font.name = DEFAULT_FONT
            if "legend_font_size" in obj:
                chart.legend.font.size = Pt(obj["legend_font_size"])
        for native_series, row in zip(chart.series, series):
            if not row.get("color"):
                continue
            color = RGBColor.from_string(color_value(row["color"], obj["id"]))
            if obj["chart_type"] == "line":
                native_series.format.line.color.rgb = color
            else:
                native_series.format.fill.solid()
                native_series.format.fill.fore_color.rgb = color
        # PowerPoint and WPS use child order for stacking. Replace the original
        # slot in place after python-pptx has created the chart relationship.
        tree = placeholder._element.getparent()
        tree.remove(frame._element)
        tree.replace(placeholder._element, frame._element)
    presentation.save(str(output_path))


def annotate_deck(source, output, project, manifests, pictures):
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as revised:
        slide_members = {f"ppt/slides/slide{index}.xml": (slide, manifest)
                         for index, (slide, manifest) in enumerate(zip(project["slides"], manifests), 1)}
        for member in original.infolist():
            data = original.read(member)
            if member.filename in slide_members:
                slide, manifest = slide_members[member.filename]
                xml = etree.fromstring(data)
                content = xml.find(q("p:cSld"))
                content.set("name", slide["id"])

                # The pinned writer emits each top-level object in increasing z_index.
                # Our manifest assigns distinct indices before splitting the object types.
                kinds = {"shapes": "p:sp", "text_boxes": "p:sp", "images": "p:pic", "tables": "p:graphicFrame"}
                ordered = sorted(((item, group) for group in kinds for item in manifest[group]),
                                 key=lambda value: value[0]["z_index"])
                tree = content.find(q("p:spTree"))
                nodes = [node for node in tree if node.tag not in (q("p:nvGrpSpPr"), q("p:grpSpPr"))]
                if len(nodes) != len(ordered):
                    raise RenderError(f"{slide['id']}: object count changed during the native build.")
                for node, (item, group) in zip(nodes, ordered):
                    identity = node.find("*/p:cNvPr", NS)
                    is_text = node.find("p:nvSpPr/p:cNvSpPr[@txBox='1']", NS) is not None
                    if (identity is None or node.tag != q(kinds[group])
                            or (group in ("shapes", "text_boxes") and is_text != (group == "text_boxes"))):
                        raise RenderError(f"{slide['id']}/{item['id']}: object order changed during the native build.")
                    identity.set("name", item["id"])
                    if group == "images" and item.get("alt"):
                        identity.set("descr", str(item["alt"]))
                    crop = pictures.get(item["id"], {}).get("crop")
                    if crop:
                        fill = node.find(q("p:blipFill"))
                        fill.insert(1, etree.Element(q("a:srcRect"), **crop))
                data = etree.tostring(xml, encoding="UTF-8", xml_declaration=True, standalone=True)
            elif member.filename == "docProps/core.xml":
                xml = etree.fromstring(data)
                xml.find(q("dc:title")).text = project.get("title") or "Visual2PPT"
                data = etree.tostring(xml, encoding="UTF-8", xml_declaration=True, standalone=True)
            revised.writestr(member, data)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def run_editppt(script, operation, args):
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(script), *map(str, args)],
        check=False, capture_output=True, encoding="utf-8",
    )
    if completed.returncode:
        raise RenderError(f"{operation} failed: {completed.stderr.strip() or completed.stdout.strip()}")


def build_native_deck(output_path, scratch, slide_size, manifests, notes):
    pages = []
    for index, manifest in enumerate(manifests, 1):
        page = scratch / f"slide{index}.json"
        write_json(page, manifest)
        pages.append({"manifest": page.name})
    notes_path = scratch / "notes.json"
    deck = scratch / "deck.json"
    write_json(notes_path, {"notes": notes})
    write_json(deck, {"slide": slide_size, "pages": pages, "notes_manifest": notes_path.name})
    writer = native_backend_path()
    if not writer.is_file():
        raise RenderError(f"Native build backend is missing: {writer}. Check the skill package or its override.")
    script = Path(__file__).with_name("native_backend.py") if writer == VENDOR_WRITER else writer
    run_editppt(script, "Native object build", ["--deck-manifest", deck, "--out", output_path])


def verify_native_deck(path, slides):
    counts = Counter()
    warnings = []
    with zipfile.ZipFile(path) as package:
        slide_list = etree.fromstring(package.read("ppt/presentation.xml"))
        if len(slide_list.findall("p:sldIdLst/p:sldId", NS)) != len(slides):
            raise RenderError("PPTX slide count differs from the project.")
        if package.testzip() is not None:
            raise RenderError("PPTX package integrity check failed.")
        for index, slide in enumerate(slides, 1):
            xml = etree.fromstring(package.read(f"ppt/slides/slide{index}.xml"))
            content = xml.find(q("p:cSld"))
            if content.get("name") != slide["id"]:
                raise RenderError(f"Slide {slide['id']} lost its stable ID during the build.")
            # AlternateContent stores both the editable math object and its
            # fallback. Compare the type carrying the actual editable payload.
            for obj in slide.get("objects", []):
                objects = content.xpath(".//p:cNvPr[@name=$name]/../..", namespaces=NS, name=obj["id"])
                matches = [node for node in objects if (
                    (obj["type"] == "text" and node.find("p:txBody/a:p/a:r/a:t", NS) is not None)
                    or (obj["type"] == "shape" and node.tag == q("p:sp"))
                    or (obj["type"] == "path" and node.find("p:spPr/a:custGeom", NS) is not None)
                    or (obj["type"] == "image" and node.tag == q("p:pic"))
                    or (obj["type"] == "table" and node.find(".//a:tbl", NS) is not None)
                    or (obj["type"] == "equation" and node.find(".//m:oMath", NS) is not None)
                    or (obj["type"] == "chart" and node.find(".//c:chart", NS) is not None)
                )]
                if len(matches) != 1:
                    raise RenderError(f"{obj['id']}: expected one native {obj['type']} object, found {len(matches)}.")
                counts[obj["type"]] += 1
                if obj["type"] == "shape":
                    geometry = matches[0].find("p:spPr/a:prstGeom", NS)
                    if geometry is None or geometry.get("prst") != shape_preset(obj):
                        raise RenderError(f"{slide['id']}/{obj['id']}: native shape preset was not retained.")
                if obj["type"] == "text" and not ({"runs", "paragraphs"} & obj.keys()):
                    style = obj.get("style", {})
                    requested = style.get("font_size", style.get("font_pt", 18))
                    sizes = matches[0].xpath("p:txBody/a:p[a:r/a:t]/a:endParaRPr/@sz", namespaces=NS)
                    rendered = min(map(int, sizes), default=requested * 100) / 100
                    if rendered < requested * 0.9:
                        warnings.append({"slide_id": slide["id"], "object_id": obj["id"], "code": "text-reduced",
                                         "requested_pt": requested, "rendered_pt": rendered})
    return dict(counts), warnings


def render_deck(project: dict, project_dir: Path, output: Path) -> dict:
    """Build to temporary files and publish only the verified complete deck."""
    directory = Path(project_dir).resolve()
    output = Path(output).resolve()
    if output.suffix.lower() != ".pptx":
        raise RenderError("The output file must have a .pptx extension.")
    canvas = project.get("canvas", {})
    width, height = canvas.get("width", 1600), canvas.get("height", 900)
    if not all(finite_number(dimension) and dimension > 0 for dimension in (width, height)):
        raise RenderError("Canvas width and height must be positive finite numbers.")
    largest = max(width, height)
    slide_size = {"width": width / largest * (40 / 3), "height": height / largest * (40 / 3)}
    if min(slide_size.values()) < 1:
        raise RenderError("Canvas ratio is too narrow for a PowerPoint slide.")
    slides = project.get("slides")
    if not isinstance(slides, list) or not slides:
        raise RenderError("The project needs at least one slide.")
    slide_ids = [project_id(slide, "Slide") for slide in slides]
    if len(slide_ids) != len(set(slide_ids)):
        raise RenderError("Slide IDs must be unique.")

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="visual2ppt-build-", dir=output.parent) as temporary:
        scratch = Path(temporary)
        manifests, charts, equations, notes = [], [], [], []
        pictures, object_ids = {}, set()
        for index, slide in enumerate(slides, 1):
            try:
                manifest, slide_charts, slide_equations, slide_pictures = convert_objects(
                    slide, (width, height), slide_size, directory, scratch, index, object_ids,
                )
            except (KeyError, TypeError, ValueError) as err:
                raise RenderError(f"Slide {slide['id']}: {err}") from err
            manifests.append(manifest)
            charts.extend(slide_charts)
            equations.extend(slide_equations)
            pictures.update(slide_pictures)
            if slide.get("notes"):
                if not isinstance(slide["notes"], str):
                    raise RenderError(f"{slide['id']}: notes must be a string.")
                notes.append({"page_index": index, "text": slide["notes"]})

        base = scratch / "native-objects.pptx"
        build_native_deck(base, scratch, slide_size, manifests, notes)
        annotated = scratch / "named-objects.pptx"
        annotate_deck(base, annotated, project, manifests, pictures)
        base = annotated
        if charts:
            with_charts = scratch / "native-charts.pptx"
            add_native_charts(base, with_charts, charts)
            base = with_charts
        final = base
        equation_report = []
        if equations:
            final = scratch / "native-math.pptx"
            try:
                equation_report = render_equations(base, final, equations)
            except EquationError as error:
                raise RenderError(str(error)) from error
        counts, warnings = verify_native_deck(final, slides)
        os.replace(final, output)
    return {"pptx": str(output), "slides": len(slides), "native_objects": counts,
            "pictures": pictures, "equations": equation_report, "layout_warnings": warnings}
