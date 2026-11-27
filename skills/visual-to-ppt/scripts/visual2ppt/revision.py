"""Apply targeted edits to a returned PPTX while preserving unrelated objects."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from math import cos, isfinite, radians, sin
import os
from pathlib import Path
import posixpath
import re
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from lxml import etree
from PIL import Image, ImageOps

from .assets import AI_LABEL as LABEL_TEXT, MISSING_LABEL as MISSING_LABEL_TEXT


NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
OBJECT_NAMES = {"sp", "pic", "graphicFrame", "cxnSp", "grpSp", "contentPart"}
FILL_NAMES = {"noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill"}
IMAGE_REL = NS["r"] + "/image"
CONTENT_TYPES = "[Content_Types].xml"
MARKER_PUNCTUATION = re.compile(r"[\s，,。·、：:]")


class RevisionError(ValueError):
    """The requested change could not be applied safely."""


class RevisionConflict(RevisionError):
    """An edit needs the user's decision before it can be applied."""

    def __init__(self, message: str, targets: list[dict] | None = None):
        super().__init__(message)
        self.targets = targets or []


def _tag(name: str) -> str:
    prefix, local = name.split(":", 1)
    return f"{{{NS[prefix]}}}{local}"


def _local(node: etree._Element) -> str:
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _find(node: etree._Element, path: str) -> etree._Element | None:
    return node.find(path, NS)


