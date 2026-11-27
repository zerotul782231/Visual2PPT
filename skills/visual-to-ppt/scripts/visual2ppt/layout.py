"""Inspect draft geometry and accept only bounded, non-regressing local changes."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations
from math import ceil, isfinite
from pathlib import Path
import re
import unicodedata

from PIL import Image


_CONTENT = {"text", "image", "table", "chart", "equation"}
_TEXT_ROLES = {"title", "subtitle", "body", "caption", "label", "footer", "eyebrow"}
_BACKPLATES = {"background", "container", "decoration", "decorative"}
_ROUND_RECTS = {"roundRect", "roundedRect", "roundedRectangle"}
_EPSILON = 1e-6
_CANDIDATE_LIMIT = 128


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _box(value):
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(map(_number, value)):
        if value[2] > 0 and value[3] > 0:
            return tuple(value)
    return None


def _area(box):
    return box[2] * box[3]


def _intersection(a, b):
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, width) * max(0, height)


def _fits(inner, outer):
    return (
        inner[0] >= outer[0] and inner[1] >= outer[1]
        and inner[0] + inner[2] <= outer[0] + outer[2]
        and inner[1] + inner[3] <= outer[1] + outer[3]
    )


def _hex(value):
    if isinstance(value, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        return "#" + value.lstrip("#").upper()
    return None


def _contrast(foreground, background):
    def luminance(value):
        rgb = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722)))

    low, high = sorted((luminance(foreground), luminance(background)))
    return (high + 0.05) / (low + 0.05)


def _style(obj):
    style = obj.get("style")
    return style if isinstance(style, dict) else {}


def _role(obj):
    role = obj.get("role")
    return role if isinstance(role, str) else None


def _plain_text(obj):
    # Rich runs may override type size and color. Leave their fit and contrast
    # to the actual rendered review.
    value = obj.get("text")
    if isinstance(value, str) and value.strip() and not ({"runs", "paragraphs"} & obj.keys()):
        return value
    return None


def _estimated_text_size(text, style, box, canvas):
    font_size = style.get("font_size", style.get("font_pt", 18))
    if not _number(font_size) or font_size <= 0:
        return None
    point = max(canvas[2:]) / 960
    em = font_size * point
    wrap = style.get("wrap", "square") not in (False, "none", "off")
    line_height = style.get("line_height", 1.2)
    if not _number(line_height) or not 1 <= line_height <= 2:
        line_height = 1.2

    def glyph(char):
        if unicodedata.combining(char):
            return 0
        if unicodedata.east_asian_width(char) in {"F", "W"}:
            return 1
        if char.isspace():
            return 0.30
        if char in "ilI.,!:;|":
            return 0.28
        if char in "mwMW@%":
            return 0.83
        return 0.55

    widths = [sum(map(glyph, line)) * em for line in text.splitlines()]
    if not widths:
        return None
    longest = max(widths)
    lines = sum(max(1, ceil(value / box[2] - _EPSILON)) for value in widths) if wrap else len(widths)
    width = box[2] if wrap else longest
    return width, lines * line_height * em, font_size


def _picture_info(root, name, cache):
    if not root or not isinstance(name, str) or not name:
        return None
    if name in cache:
        return cache[name]
    candidate = Path(name)
    path = (root / candidate).resolve()
    if candidate.is_absolute() or not path.is_relative_to(root):
        result = None
    else:
        try:
            with Image.open(path) as image:
                width, height = image.size
                if image.getexif().get(274, 1) in {5, 6, 7, 8}:
                    width, height = height, width
                opaque = "A" not in image.getbands() and "transparency" not in image.info
                result = width, height, opaque
        except (OSError, ValueError, Image.DecompressionBombError):
            result = None
    cache[name] = result
    return result


def _picture_box(box, info, fit):
    if not info or fit != "contain":
        return box
    iw, ih, _ = info
    x, y, w, h = box
    scale = min(w / iw, h / ih)
    width, height = iw * scale, ih * scale
    return x + (w - width) / 2, y + (h - height) / 2, width, height


def _rotate(obj):
    return bool(obj.get("rotation") or _style(obj).get("rotation"))


@dataclass(frozen=True)
class _Item:
    obj: dict
    box: tuple
    footprint: tuple
    layer: tuple
    picture: tuple | None

    @property
    def id(self):
        return self.obj["id"]


def _solid_backdrop(item):
    """Return a known opaque area and color where native fill is predictable."""
    obj = item.obj
    if _rotate(obj):
        return None, None
    if obj.get("type") == "image":
        return (item.footprint, None) if item.picture and item.picture[2] else (None, None)
    if obj.get("type") not in {"shape", "path"}:
        return None, None
    style = _style(obj)
    fill = _hex(style.get("fill"))
    if not fill or style.get("opacity", 1) != 1 or style.get("transparency", 0) != 0:
        return None, None
    preset = obj.get("preset", obj.get("kind", "rect"))
    if obj.get("type") == "shape" and preset in {"rect", "rectangle"}:
        return item.box, fill
    if obj.get("type") == "shape" and preset in _ROUND_RECTS:
        x, y, width, height = item.box
        inset = min(width, height) / 4
        return (x + inset, y + inset, width - 2 * inset, height - 2 * inset), fill
    return None, None


def _has_fill_or_image(item):
    return item.obj.get("type") == "image" or (
        item.obj.get("type") in {"shape", "path"} and _style(item.obj).get("fill") not in (None, "none")
    )


def _background_for(text, items, slide_background):
    for candidate in reversed(items):
        if candidate.layer >= text.layer or _intersection(text.box, candidate.footprint) <= _EPSILON:
            continue
        if not _has_fill_or_image(candidate):
            continue
        area, color = _solid_backdrop(candidate)
        if color and area and _fits(text.box, area):
            return color, candidate.id
        # A gradient, picture, or partial/mixed coverage requires rendering.
        return None, None
    return slide_background, "slide_background"


def _issue(code, severity, slide_id, objects, reason, **evidence):
    return {"code": code, "severity": severity, "slide_id": slide_id, "object_ids": list(objects),
            "message": reason, "evidence": evidence}


def issue_signature(issue):
    """Identify the same issue across candidate layouts, excluding measurements."""
    return issue["slide_id"], issue["code"], issue["severity"], tuple(sorted(issue["object_ids"]))


def _issue_extent(issue):
    evidence = issue["evidence"]
    if issue["code"] == "object-overlap":
        return evidence["fraction_of_smaller"]
    if issue["code"] == "low-text-contrast":
        return evidence["threshold"] - evidence["contrast_ratio"]
    if issue["code"] == "text-fit-risk":
        return max(a / b for a, b in zip(evidence["estimated_size"], evidence["box"][2:]))
    return 0


def _is_intended(a, b):
    def allows(obj, other):
        peers = obj.get("allow_overlap_with")
        return isinstance(peers, list) and other in peers

    return (
        _role(a.obj) in _BACKPLATES or _role(b.obj) in _BACKPLATES
        or a.obj.get("parent_id") == b.id or b.obj.get("parent_id") == a.id
        or allows(a.obj, b.id) or allows(b.obj, a.id)
    )


def _reading_issues(slide, items):
    order = slide.get("reading_order")
    if order is None:
        return []
    slide_id = slide["id"]
    known = {item.id: item for item in items}
    if (not isinstance(order, list) or any(not isinstance(id_, str) or id_ not in known for id_ in order)
            or len(order) != len(set(order))):
        return [_issue("reading-order-invalid", "hard", slide_id, [],
                       "Reading order needs distinct IDs from the same slide.", reading_order=order)]
    rank = {identifier: index for index, identifier in enumerate(order)}
    issues = []
    if not order:
        return issues
    for first, second in combinations(order, 2):
        a, b = known[first], known[second]
        if (
            _role(b.obj) == "title" and _role(a.obj) in {"subtitle", "body", "caption"}
        ) or (
            _role(a.obj) == "caption" and a.obj.get("caption_for", a.obj.get("parent_id")) == second
        ):
            issues.append(_issue("reading-order-role", "warning", slide_id, [first, second],
                                 "The declared sequence puts context after dependent content.",
                                 positions=[rank[first], rank[second]]))
    return issues


def _parent_issues(slide_id, items):
    known = {item.id: item for item in items}
    for item in items:
        caption_for = item.obj.get("caption_for")
        if caption_for is not None and (
            not isinstance(caption_for, str) or caption_for not in known
            or known[caption_for].obj.get("type") not in {"shape", "path", "image", "chart", "table", "equation"}
            or _role(item.obj) != "caption"
        ):
            yield _issue("caption-target-invalid", "hard", slide_id, [item.id],
                         "A caption must identify a visual object on the same slide.", caption_for=caption_for)
        parent = item.obj.get("parent_id")
        if parent is None:
            continue
        if not isinstance(parent, str) or parent not in known:
            yield _issue("parent-invalid", "hard", slide_id, [item.id],
                         "The parent must identify an object on the same slide.", parent_id=parent)
            continue
        seen = {item.id}
        cursor = parent
        while isinstance(cursor, str) and cursor in known and cursor not in seen:
            seen.add(cursor)
            cursor = known[cursor].obj.get("parent_id")
        if isinstance(cursor, str) and cursor in seen:
            yield _issue("parent-cycle", "hard", slide_id, [item.id, parent],
                         "Parent links must not form a cycle.")
        elif not _fits(item.box, known[parent].box):
            yield _issue("outside-parent", "hard", slide_id, [item.id, parent],
                         "The object extends beyond its declared parent.", object_box=list(item.box),
                         parent_box=list(known[parent].box))


def _diagnose_slide(slide, canvas, root, image_cache):
    from .render import RenderError, shape_preset

    issues, items, known_ids = [], [], set()
    slide_id = slide["id"]
    objects = slide.get("objects", [])
    if not isinstance(objects, list):
        return [_issue("objects-invalid", "hard", slide_id, [], "Slide objects must be a list.")]
    for index, obj in enumerate(objects):
        if not isinstance(obj, dict) or not isinstance(obj.get("id"), str) or not obj["id"]:
            issues.append(_issue("object-id-invalid", "hard", slide_id, [], "An object needs an ID.",
                                 object_index=index))
            continue
        identifier = obj["id"]
        if identifier in known_ids:
            issues.append(_issue("object-id-duplicate", "hard", slide_id, [identifier],
                                 "Object IDs must be unique within a slide."))
            continue
        known_ids.add(identifier)
        box = _box(obj.get("box"))
        z = obj.get("z", index)
        if box is None or not _number(z):
            issues.append(_issue("geometry-invalid", "hard", slide_id, [identifier],
                                 "Set a finite box with positive dimensions and a finite z value."))
            continue
        if not _fits(box, canvas):
            issues.append(_issue("off-canvas", "hard", slide_id, [identifier],
                                 "The object extends outside the slide.", box=list(box), canvas=list(canvas)))
        kind, fit = obj.get("type"), obj.get("fit", "contain")
        if not isinstance(kind, str) or kind not in _CONTENT | {"shape", "path"}:
            issues.append(_issue("object-type-invalid", "hard", slide_id, [identifier],
                                 "The object type is outside the editable layout contract.", type=kind))
            continue
        role = _role(obj)
        if role and (
            role in _TEXT_ROLES and kind != "text" or role in _BACKPLATES and kind not in {"shape", "path", "image"}
        ):
            issues.append(_issue("role-type-mismatch", "hard", slide_id, [identifier],
                                 "The object type does not match its declared visual role.", role=role, type=kind))
        if kind == "shape":
            try:
                shape_preset(obj)
            except RenderError as err:
                issues.append(_issue("shape-preset-invalid", "hard", slide_id, [identifier], str(err),
                                     requested_preset=obj.get("preset", obj.get("kind"))))
        info = _picture_info(root, obj.get("path"), image_cache) if kind == "image" else None
        if kind == "image" and fit not in ("contain", "cover"):
            issues.append(_issue("picture-fit-invalid", "hard", slide_id, [identifier],
                                 "Use contain or cover for image fitting.", fit=fit))
        if kind == "image" and info and fit == "cover":
            iw, ih, _ = info
            ratio = (box[2] / box[3]) / (iw / ih)
            cropped = 1 - min(ratio, 1 / ratio)
            if cropped > 0.45:
                issues.append(_issue("picture-severe-crop", "warning", slide_id, [identifier],
                                     "Cover crops more than 45% of the image area; check the subject.",
                                     crop_fraction=round(cropped, 4), source_size=[iw, ih], box=list(box)))
        items.append(_Item(obj, box, _picture_box(box, info, fit) if kind == "image" else box, (z, index), info))

    items.sort(key=lambda item: item.layer)
    issues.extend(_parent_issues(slide_id, items))
    issues.extend(_reading_issues(slide, items))
    slide_background = _hex(slide.get("background", "#FFFFFF"))
    hidden_pairs = set()
    for item in items:
        obj = item.obj
        if obj.get("type") != "text" or _rotate(obj):
            continue
        plain = _plain_text(obj)
        if plain or obj.get("runs") or obj.get("paragraphs"):
            for top in items:
                if top.layer <= item.layer:
                    continue
                cover, _ = _solid_backdrop(top)
                if cover and _fits(item.box, cover):
                    issues.append(_issue("hidden-text", "hard", slide_id, [item.id, top.id],
                                         "An opaque object above this text fully covers its box.",
                                         text_box=list(item.box), covering_area=list(cover),
                                         text_z=item.layer[0], covering_z=top.layer[0]))
                    hidden_pairs.add(frozenset((item.id, top.id)))
        if not plain:
            continue
        style = _style(obj)
        estimate = _estimated_text_size(plain, style, item.box, canvas)
        if estimate:
            required_width, required_height, font_pt = estimate
            if required_height > item.box[3] * 1.15 or required_width > item.box[2] * 1.15:
                issues.append(_issue("text-fit-risk", "warning", slide_id, [item.id],
                                     "Estimated text area exceeds its box at the requested type size.",
                                     box=list(item.box), estimated_size=[round(required_width, 2), round(required_height, 2)],
                                     requested_font_pt=font_pt, measurement="unicode_glyph_estimate"))
            background, backdrop_id = _background_for(item, items, slide_background)
            foreground = _hex(style.get("color", "#000000"))
            large = font_pt >= 18 or font_pt >= 14 and style.get("bold") is True
            threshold = 3.0 if large else 4.5
            if foreground and background and (ratio := _contrast(foreground, background)) < threshold:
                issues.append(_issue("low-text-contrast", "warning", slide_id, [item.id],
                                     "Text has low contrast against its known solid local background.",
                                     foreground=foreground, background=background, background_object=backdrop_id,
                                     contrast_ratio=round(ratio, 4), threshold=threshold,
                                     measurement="relative_luminance_of_solid_colors"))

    content = [item for item in items if item.obj.get("type") in _CONTENT and not _rotate(item.obj)]
    for left, right in combinations(content, 2):
        if _is_intended(left, right) or frozenset((left.id, right.id)) in hidden_pairs:
            continue
        overlap = _intersection(left.footprint, right.footprint) / min(_area(left.footprint), _area(right.footprint))
        if overlap >= 0.12:
            issues.append(_issue("object-overlap", "warning", slide_id, [left.id, right.id],
                                 "Content boxes overlap without an explicit overlap relationship.",
                                 fraction_of_smaller=round(overlap, 4), first_box=list(left.footprint),
                                 second_box=list(right.footprint)))
    return issues


def _report(draft, root, image_cache):
    canvas = draft.get("canvas", {})
    canvas = _box((0, 0, canvas.get("width", 1600), canvas.get("height", 900))) if isinstance(canvas, dict) else None
    slides = draft.get("slides")
    if canvas is None or not isinstance(slides, list) or not slides:
        issues = [_issue("draft-layout-invalid", "hard", None, [], "A positive canvas and slide list are required.")]
    else:
        issues = []
        for slide in slides:
            if not isinstance(slide, dict) or not isinstance(slide.get("id"), str) or not slide["id"]:
                issues.append(_issue("slide-id-invalid", "hard", None, [], "A slide needs an ID."))
                continue
            issues.extend(_diagnose_slide(slide, canvas, root, image_cache))
    hard_count = sum(issue["severity"] == "hard" for issue in issues)
    return {"status": "issues" if issues else "ok", "hard_count": hard_count,
            "warning_count": len(issues) - hard_count, "issues": issues, "source": "draft_geometry"}


def diagnose_layout(draft, project_dir=None):
    """Report deterministic draft issues without touching the input or rendering."""
    root = Path(project_dir).resolve() if project_dir is not None else None
    return _report(draft, root, {})


def _candidates(draft, issue):
    slide = next(slide for slide in draft["slides"] if isinstance(slide, dict) and slide.get("id") == issue["slide_id"])
    objects = {obj["id"]: obj for obj in slide["objects"]
               if isinstance(obj, dict) and isinstance(obj.get("id"), str)}
    sizes = draft.get("canvas", {})
    canvas = (0, 0, sizes.get("width", 1600), sizes.get("height", 900))
    ids = issue["object_ids"]
    code = issue["code"]
    lock_lists = (draft.get("locked_ids"), slide.get("locked_ids"))
    locked = {value for values in lock_lists if isinstance(values, list) for value in values
              if isinstance(value, str)}

    def editable(obj):
        return obj["id"] not in locked and obj.get("locked") is not True

    def move(obj, box):
        original = obj["box"]
        change = sum(abs(a - b) for a, b in zip(original, box))
        if 0 < change <= max(canvas[2:]) * 0.08 and _fits(box, canvas):
            yield obj, "box", list(box), round(change, 4)

    if code == "hidden-text":
        text, occluder = (objects[id_] for id_ in ids)
        if editable(occluder) and (_role(occluder) in _BACKPLATES or text.get("parent_id") == occluder["id"]):
            layers = [obj.get("z", index) for index, obj in enumerate(slide["objects"]) if isinstance(obj, dict)]
            z = min(layer for layer in layers if _number(layer)) - 1
            yield occluder, "z", z, 0
    elif code in {"off-canvas", "text-fit-risk", "low-text-contrast"}:
        obj = objects[ids[0]]
        if not editable(obj) or _rotate(obj):
            return
        x, y, w, h = obj["box"]
        if code == "off-canvas" and w <= canvas[2] and h <= canvas[3]:
            yield from move(obj, (min(max(0, x), canvas[2] - w), min(max(0, y), canvas[3] - h), w, h))
        elif code == "text-fit-risk" and not obj["id"].endswith("-ai-label"):
            required_w, required_h = issue["evidence"]["estimated_size"]
            yield from move(obj, (x, y, max(w, required_w + 1) if required_w > w else w,
                                  max(h, required_h + 1) if required_h > h else h))
        elif code == "low-text-contrast" and obj.get("allow_recolor") is True:
            background = issue["evidence"]["background"]
            for value in ("#000000", "#FFFFFF"):
                if _contrast(value, background) >= issue["evidence"]["threshold"]:
                    yield obj, "style", {**_style(obj), "color": value}, 0
    elif code == "object-overlap":
        first, second = (objects[id_] for id_ in ids)
        # A one-pixel separation is enough; keep headline anchors and linked
        # pictures/labels stable. Rechecking the whole draft catches neighbors.
        for obj, footprint in ((second, issue["evidence"]["first_box"]),
                               (first, issue["evidence"]["second_box"])):
            if (obj.get("type") != "text" or not editable(obj) or _role(obj) in {"title", "subtitle"}
                    or obj["id"].endswith("-ai-label")
                    or obj.get("caption_for")
                    or any(other.get("parent_id") == obj["id"] for other in objects.values())):
                continue
            x, y, w, h = obj["box"]
            nx, ny, nw, nh = footprint
            for box in ((nx - w - 1, y, w, h), (nx + nw + 1, y, w, h),
                        (x, ny - h - 1, w, h), (x, ny + nh + 1, w, h)):
                yield from move(obj, box)


def repair_layout(draft, project_dir=None, *, max_repairs=6, strategy="ranked"):
    """Apply candidates resolving issues without adding any issue signature."""
    if strategy not in {"ranked", "first"}:
        raise ValueError("Repair strategy must be ranked or first.")
    if not isinstance(max_repairs, int) or isinstance(max_repairs, bool) or max_repairs < 0:
        raise ValueError("max_repairs must be a nonnegative integer.")
    root = Path(project_dir).resolve() if project_dir is not None else None
    image_cache = {}
    repaired = deepcopy(draft)
    before = current = _report(repaired, root, image_cache)
    accepted = []
    checked = regressions = 0
    for _ in range(max_repairs):
        previous = {issue_signature(issue): _issue_extent(issue) for issue in current["issues"]}
        choice = None
        for issue in sorted(current["issues"], key=lambda item: item["severity"] != "hard"):
            if checked >= _CANDIDATE_LIMIT:
                break
            if issue["code"] not in {"hidden-text", "off-canvas", "text-fit-risk", "low-text-contrast", "object-overlap"}:
                continue
            target = issue_signature(issue)
            for obj, field, value, movement in _candidates(repaired, issue):
                if checked >= _CANDIDATE_LIMIT:
                    break
                original = obj.get(field)
                existed = field in obj
                obj[field] = value
                checked += 1
                result = _report(repaired, root, image_cache)
                if existed:
                    obj[field] = original
                else:
                    del obj[field]
                signatures = {issue_signature(item): _issue_extent(item) for item in result["issues"]}
                if any(signature not in previous or extent > previous[signature] + _EPSILON
                       for signature, extent in signatures.items()):
                    regressions += 1
                    continue
                if target in signatures:
                    continue
                rank = (result["hard_count"], result["warning_count"], movement)
                if choice is None or rank < choice[0]:
                    choice = rank, obj, field, value, movement, result, issue, original
                if strategy == "first":
                    break
            if choice and strategy == "first":
                break
        if choice is None:
            break
        _, obj, field, value, movement, current, issue, original = choice
        obj[field] = value
        accepted.append({"slide_id": issue["slide_id"], "object_id": obj["id"], "issue": issue["code"],
                         "field": field, "before": original, "after": value, "geometry_delta_px": movement})
    return repaired, {"before": before, "after": current, "accepted": accepted, "strategy": strategy,
                      "max_repairs": max_repairs, "candidates_checked": checked, "regressions_rejected": regressions}