def _parse(data: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return etree.fromstring(data, parser=parser)


def _xml(node: etree._Element) -> bytes:
    return etree.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _canonical(node: etree._Element) -> bytes:
    return etree.tostring(node, method="c14n", exclusive=True, with_comments=False)


def _relationship_part(part: str) -> str:
    parent, name = posixpath.split(part)
    return posixpath.join(parent, "_rels", name + ".rels")


def _read_parts(path: Path) -> dict[str, bytes]:
    try:
        with ZipFile(path, "r") as package:
            names = package.namelist()
            if len(names) != len(set(names)):
                raise RevisionError("PPTX contains duplicate package part names.")
            return {name: package.read(name) for name in names}
    except (OSError, BadZipFile) as error:
        raise RevisionError(f"Cannot read PPTX {path}: {error}") from error


def _rels(parts: dict[str, bytes], part: str) -> etree._Element:
    data = parts.get(_relationship_part(part))
    return _parse(data) if data is not None else etree.Element(
        _tag("rel:Relationships"), nsmap={None: NS["rel"]}
    )


def _target(part: str, relationship: etree._Element) -> str | None:
    if relationship.get("TargetMode", "").casefold() == "external":
        return None
    url = urlsplit(relationship.get("Target", ""))
    if url.scheme or url.netloc or not url.path:
        return None
    target = unquote(url.path)
    if target.startswith("/"):
        target = posixpath.normpath(target.lstrip("/"))
    else:
        target = posixpath.normpath(posixpath.join(posixpath.dirname(part), target))
    if target.startswith("../") or target == "..":
        return None
    return target


def _properties(node: etree._Element) -> etree._Element | None:
    for child in node:
        if _local(child).startswith("nv"):
            props = _find(child, "p:cNvPr")
            if props is not None:
                return props
    return None


@dataclass
class _Object:
    node: etree._Element
    wrapper: etree._Element
    properties: etree._Element
    grouped: bool

    @property
    def id(self) -> str:
        return self.properties.get("name") or self.shape_id

    @property
    def shape_id(self) -> str:
        return self.properties.get("id", "")

    @property
    def type(self) -> str:
        kind = _local(self.node)
        if kind == "sp":
            if _find(self.node, ".//m:oMath") is not None:
                return "equation"
            properties = _find(self.node, "p:nvSpPr/p:cNvSpPr")
            explicit_textbox = properties is not None and properties.get("txBox") in {"1", "true"}
            contains_text = any(node.text for node in self.node.findall("p:txBody/a:p/*/a:t", NS))
            return "text" if explicit_textbox or contains_text else "shape"
        if kind == "graphicFrame":
            if _find(self.node, ".//c:chart") is not None:
                return "chart"
            if _find(self.node, ".//a:tbl") is not None:
                return "table"
        return {
            "pic": "image",
            "graphicFrame": "graphic",
            "cxnSp": "connector",
            "grpSp": "group",
        }.get(kind, kind)


@dataclass
class _Slide:
    id: str
    native_id: str
    index: int
    part: str
    xml: etree._Element
    relationships: etree._Element

    @property
    def tree(self) -> etree._Element:
        return _find(self.xml, "p:cSld/p:spTree")


def _slides(parts: dict[str, bytes]) -> tuple[list[_Slide], tuple[int, int]]:
    main = "ppt/presentation.xml"
    try:
        presentation = _parse(parts[main])
        relations = {rel.get("Id"): rel for rel in _rels(parts, main)}
        size = _find(presentation, "p:sldSz")
        dimensions = int(size.get("cx")), int(size.get("cy"))
        values = []
        native_ids = set()
        slide_parts = set()
        for pos, node in enumerate(presentation.findall("p:sldIdLst/p:sldId", NS), 1):
            native_id = node.get("id", "")
            part = _target(main, relations[node.get(_tag("r:id"))])
            if not native_id or native_id in native_ids or part in slide_parts:
                raise RevisionError("The presentation contains missing or duplicate native slide identities.")
            native_ids.add(native_id)
            slide_parts.add(part)
            xml = _parse(parts[part])
            content = _find(xml, "p:cSld")
            if content is None or _find(content, "p:spTree") is None:
                raise RevisionError(f"Slide {pos} has no editable slide tree.")
            values.append(_Slide(
                content.get("name") or native_id, native_id, pos, part, xml, _rels(parts, part)
            ))
        return values, dimensions
    except (KeyError, AttributeError, ValueError, etree.XMLSyntaxError) as error:
        if isinstance(error, RevisionError):
            raise
        raise RevisionError(f"Invalid presentation package: {error}") from error


def _objects(tree: etree._Element, grouped: bool = False):
    for wrapper in tree:
        node = wrapper
        if wrapper.tag == _tag("mc:AlternateContent"):
            branches = list(wrapper.findall("mc:Choice", NS)) + list(wrapper.findall("mc:Fallback", NS))
            visible = [child for branch in branches for child in branch if _local(child) in OBJECT_NAMES]
            if not visible:
                continue
            node = visible[0]
        if _local(node) not in OBJECT_NAMES:
            continue
        properties = _properties(node)
        if properties is None:
            continue
        yield _Object(node, wrapper, properties, grouped)
        if node.tag == _tag("p:grpSp"):
            yield from _objects(node, grouped=True)


def _transform(obj: _Object) -> etree._Element | None:
    for path in ("p:spPr/a:xfrm", "p:xfrm", "p:grpSpPr/a:xfrm"):
        value = _find(obj.node, path)
        if value is not None:
            return value
    return None


def _text(obj: _Object) -> str:
    if obj.type == "equation":
        return "".join(node.text or "" for node in obj.node.findall(".//m:t", NS))
    paragraphs = obj.node.findall("p:txBody/a:p", NS)
    if not paragraphs and obj.type == "table":
        paragraphs = obj.node.findall(".//a:p", NS)
    return "\n".join(_paragraph_text(paragraph) for paragraph in paragraphs)


def _paragraph_text(paragraph: etree._Element) -> str:
    return "".join(
        "\n" if child.tag == _tag("a:br") else "".join(token.text or "" for token in child.findall("a:t", NS))
        for child in paragraph
    )


def _own_xml(obj: _Object) -> bytes:
    if obj.type != "group":
        return _canonical(obj.wrapper)
    shell = deepcopy(obj.node)
    for child in list(shell):
        if _local(child) in OBJECT_NAMES or child.tag == _tag("mc:AlternateContent"):
            shell.remove(child)
    return _canonical(shell)


def _style(obj: _Object) -> dict:
    values = {}
    fill = _find(obj.node, "p:spPr/a:solidFill/a:srgbClr")
    line = _find(obj.node, "p:spPr/a:ln/a:solidFill/a:srgbClr")
    if fill is not None:
        values["fill"] = fill.get("val")
    if line is not None:
        values["line"] = line.get("val")
    first_run = _find(obj.node, "p:txBody/a:p/a:r/a:rPr")
    if first_run is None:
        first_run = _find(obj.node, "p:txBody/a:p/a:pPr/a:defRPr")
    if first_run is not None:
        font = _find(first_run, "a:latin")
        color = _find(first_run, "a:solidFill/a:srgbClr")
        if font is not None:
            values["font"] = font.get("typeface")
        if color is not None:
            values["color"] = color.get("val")
        for attr, key in (("sz", "font_size_centi_pt"), ("b", "bold"), ("i", "italic")):
            if first_run.get(attr) is not None:
                values[key] = first_run.get(attr)
    return values


def _object_snapshot(obj: _Object, slide: _Slide, parts: dict[str, bytes]) -> dict:
    transform = _transform(obj)
    box = None
    rotation = 0
    if transform is not None:
        off = _find(transform, "a:off")
        ext = _find(transform, "a:ext")
        if off is not None and ext is not None:
            box = [int(off.get(key, "0")) for key in ("x", "y")]
            box.extend(int(ext.get(key, "0")) for key in ("cx", "cy"))
        rotation = int(transform.get("rot", "0"))
    item = {
        "id": obj.id,
        "shape_id": obj.shape_id,
        "type": obj.type,
        "text": _text(obj),
        "box_emu": box,
        "rotation": rotation,
        "style": _style(obj),
        "grouped": obj.grouped,
        "locked": any(
            child.get(attr) in {"1", "true"}
            for child in obj.node.iter()
            if _local(child) in {"spLocks", "picLocks", "graphicFrameLocks", "grpSpLocks"}
            for attr in ("noSelect", "noMove")
        ),
        "xml_sha256": _digest(_own_xml(obj)),
    }
    if obj.type == "image":
        blip = _find(obj.node, "p:blipFill/a:blip")
        if blip is not None:
            embed = blip.get(_tag("r:embed")) or blip.get(_tag("r:link"))
            relation = next((rel for rel in slide.relationships if rel.get("Id") == embed), None)
            if relation is not None:
                media = _target(slide.part, relation)
                if media in parts:
                    item["image_sha256"] = _digest(parts[media])
                elif relation.get("Target"):
                    item["image_target"] = relation.get("Target")
    return item


def _snapshot(slides: list[_Slide], parts: dict[str, bytes], dimensions: tuple[int, int]) -> dict:
    return {
        "schema_version": 1,
        "dimensions_emu": list(dimensions),
        "slides": [
            {
                "id": slide.id,
                "native_id": slide.native_id,
                "index": slide.index,
                "part": slide.part,
                "objects": [_object_snapshot(obj, slide, parts) for obj in _objects(slide.tree)],
            }
            for slide in slides
        ],
    }


def snapshot_deck(pptx: Path) -> dict:
    """Read slide order and object identities, geometry, visible text, and media."""
    parts = _read_parts(Path(pptx))
    slides, dimensions = _slides(parts)
    return _snapshot(slides, parts, dimensions)


def _identifiers(record: dict) -> set[str]:
    return {record[key] for key in ("id", "native_id", "stable_id") if record.get(key)}


def _stable_id(record: dict) -> str:
    return record.get("stable_id") or record["id"]


def _choose_current_slides(old: dict, current: list[dict]) -> tuple[list[dict], bool]:
    stable = _stable_id(old)
    old_names = {obj["id"] for obj in old["objects"]}
    named = [item for item in current if item["id"] != item["native_id"] and item["id"] == stable]
    candidates = named or current
    ranked = [
        (len(old_names.intersection(obj["id"] for obj in item["objects"])), item["native_id"] == old["native_id"], item)
        for item in candidates
    ]
    if not ranked:
        return [], False
    best = max((score, native) for score, native, _ in ranked)
    if not named and best == (0, False):
        return [], False
    matches = [item for score, native, item in ranked if (score, native) == best]
    # Native IDs may be reused after deletion. Without an explicit page name or a
    # surviving named object, unchanged native identity alone cannot reattach an alias.
    native_only = not named and best[0] == 0
    weak = native_only and (old_names or any(item["objects"] or item["part"] != old["part"] for item in matches))
    return matches, bool(weak)


def _checkpoint_aliases(snapshot: dict, previous: dict) -> dict:
    """Keep previous semantic IDs and explicitly describe additions or deletions."""
    old_slides = previous.get("slides", [])
    if not old_slides:
        return snapshot
    matches: dict[str, list[dict]] = {}
    current = snapshot["slides"]
    unresolved = set()
    unresolved_parts = set()
    removed = []
    for old in old_slides:
        candidates, weak = _choose_current_slides(old, current)
        if len(candidates) == 1 and not weak:
            matches.setdefault(candidates[0]["part"], []).append(old)
        elif candidates:
            unresolved.add(_stable_id(old))
            unresolved_parts.update(item["part"] for item in candidates)
        else:
            removed.append(_stable_id(old))
    reserved = {_stable_id(old) for old in old_slides}
    added = []
    for slide in current:
        aliases = matches.get(slide["part"], [])
        if len(aliases) == 1 and slide["part"] not in unresolved_parts:
            alias = _stable_id(aliases[0])
            if alias != slide["id"]:
                slide["stable_id"] = alias
            if aliases[0].get("user_added"):
                slide["user_added"] = True
            continue
        if aliases or slide["part"] in unresolved_parts:
            unresolved.update(_stable_id(old) for old in aliases)
            continue
        proposed = slide["id"]
        if proposed == slide["native_id"] or proposed in reserved:
            proposed = f"user-slide-{slide['native_id']}"
            while proposed in reserved:
                proposed += "-new"
        if proposed != slide["id"]:
            slide["stable_id"] = proposed
        reserved.add(proposed)
        slide["user_added"] = True
        added.append(proposed)
    if added or removed or unresolved:
        snapshot["page_adoption"] = {"added": added, "deleted": removed, "unresolved": sorted(unresolved)}
    return snapshot


def _prior_slide(slide: dict, previous: list[dict]) -> dict | None:
    matches = [old for old in previous if _stable_id(slide) == _stable_id(old)]
    return matches[0] if len(matches) == 1 else None


def _prior_object(obj: dict, previous: list[dict]) -> dict | None:
    matches = [old for old in previous if obj["id"] == old["id"]]
    if len(matches) == 1:
        return matches[0]
    eligible = matches or previous
    return next(
        (old for old in eligible if old["shape_id"] == obj["shape_id"] and old["type"] == obj["type"]),
        None,
    )


def _human_ownership(snapshot: dict, baseline: dict, locked_ids: set[str]) -> dict:
    previous = baseline.get("slides", [])
    raw_ownership = baseline.get("ownership", {"schema_version": 1, "objects": []})
    if raw_ownership.get("schema_version") != 1:
        raise RevisionError("Unsupported human-ownership checkpoint schema.")
    inherited = {
        (entry["slide_part"], entry["shape_id"]): set(entry["protects"])
        for entry in raw_ownership["objects"]
    }
    ownership = {}
    for slide in snapshot["slides"]:
        old_slide = _prior_slide(slide, previous)
        old_objects = old_slide["objects"] if old_slide else []
        for obj in slide["objects"]:
            old = _prior_object(obj, old_objects)
            protects = set(inherited.get((old_slide["part"], old["shape_id"]), ())) if old is not None else set()
            if previous:
                if obj["type"] == "text" and (old is None or obj["text"] != old["text"]):
                    protects.add("text")
                if obj["type"] == "image" and (
                    old is None or old["type"] != "image"
                    or obj.get("image_sha256") != old.get("image_sha256")
                    or obj.get("image_target") != old.get("image_target")
                ):
                    protects.add("image")
            if obj["id"] in locked_ids:
                protects.add("lock")
            if protects:
                ownership[(slide["part"], obj["shape_id"])] = protects
    return ownership


def _save_ownership(snapshot: dict, ownership: dict) -> None:
    entries = []
    for slide in snapshot["slides"]:
        for obj in slide["objects"]:
            protects = ownership.get((slide["part"], obj["shape_id"]))
            if protects:
                entries.append({
                    "slide_part": slide["part"],
                    "shape_id": obj["shape_id"],
                    "object_id": obj["id"],
                    "protects": sorted(protects),
                })
    if entries:
        snapshot["ownership"] = {"schema_version": 1, "objects": entries}


def _select_slide(
    slides: list[_Slide], command: dict, baseline: dict, current: dict,
) -> tuple[_Slide, dict | None]:
    slide_id = command.get("slide_id")
    slide_index = command.get("slide_index")
    base_slides = baseline.get("slides", [])
    current_by_part = {record["part"]: record for record in current["slides"]}
    if slide_id is not None:
        slide_id = str(slide_id)
        base_candidates = [item for item in base_slides if slide_id in _identifiers(item)]
        if len(base_candidates) == 1:
            previous_name = _stable_id(base_candidates[0])
            unresolved = current.get("page_adoption", {}).get("unresolved", [])
            candidates = [item for item in slides if _stable_id(current_by_part[item.part]) == previous_name
                          and previous_name not in unresolved]
        else:
            candidates = [item for item in slides if slide_id in _identifiers(current_by_part[item.part])]
        if slide_index is not None:
            candidates = [item for item in candidates if item.index == slide_index]
    elif isinstance(slide_index, int) and not isinstance(slide_index, bool):
        candidates = [item for item in slides if item.index == slide_index]
        base_candidates = []
    else:
        raise RevisionError("A revision needs slide_id or one-based slide_index.")
    if len(candidates) != 1:
        raise RevisionConflict("The returned deck does not identify one matching slide.", [command])
    selected = candidates[0]
    if len(base_candidates) > 1:
        raise RevisionConflict("The checkpoint matches more than one slide.", [command])
    return selected, _prior_slide(current_by_part[selected.part], base_slides)


def _select_object(slide: _Slide, command: dict, previous: dict | None) -> tuple[_Object, dict | None]:
    name = command.get("object_id")
    if not isinstance(name, str) or not name:
        raise RevisionError("A revision needs an object_id.")
    objects = list(_objects(slide.tree))
    matches = [obj for obj in objects if obj.id == name]
    previous_objects = previous["objects"] if previous else []
    base_matches = [obj for obj in previous_objects if obj["id"] == name]
    if len(matches) != 1:
        raise RevisionConflict(
            "The returned deck does not identify one matching object. It may have been removed or renamed.",
            [command],
        )
    obj = matches[0]
    if not base_matches:
        base_matches = [item for item in previous_objects if item["shape_id"] == obj.shape_id]
    if len(base_matches) > 1:
        raise RevisionConflict("The checkpoint matches more than one object.", [command])
    return obj, next(iter(base_matches), None)


def _validate_reflow(command: dict, current: dict, protects: set[str]) -> None:
    if "lock" in protects or current["locked"]:
        raise RevisionConflict("The planned reflow touches a locked object.", [command])
    if command["op"] == "set_text" and "text" in protects and command.get("text") != current["text"]:
        raise RevisionConflict("The planned reflow would replace text edited by the user.", [command])
    if command["op"] == "replace_image" and "image" in protects:
        raise RevisionConflict("The planned reflow would replace a user-provided image.", [command])


def _validate_group_scope(
    slide: _Slide, obj: _Object, change: dict, snapshot: dict, ownership: dict,
) -> None:
    if obj.grouped:
        groups = [_properties(node) for node in obj.node.iterancestors(_tag("p:grpSp"))]
        ancestors = [group.get("id") for group in groups if group is not None]
    else:
        ancestors = []
    if obj.type == "group" and change["op"] == "set_geometry":
        descendants = [child.shape_id for child in _objects(obj.node, grouped=True)]
    else:
        descendants = []
    for shape_id in [*ancestors, *descendants]:
        key = (slide.part, shape_id)
        if snapshot[key]["locked"] or "lock" in ownership.get(key, set()):
            raise RevisionConflict("This change also affects a locked group or its locked descendants.", [change])


@dataclass(frozen=True)
class _TextSpan:
    start: int
    end: int
    value: str
    owner: etree._Element
    token: etree._Element | None

    @property
    def editable(self) -> bool:
        return self.owner.tag == _tag("a:r") and self.token is not None


def _paragraph_spans(paragraph: etree._Element) -> list[_TextSpan]:
    spans = []
    position = 0
    for child in paragraph:
        if child.tag == _tag("a:br"):
            spans.append(_TextSpan(position, position + 1, "\n", child, None))
            position += 1
        for token in child.findall("a:t", NS):
            value = token.text or ""
            spans.append(_TextSpan(position, position + len(value), value, child, token))
            position += len(value)
    return spans


def _format_signature(element: etree._Element | None) -> bytes:
    return _canonical(element) if element is not None else b""


def _run_formats(paragraph: etree._Element) -> set[bytes]:
    return {_format_signature(_find(span.owner, "a:rPr")) for span in _paragraph_spans(paragraph) if span.editable}


def _append_run(paragraph: etree._Element, value: str) -> None:
    end = _find(paragraph, "a:endParaRPr")
    run = etree.Element(_tag("a:r"))
    etree.SubElement(run, _tag("a:t")).text = value
    if end is None:
        paragraph.append(run)
    else:
        paragraph.insert(paragraph.index(end), run)


def _edit_paragraph(paragraph: etree._Element, start: int, end: int, value: str, inherit: str | None) -> None:
    spans = _paragraph_spans(paragraph)
    if start == end:
        selected = [span for span in spans if span.start <= start <= span.end]
        affected = []
    else:
        selected = [span for span in spans if span.start < end and span.end > start]
        affected = selected
    if any(not span.editable for span in affected):
        raise RevisionConflict("The text range crosses a native field or soft line break. Split the edit at that boundary.")
    candidates = [span for span in selected if span.editable]
    if not candidates:
        if not spans and start == end == 0:
            _append_run(paragraph, value)
            return
        raise RevisionConflict("The text range has no editable run. Choose a range inside ordinary text.")
    formats = {_format_signature(_find(span.owner, "a:rPr")) for span in candidates}
    if value and len(formats) > 1 and inherit is None:
        raise RevisionConflict(
            "The edit spans different text run formats. Choose an exact run or supply inherit_style 'start' or 'end'."
        )
    anchor = candidates[-1] if inherit == "end" else candidates[0]
    if start == end:
        offset = start - anchor.start
        anchor.token.text = anchor.value[:offset] + value + anchor.value[offset:]
        return
    for span in candidates:
        before = span.value[:max(0, start - span.start)]
        after = span.value[max(0, end - span.start):]
        span.token.text = before + (value if span is anchor else "") + after


def _edit_inferred(
    paragraph: etree._Element, old: str, new: str, inherit: str | None, offset: int = 0,
) -> None:
    if old == new:
        return
    prefix = 0
    for left, right in zip(old, new):
        if left != right:
            break
        prefix += 1
    suffix = 0
    for left, right in zip(reversed(old), reversed(new)):
        if left != right:
            break
        suffix += 1
    limit = min(len(old), len(new))
    if prefix + suffix > limit and len(_run_formats(paragraph)) > 1:
        raise RevisionConflict("Repeated text makes the formatted target ambiguous. Specify an exact text range.")
    suffix = min(suffix, limit - prefix)
    _edit_paragraph(paragraph, offset + prefix, offset + len(old) - suffix, new[prefix:len(new) - suffix], inherit)


def _edit_existing_lines(
    paragraphs: list[etree._Element], old: list[str], new: list[str], inherit: str | None,
) -> None:
    line_index = 0
    for paragraph, text in zip(paragraphs, old):
        lines = text.split("\n")
        offsets = [0]
        for line in lines[:-1]:
            offsets.append(offsets[-1] + len(line) + 1)
        for index in reversed(range(len(lines))):
            _edit_inferred(paragraph, lines[index], new[line_index + index], inherit, offset=offsets[index])
        line_index += len(lines)


def _edit_text_range(
    paragraphs: list[etree._Element], span: dict, old: str, value: str, inherit: str | None
) -> None:
    if not isinstance(span, dict) or set(span) - {"start", "end", "expected"}:
        raise RevisionError("range needs start and end Unicode codepoint offsets, with optional expected text.")
    start, end = span.get("start"), span.get("end")
    if (any(not isinstance(offset, int) or isinstance(offset, bool) for offset in (start, end))
            or not 0 <= start <= end <= len(old)):
        raise RevisionError("range must satisfy 0 <= start <= end <= visible text length.")
    if "expected" in span and span["expected"] != old[start:end]:
        raise RevisionConflict("The selected text has changed. Choose the range again in the returned deck.")
    if value == old[start:end]:
        return
    if "\n" in value:
        raise RevisionConflict("A range edit cannot introduce a paragraph break. Edit whole paragraphs or split the operation.")
    position = 0
    for paragraph in paragraphs:
        length = len(_paragraph_text(paragraph))
        if position <= start <= end <= position + length:
            _edit_paragraph(paragraph, start - position, end - position, value, inherit)
            return
        position += length + 1
    raise RevisionConflict("The text range crosses paragraph boundaries. Choose a separate edit for each paragraph.")


def _set_text(obj: _Object, command: dict) -> None:
    value = command.get("text")
    inherit = command.get("inherit_style")
    if not isinstance(value, str):
        raise RevisionError("set_text requires a string.")
    if inherit not in (None, "start", "end"):
        raise RevisionError("inherit_style must be start or end.")
    body = _find(obj.node, "p:txBody")
    if obj.type != "text" or body is None:
        raise RevisionError("set_text applies only to ordinary editable text shapes.")
    old = body.findall("a:p", NS)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    current = _text(obj)
    if "range" in command:
        if not old:
            old = [etree.SubElement(body, _tag("a:p"))]
        _edit_text_range(old, command["range"], current, value, inherit)
        return
    if current == value:
        return
    new_lines = value.split("\n")
    old_lines = [_paragraph_text(paragraph) for paragraph in old]
    if old and current.count("\n") + 1 == len(new_lines):
        _edit_existing_lines(old, old_lines, new_lines, inherit)
        return
    changed_structure = len(new_lines) != len(old)
    if any("\n" in line for line in old_lines):
        raise RevisionConflict("The shape has soft line breaks. Use a range within the intended line to retain them.")
    if changed_structure:
        run_styles = set().union(*(_run_formats(paragraph) for paragraph in old))
        paragraph_styles = {_format_signature(_find(paragraph, "a:pPr")) for paragraph in old}
        if len(run_styles) > 1 or len(paragraph_styles) > 1 or any(
            not span.editable for paragraph in old for span in _paragraph_spans(paragraph)
        ):
            raise RevisionConflict("Changing the paragraph count would affect mixed formatting. Revise the existing paragraphs individually.")
    for index, line in enumerate(new_lines):
        if index < len(old):
            paragraph = old[index]
        elif old:
            paragraph = deepcopy(old[-1])
            body.append(paragraph)
        else:
            paragraph = etree.SubElement(body, _tag("a:p"))
        _edit_inferred(paragraph, _paragraph_text(paragraph), line, inherit)
    for paragraph in old[len(new_lines):]:
        body.remove(paragraph)


def _number(value, field: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise RevisionError(f"{field} must be a finite number.")
    return float(value)


def _geometry(transform: etree._Element) -> tuple[int, int, int, int, int]:
    offset, extent = _find(transform, "a:off"), _find(transform, "a:ext")
    if offset is None or extent is None:
        raise RevisionError("The object has no rectangular transform.")
    return (int(offset.get("x")), int(offset.get("y")), int(extent.get("cx")), int(extent.get("cy")),
            int(transform.get("rot", "0")))


def _check_footprint(geometry: tuple[int, int, int, int, int], dimensions: tuple[int, int]) -> None:
    x, y, width, height, angle = geometry
    if width <= 0 or height <= 0:
        raise RevisionError("The resulting box width and height must be positive.")
    rotation = radians(angle / 60000)
    sine, cosine = abs(sin(rotation)), abs(cos(rotation))
    half_width = (width * cosine + height * sine) / 2
    half_height = (height * cosine + width * sine) / 2
    center_x, center_y = x + width / 2, y + height / 2
    # Rotated transforms in DrawingML are centered, and serialized positions round to whole EMU.
    if not (-1 <= center_x - half_width and center_x + half_width <= dimensions[0] + 1
            and -1 <= center_y - half_height and center_y + half_height <= dimensions[1] + 1):
        raise RevisionError("The updated object footprint extends outside the slide.")


def _set_geometry(
    obj: _Object, command: dict, unit: tuple[float, float], dimensions: tuple[int, int],
    slide: _Slide, parts: dict[str, bytes],
) -> dict | None:
    if obj.grouped:
        raise RevisionError("Geometry edits require a top-level object or group.")
    box = command.get("box")
    rotation = command.get("rotation")
    fit = command.get("fit")
    if box is None and rotation is None:
        raise RevisionError("set_geometry requires box or rotation.")
    if fit is not None and (fit not in ("cover", "contain") or obj.type != "image" or box is None):
        raise RevisionError("Geometry fit must be cover or contain and requires a picture box.")
    representations = [obj]
    if obj.wrapper.tag == _tag("mc:AlternateContent"):
        for branch in obj.wrapper:
            for node in branch:
                if node is obj.node:
                    continue
                props = _properties(node)
                if props is not None and props.get("name") == obj.id:
                    representations.append(_Object(node, obj.wrapper, props, obj.grouped))
    transforms = [_transform(item) for item in representations]
    if any(transform is None for transform in transforms):
        raise RevisionError(f"{obj.id} has no editable geometry.")
    previous = _geometry(transforms[0])
    if box is None:
        x, y, width, height = previous[:4]
    else:
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            raise RevisionError("box must contain x, y, width and height.")
        values = [_number(value, "box") for value in box]
        x, y, width, height = (round(value * scale) for value, scale in zip(values, unit * 2))
    angle = previous[4] if rotation is None else round((_number(rotation, "rotation") % 360) * 60000) % 21600000
    _check_footprint((x, y, width, height, angle), dimensions)

    picture = None
    old_width, old_height = previous[2:4]
    previous_ratio = old_width / old_height if min(old_width, old_height) > 0 else None
    ratio = width / height
    if obj.type == "image" and (fit is not None or previous_ratio is None or abs(previous_ratio - ratio) > 1e-6):
        selected, source_ratio = _resize_picture_fit(obj, slide, parts, ratio, fit, previous_ratio)
        picture = {"mode": selected, "frame_emu": [x, y, width, height]}
        if selected == "contain":
            # WPS renders destination fill insets as stretched. Fit the native picture transform
            # itself to the requested frame, keeping it editable and retaining the image bytes.
            fitted_width = min(width, max(1, round(height * source_ratio)))
            fitted_height = min(height, max(1, round(width / source_ratio)))
            x += (width - fitted_width) // 2
            y += (height - fitted_height) // 2
            width, height = fitted_width, fitted_height
        picture["visible_box_emu"] = [x, y, width, height]
    for transform in transforms:
        if box is not None:
            off, ext = _find(transform, "a:off"), _find(transform, "a:ext")
            if off is None or ext is None:
                raise RevisionError(f"{obj.id} has no rectangular transform.")
            off.attrib.update({"x": str(x), "y": str(y)})
            ext.attrib.update({"cx": str(width), "cy": str(height)})
        if rotation is not None:
            transform.set("rot", str(angle))

    return picture


def _rgb(value, field: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"#?[0-9A-Fa-f]{6}", value) is None:
        raise RevisionError(f"{field} must be a six-digit RGB color.")
    return value.lstrip("#").upper()


def _set_fill(node: etree._Element, color, field: str, predecessors: set[str]) -> None:
    for child in list(node):
        if _local(child) in FILL_NAMES:
            node.remove(child)
    if isinstance(color, str) and color.casefold() == "none" and field != "color":
        fill = etree.Element(_tag("a:noFill"))
    else:
        fill = etree.Element(_tag("a:solidFill"))
        etree.SubElement(fill, _tag("a:srgbClr"), val=_rgb(color, field))
    position = next((index for index, child in enumerate(node) if _local(child) not in predecessors), len(node))
    node.insert(position, fill)


def _text_properties(obj: _Object) -> list[etree._Element]:
    result = []
    for paragraph in obj.node.findall("p:txBody/a:p", NS):
        props = _find(paragraph, "a:pPr")
        if props is None:
            props = etree.Element(_tag("a:pPr"))
            paragraph.insert(0, props)
        default = _find(props, "a:defRPr")
        if default is None:
            default = etree.SubElement(props, _tag("a:defRPr"))
        result.append(default)
        for run in paragraph.findall("a:r", NS):
            runprops = _find(run, "a:rPr")
            if runprops is None:
                runprops = etree.Element(_tag("a:rPr"))
                run.insert(0, runprops)
            result.append(runprops)
    return result


def _set_style(obj: _Object, style: dict) -> None:
    accepted = {"font", "font_size", "bold", "italic", "color", "fill", "line", "line_width"}
    if not isinstance(style, dict) or not style or set(style) - accepted:
        raise RevisionError("set_style requires a nonempty style with supported keys.")
    text_properties = {"font", "font_size", "bold", "italic", "color"}.intersection(style)
    if text_properties:
        if obj.type != "text":
            raise RevisionError("Font formatting applies only to ordinary editable text shapes.")
        for node in _text_properties(obj):
            if "font" in style:
                font = style["font"]
                if not isinstance(font, str) or not font.strip():
                    raise RevisionError("font must be a nonempty typeface.")
                for face in ("latin", "ea"):
                    element = _find(node, f"a:{face}")
                    if element is None:
                        element = etree.Element(_tag(f"a:{face}"))
                        following = {"cs", "sym", "hlinkClick", "hlinkMouseOver", "extLst"}
                        if face == "latin":
                            following.add("ea")
                        index = next((i for i, child in enumerate(node) if _local(child) in following), len(node))
                        node.insert(index, element)
                    element.set("typeface", font)
            if "font_size" in style:
                size = _number(style["font_size"], "font_size")
                if not 1 <= size <= 4000:
                    raise RevisionError("font_size must be between 1 and 4000 points.")
                node.set("sz", str(round(size * 100)))
            for field, attr in (("bold", "b"), ("italic", "i")):
                if field in style:
                    if not isinstance(style[field], bool):
                        raise RevisionError(f"{field} must be a boolean.")
                    node.set(attr, str(int(style[field])))
            if "color" in style:
                _set_fill(node, style["color"], "color", {"ln"})
    if {"fill", "line", "line_width"}.intersection(style):
        node = _find(obj.node, "p:spPr")
        if node is None:
            raise RevisionError(f"{obj.id} does not expose shape fill or line styling.")
        if "fill" in style:
            _set_fill(node, style["fill"], "fill", {"xfrm", "prstGeom", "custGeom"})
        if "line" in style or "line_width" in style:
            line = _find(node, "a:ln")
            if line is None:
                line = etree.Element(_tag("a:ln"))
                before_effects = {"xfrm", "prstGeom", "custGeom"} | FILL_NAMES
                index = next((i for i, child in enumerate(node) if _local(child) not in before_effects), len(node))
                node.insert(index, line)
            if "line" in style:
                _set_fill(line, style["line"], "line", set())
            if "line_width" in style:
                width = _number(style["line_width"], "line_width")
                if not 0 <= width <= 1584:
                    raise RevisionError("line_width must be between 0 and 1584 points.")
                line.set("w", str(round(width * 12700)))


def _image_bytes(path: Path, fit: str, frame_ratio: float) -> tuple[bytes, str, str, tuple[int, int]]:
    data = path.read_bytes()
    with Image.open(BytesIO(data)) as source:
        mime = source.format
        image = ImageOps.exif_transpose(source)
        width, height = image.size
        keep_bytes = mime in {"PNG", "JPEG"} and source.getexif().get(274, 1) == 1
        if fit == "contain" and abs(width / height - frame_ratio) > 1e-6:
            # Build transparent padding so the existing picture frame, layer and transforms stay intact.
            canvas_width = max(width, round(height * frame_ratio))
            canvas_height = max(height, round(width / frame_ratio))
            if max(canvas_width, canvas_height) > 16384 or canvas_width * canvas_height > 64_000_000:
                ratio = min(16384 / max(canvas_width, canvas_height), (64_000_000 / (canvas_width * canvas_height)) ** 0.5)
                width, height = max(1, round(width * ratio)), max(1, round(height * ratio))
                canvas_width, canvas_height = max(1, round(canvas_width * ratio)), max(1, round(canvas_height * ratio))
                image = image.resize((width, height), Image.Resampling.LANCZOS)
            padded = Image.new("RGBA", (canvas_width, canvas_height))
            padded.paste(image.convert("RGBA"), ((canvas_width - width) // 2, (canvas_height - height) // 2))
            image = padded
            keep_bytes = False
        if keep_bytes:
            extension, content_type = ("jpg", "image/jpeg") if mime == "JPEG" else ("png", "image/png")
        else:
            encoded = BytesIO()
            image.save(encoded, format="PNG")
            data, extension, content_type = encoded.getvalue(), "png", "image/png"
        return data, extension, content_type, image.size


def _relative_rectangle(rect: etree._Element | None) -> tuple[float, float, float, float]:
    if rect is None:
        return 0.0, 0.0, 0.0, 0.0

    def proportion(edge: str) -> float:
        raw = rect.get(edge, "0")
        result = float(raw[:-1]) / 100 if raw.endswith("%") else float(raw) / 100000
        if not isfinite(result):
            raise RevisionError("Picture crop contains a non-finite edge.")
        return result

    return tuple(proportion(edge) for edge in ("l", "t", "r", "b"))


def _crop_rect(
    fill: etree._Element, width: int, height: int, ratio: float, fit: str, *,
    focus: tuple[float, float] = (0.5, 0.5), zoom_scale: float = 1,
) -> None:
    current = _find(fill, "a:srcRect")
    if current is not None:
        fill.remove(current)
    stretch = _find(fill, "a:stretch")
    if stretch is None:
        raise RevisionError("Picture does not use a supported stretch fill.")
    # Existing contain/cover may also have inner offsets. The replacement owns the crop.
    inset = _find(stretch, "a:fillRect")
    if inset is not None:
        for edge in ("l", "r", "t", "b"):
            inset.attrib.pop(edge, None)
    image_ratio = width / height
    if fit == "cover":
        crop = etree.Element(_tag("a:srcRect"))
        keep = (zoom_scale * min(1.0, ratio / image_ratio), zoom_scale * min(1.0, image_ratio / ratio))
        for visible, center, start, end in zip(keep, focus, ("l", "t"), ("r", "b")):
            total = 2 * round((1 - visible) * 50000) if center == 0.5 else round((1 - visible) * 100000)
            if not total:
                continue
            first = min(total, max(0, round((center - visible / 2) * 100000)))
            crop.attrib.update({start: str(first), end: str(total - first)})
        if len(crop.attrib):
            fill.insert(fill.index(stretch), crop)


def _resize_picture_fit(
    obj: _Object, slide: _Slide, parts: dict[str, bytes], ratio: float, fit: str | None,
    previous_ratio: float | None,
) -> tuple[str, float]:
    fill = _find(obj.node, "p:blipFill")
    blip = _find(fill, "a:blip") if fill is not None else None
    embedded_id = blip.get(_tag("r:embed")) if blip is not None else None
    relation = next((item for item in slide.relationships if item.get("Id") == embedded_id), None)
    media = _target(slide.part, relation) if relation is not None else None
    if media not in parts:
        raise RevisionError(f"{obj.id} has no embedded image. Provide an embedded replacement before resizing it.")
    try:
        with Image.open(BytesIO(parts[media])) as picture:
            width, height = picture.size
            if picture.getexif().get(274, 1) in {5, 6, 7, 8}:
                width, height = height, width
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise RevisionError(f"{obj.id} has no readable embedded image dimensions.") from error
    try:
        edges = _relative_rectangle(_find(fill, "a:srcRect"))
        inset = _relative_rectangle(_find(fill, "a:stretch/a:fillRect"))
    except ValueError as error:
        raise RevisionError(f"{obj.id} has invalid crop geometry.") from error
    if fit is None and any(edges) and any(inset):
        raise RevisionConflict("The picture has both source crop and destination inset. Choose cover or contain explicitly.")
    selected_fit = fit or ("cover" if any(edges) else "contain")
    left, top, right, bottom = edges
    focus = (0.5 + (left - right) / 2, 0.5 + (top - bottom) / 2)
    zoom_scale = 1
    source_ratio = width / height
    if selected_fit == "cover" and previous_ratio is not None and any(edges):
        visible = (1 - left - right, 1 - top - bottom)
        if min(visible) <= 0:
            raise RevisionError(f"{obj.id} has an empty source crop.")
        original_cover = (min(1, previous_ratio / source_ratio), min(1, source_ratio / previous_ratio))
        zoom_scale = min(1, *(value / cover for value, cover in zip(visible, original_cover)))
    _crop_rect(fill, width, height, ratio, selected_fit, focus=focus, zoom_scale=zoom_scale)
    return selected_fit, source_ratio


def _ensure_content_type(parts: dict[str, bytes], extension: str, content_type: str) -> bool:
    types = _parse(parts[CONTENT_TYPES])
    for item in types.findall("ct:Default", NS):
        if item.get("Extension", "").casefold() == extension:
            if item.get("ContentType") != content_type:
                raise RevisionError(f"Existing package has an unexpected content type for {extension}.")
            return False
    default = etree.Element(_tag("ct:Default"), Extension=extension, ContentType=content_type)
    position = next((index for index, child in enumerate(types) if child.tag == _tag("ct:Override")), len(types))
    types.insert(position, default)
    parts[CONTENT_TYPES] = _xml(types)
    return True


def _marker(label: _Object) -> str | None:
    text = MARKER_PUNCTUATION.sub("", _text(label))
    for marker in (LABEL_TEXT, MISSING_LABEL_TEXT):
        if MARKER_PUNCTUATION.sub("", marker) == text:
            return marker
    return None


def _label(slide: _Slide, change: dict) -> _Object | None:
    label_id = change.get("label_id", change["object_id"] + "-ai-label")
    if not isinstance(label_id, str) or not label_id:
        raise RevisionError("label_id must be a nonempty name.")
    matches = [item for item in _objects(slide.tree) if item.id == label_id]
    if len(matches) > 1:
        raise RevisionConflict("More than one generated-image label matches the request.", [change])
    if not matches:
        return None
    label = matches[0]
    # Even a predictable name cannot authorize deleting unrelated human text.
    if label.type != "text" or _marker(label) is None:
        raise RevisionConflict("The associated illustration label was edited. Confirm whether to retain it.", [change])
    return label


def _picture_from_placeholder(obj: _Object) -> _Object:
    if obj.node.tag != _tag("p:sp") or obj.wrapper is not obj.node:
        raise RevisionError("This missing-image placeholder cannot be converted to a picture.")
    original_props = _find(obj.node, "p:spPr")
    original_transform = _transform(obj)
    if original_props is None or original_transform is None:
        raise RevisionError("The missing-image placeholder has no usable geometry.")
    picture = etree.Element(_tag("p:pic"))
    identity = etree.SubElement(picture, _tag("p:nvPicPr"))
    properties = deepcopy(obj.properties)
    identity.append(properties)
    etree.SubElement(identity, _tag("p:cNvPicPr"))
    application_props = _find(obj.node, "p:nvSpPr/p:nvPr")
    identity.append(deepcopy(application_props) if application_props is not None else etree.Element(_tag("p:nvPr")))
    fill = etree.SubElement(picture, _tag("p:blipFill"))
    etree.SubElement(fill, _tag("a:blip"))
    stretch = etree.SubElement(fill, _tag("a:stretch"))
    etree.SubElement(stretch, _tag("a:fillRect"))
    shape_props = etree.SubElement(picture, _tag("p:spPr"))
    shape_props.append(deepcopy(original_transform))
    geometry = next((child for child in original_props if _local(child) in {"prstGeom", "custGeom"}), None)
    if geometry is not None:
        shape_props.append(deepcopy(geometry))
    else:
        geometry = etree.SubElement(shape_props, _tag("a:prstGeom"), prst="rect")
        etree.SubElement(geometry, _tag("a:avLst"))
    obj.wrapper.getparent().replace(obj.wrapper, picture)
    return _Object(picture, picture, properties, obj.grouped)


def _replace_image(
    obj: _Object, slide: _Slide, change: dict, parts: dict[str, bytes], project_dir: Path
) -> tuple[set[str], _Object | None, str]:
    real = change.get("real", False)
    if not isinstance(real, bool):
        raise RevisionError("real must be a boolean.")
    remove_label = change.get("remove_label", real)
    if not isinstance(remove_label, bool):
        raise RevisionError("remove_label must be a boolean.")
    label = _label(slide, change) if real and (remove_label or obj.type == "shape") else None
    if obj.type == "shape" and label is not None and _marker(label) == MISSING_LABEL_TEXT:
        obj = _picture_from_placeholder(obj)
    if not remove_label:
        label = None
    if obj.type != "image":
        raise RevisionError("replace_image requires a picture or a marked missing-image placeholder.")
    fill = _find(obj.node, "p:blipFill")
    blip = _find(fill, "a:blip") if fill is not None else None
    transform = _transform(obj)
    ext = _find(transform, "a:ext") if transform is not None else None
    if blip is None or ext is None:
        raise RevisionError(f"{obj.id} has no supported picture transform.")
    if not isinstance(change.get("path"), (str, Path)) or not str(change["path"]):
        raise RevisionError("replace_image requires a local picture path.")
    path = Path(change["path"])
    if not path.is_absolute():
        path = project_dir / path
    fit = change.get("fit", "cover")
    if fit not in {"cover", "contain"}:
        raise RevisionError("fit must be cover or contain.")
    try:
        ratio = int(ext.get("cx")) / int(ext.get("cy"))
        if ratio <= 0:
            raise ValueError("non-positive picture width")
        data, extension, mime, size = _image_bytes(path, fit, ratio)
    except (OSError, TypeError, ValueError, ZeroDivisionError, Image.DecompressionBombError) as error:
        raise RevisionError(f"Cannot use replacement image {path}: {error}") from error
    _crop_rect(fill, *size, ratio, fit)
    content_hash = _digest(data)
    media = f"ppt/media/visual2ppt-{content_hash}.{extension}"
    changed = {_relationship_part(slide.part)}
    if media not in parts:
        parts[media] = data
        changed.add(media)
    if _ensure_content_type(parts, extension, mime):
        changed.add(CONTENT_TYPES)
    existing = {item.get("Id") for item in slide.relationships}
    number = 1
    while f"rId{number}" in existing:
        number += 1
    identifier = f"rId{number}"
    previous_embed = blip.get(_tag("r:embed"))
    etree.SubElement(
        slide.relationships, _tag("rel:Relationship"), Id=identifier, Type=IMAGE_REL,
        Target=posixpath.relpath(media, posixpath.dirname(slide.part)),
    )
    blip.set(_tag("r:embed"), identifier)
    blip.attrib.pop(_tag("r:link"), None)
    for embedded_svg in [node for node in blip.iter() if _local(node) == "svgBlip"]:
        extension_node = embedded_svg.getparent()
        extension_node.remove(embedded_svg)
        if len(extension_node) == 0:
            extension_node.getparent().remove(extension_node)
    if previous_embed and not any(previous_embed in node.attrib.values() for node in slide.xml.iter()):
        for relation in list(slide.relationships):
            if relation.get("Id") == previous_embed and relation.get("Type") == IMAGE_REL:
                slide.relationships.remove(relation)
    if "alt_text" in change:
        if not isinstance(change["alt_text"], str):
            raise RevisionError("alt_text must be a string.")
        obj.properties.set("descr", change["alt_text"])
    elif real and label is not None and obj.properties.get("descr"):
        if LABEL_TEXT in obj.properties.get("descr"):
            obj.properties.set("descr", obj.properties.get("descr").replace(LABEL_TEXT, "").strip())
    if label is not None:
        label.wrapper.getparent().remove(label.wrapper)
    return changed, label, content_hash


def _snapshot_map(snap: dict) -> dict:
    result = {}
    for slide in snap["slides"]:
        for obj in slide["objects"]:
            key = (slide["part"], obj["shape_id"])
            if not obj["shape_id"] or key in result:
                raise RevisionError("The slide contains missing or duplicate native shape IDs.")
            result[key] = obj
    return result


def _write_deck(parts: dict[str, bytes], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, prefix=".visual2ppt-", suffix=".pptx", delete=False) as temp:
        path = Path(temp.name)
    try:
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as package:
            for name, data in parts.items():
                package.writestr(name, data)
        with ZipFile(path, "r") as package:
            problem = package.testzip()
            if problem:
                raise RevisionError(f"Could not write valid package part {problem}.")
        # Publish atomically; a concurrent version cannot be overwritten.
        os.link(path, output)
    except OSError as error:
        raise RevisionError(f"Could not publish {output}: {error}") from error
    finally:
        path.unlink(missing_ok=True)


def _reorder_slides(presentation: bytes, slides: list[_Slide], requested: list[_Slide]) -> bytes:
    root = _parse(presentation)
    order = _find(root, "p:sldIdLst")
    ids = {node.get("id"): node for node in order if node.tag == _tag("p:sldId")}
    if len(ids) != len(slides):
        raise RevisionError("Slide order does not have distinct native IDs.")
    if len(requested) != len(slides) or {item.part for item in requested} != {item.part for item in slides}:
        raise RevisionConflict("Slide order must include each returned slide exactly once.")
    for index, slide in enumerate(requested):
        order.insert(index, ids[slide.native_id])
        slide.index = index + 1
    return _xml(root)


def apply_revision(
    input: Path,
    output: Path,
    changes: list[dict],
    project_dir: Path,
    baseline: dict | None = None,
    reflow: bool = False,
    *,
    canvas: dict | None = None,
    locked_ids: list[str] | None = None,
) -> dict:
    """Edit a copy and verify that every unselected object's snapshot is unchanged.

    Use one-based slide_index or stable slide_id together with object_id. New
    geometry is expressed in project canvas pixels and rotation in degrees.
    Whole-deck reflow uses the same surgical operations with checkpoint guards.
    """
    source = Path(input).resolve()
    output = Path(output).resolve()
    if source == output or output.exists():
        raise RevisionError("Revision output must be a new file.")
    if not isinstance(changes, list) or not changes:
        raise RevisionError("Provide at least one targeted edit.")
    if reflow and not baseline:
        raise RevisionConflict("Whole-deck reflow requires the checkpoint from the previous export.")
    baseline = baseline or {}
    if baseline and baseline.get("schema_version") != 1:
        raise RevisionError("Unsupported object checkpoint schema.")
    parts = _read_parts(source)
    original_parts = parts.copy()
    slides, dimensions = _slides(parts)
    received_snapshot = _checkpoint_aliases(_snapshot(slides, parts, dimensions), baseline)
    before = _snapshot_map(received_snapshot)
    canvas = canvas or {"width": 1600, "height": 900}
    width = _number(canvas.get("width"), "canvas width")
    height = _number(canvas.get("height"), "canvas height")
    if min(width, height) <= 0:
        raise RevisionError("Canvas dimensions must be positive.")
    units = (dimensions[0] / width, dimensions[1] / height)
    ownership = _human_ownership(received_snapshot, baseline, set(locked_ids or ()))
    allowed = {"set_text", "set_style", "set_geometry", "replace_image", "reorder_slides"}
    resolved = []
    conflicts = []
    new_order = None
    for command in changes:
        if not isinstance(command, dict) or command.get("op") not in allowed:
            raise RevisionError("Each edit needs a supported op.")
        try:
            if command["op"] == "reorder_slides":
                if not reflow or new_order is not None:
                    raise RevisionError("reorder_slides requires explicit reflow and a single slide order.")
                ids = command.get("slide_ids")
                if not isinstance(ids, list) or not ids or not all(isinstance(item, str) for item in ids):
                    raise RevisionError("reorder_slides requires an ordered list of stable slide IDs.")
                new_order = [_select_slide(slides, {"slide_id": item}, baseline, received_snapshot)[0] for item in ids]
                continue
            slide, previous = _select_slide(slides, command, baseline, received_snapshot)
            obj, _ = _select_object(slide, command, previous)
            key = (slide.part, obj.shape_id)
            _validate_group_scope(slide, obj, command, before, ownership)
            if reflow:
                _validate_reflow(command, before[key], ownership.get(key, set()))
            resolved.append((slide, obj, command, key))
        except RevisionConflict as conflict:
            conflicts.append({"change": command, "reason": str(conflict)})
    if conflicts:
        raise RevisionConflict("Revision needs confirmation for one or more targets.", conflicts)
    targeted = set()
    audit = []
    possible_changes = set()
    changed_slides = {}
    for slide, obj, command, key in resolved:
        if obj.wrapper.getparent() is None:
            current = [item for item in _objects(slide.tree) if (item.id, item.shape_id) == (obj.id, obj.shape_id)]
            if len(current) != 1:
                raise RevisionConflict("A previous edit removed this target.", [command])
            obj = current[0]
        targeted.add(key)
        changed_slides[slide.part] = slide
        report = {"slide_id": slide.id, "object_id": obj.id, "op": command["op"]}
        if command["op"] == "set_text":
            try:
                _set_text(obj, command)
            except RevisionConflict as conflict:
                raise RevisionConflict(str(conflict), [{"change": command, "reason": str(conflict)}]) from conflict
            if command.get("human") is True:
                ownership.setdefault(key, set()).add("text")
        elif command["op"] == "set_style":
            _set_style(obj, command.get("style"))
        elif command["op"] == "set_geometry":
            try:
                picture = _set_geometry(obj, command, units, dimensions, slide, parts)
            except RevisionConflict as conflict:
                raise RevisionConflict(str(conflict), [{"change": command, "reason": str(conflict)}]) from conflict
            if picture is not None:
                report["picture_fit"] = picture["mode"]
                report["picture_geometry"] = picture
        else:
            modified, label, media = _replace_image(obj, slide, command, parts, Path(project_dir))
            possible_changes.update(modified)
            report["image_sha256"] = media
            if command.get("real") is True:
                ownership.setdefault(key, set()).add("image")
            if label is not None:
                label_key = (slide.part, label.shape_id)
                if reflow and ("lock" in ownership.get(label_key, set()) or before[label_key]["locked"]):
                    raise RevisionConflict("The AI label is locked.", [command])
                targeted.add(label_key)
                report["removed_label_id"] = label.id
        audit.append(report)
    for part, slide in changed_slides.items():
        possible_changes.add(part)
        parts[part] = _xml(slide.xml)
        rel_part = _relationship_part(part)
        if rel_part in possible_changes:
            parts[rel_part] = _xml(slide.relationships)
    if new_order is not None:
        main = "ppt/presentation.xml"
        parts[main] = _reorder_slides(parts[main], slides, new_order)
        slides = new_order
        possible_changes.add(main)
        audit.append({"op": "reorder_slides", "slide_ids": [item.id for item in new_order]})
    # Bind the new snapshot to the already reconciled returned deck. Otherwise an authorized
    # edit to all formerly matching object names could confuse the page reconciliation again.
    output_snapshot = _checkpoint_aliases(_snapshot(slides, parts, dimensions), received_snapshot)
    if "page_adoption" in received_snapshot:
        output_snapshot["page_adoption"] = received_snapshot["page_adoption"]
    after = _snapshot_map(output_snapshot)
    untouched_before = {key: value for key, value in before.items() if key not in targeted}
    untouched_after = {key: value for key, value in after.items() if key not in targeted}
    if untouched_before != untouched_after:
        raise RevisionError("Unselected objects changed during revision.")
    changed = {part for part in set(original_parts) | set(parts) if original_parts.get(part) != parts.get(part)}
    if changed - possible_changes:
        raise RevisionError("An unrelated package part changed during revision.")
    _save_ownership(output_snapshot, ownership)
    _write_deck(parts, output)
    report = {
        "output": str(output),
        "reflow": reflow,
        "changes": audit,
        "changed_parts": sorted(changed),
        "untouched_objects_verified": len(untouched_before),
        "snapshot": output_snapshot,
    }
    if "page_adoption" in received_snapshot:
        report["page_adoption"] = received_snapshot["page_adoption"]
    return report
