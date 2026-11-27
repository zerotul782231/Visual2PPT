from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from pathlib import Path

from .io import file_hash, read_json, write_json


SCORE_DIMENSIONS = ("content_coherence", "reference_style", "readability")
NUMBER = re.compile(r"[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+\-]?\d+)?%?")


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).replace("−", "-").split())


def validate_style_anchors(design: dict) -> None:
    style = design["style"]
    anchors = style.get("anchors")
    if anchors is None:
        return
    if not isinstance(anchors, list) or not anchors:
        raise ValueError("style.anchors must contain reference observations")
    reference_ids = set(style.get("source_ids", []))
    objects = {slide["id"]: {obj["id"] for obj in slide["objects"]} for slide in design["slides"]}
    allowed = {"palette", "typography", "grid", "component", "reading_order"}
    for entry in anchors:
        if entry.get("source_id") not in reference_ids or entry.get("trait") not in allowed:
            raise ValueError("Style anchor must identify a reference and a known visual trait")
        if not isinstance(entry.get("observation"), str) or not entry["observation"].strip():
            raise ValueError("Style anchor must describe what is visible in its source")
        targets = entry.get("applied_to")
        if not isinstance(targets, list) or not targets:
            raise ValueError("Style anchor needs at least one applied slide target")
        for target in targets:
            slide = target.get("slide_id")
            object_id = target.get("object_id")
            if slide not in objects or (object_id is not None and object_id not in objects[slide]):
                raise ValueError("Style anchor points to an unknown slide or object")


def validate_chart_sources(design: dict, sources: dict) -> None:
    evidence = {
        entry["id"]: entry.get("text", "")
        for source in sources["sources"] if source["role"] == "content"
        for entry in source.get("evidence", [])
    }
    for slide in design["slides"]:
        for obj in slide["objects"]:
            if obj["type"] != "chart":
                continue
            binding = obj.get("data_evidence")
            if binding is None and design.get("quality_profile") != "research":
                continue
            _validate_chart(obj, binding, evidence)


def _validate_chart(obj: dict, binding: dict, evidence: dict[str, str]) -> None:
    chart_id = obj["id"]
    if not isinstance(binding, dict) or not isinstance(binding.get("unit"), str) or not binding["unit"].strip():
        raise ValueError(f"Research chart {chart_id} needs a data_evidence unit")
    data = obj["data"]
    categories = data["categories"]
    actual = data["series"]
    cited = binding.get("series", [])
    if not isinstance(cited, list) or len(cited) != len(actual):
        raise ValueError(f"Chart {chart_id} needs one source series for each native series")
    cited_ids = set(obj.get("evidence", []))
    for series, receipt in zip(actual, cited):
        values, points = series["values"], receipt.get("points", [])
        if (series["name"] != receipt.get("name") or len(values) != len(categories)
                or not isinstance(points, list) or len(points) != len(categories)):
            raise ValueError(f"Chart {chart_id} source series does not match data order or length")
        for category, value, point in zip(categories, values, points):
            eid, quote, token = point.get("evidence_id"), point.get("quote"), point.get("value_token")
            if (point.get("category") != category or eid not in cited_ids
                    or not isinstance(quote, str) or not isinstance(token, str)):
                raise ValueError(f"Chart {chart_id} lacks a traceable value for {category}")
            quote, token = _normalize(quote), _normalize(token)
            if not quote or quote not in _normalize(evidence.get(eid, "")) or not NUMBER.fullmatch(token):
                raise ValueError(f"Chart {chart_id} source quote or value token cannot be verified for {category}")
            matches = [match.group() for match in NUMBER.finditer(quote)]
            numeric = Decimal(str(value)) if type(value) in {int, float} else None
            if (token not in matches or numeric is None or not numeric.is_finite()
                    or Decimal(token.replace(",", "").removesuffix("%")) != numeric):
                raise ValueError(f"Chart {chart_id} plotted value differs from its source token for {category}")


def recorded_preview_hashes(folder: Path, info: dict) -> list[str]:
    evidence = read_json(folder / "wps.json")
    count = info["slide_count"]
    if (evidence.get("application") != "WPS" or evidence.get("input_deck_sha256") != info["deck_sha256"]
            or evidence.get("rendered_slides") != count or not isinstance(evidence.get("pages"), list)
            or len(evidence["pages"]) != count):
        raise ValueError("WPS checkpoint needs an exact deck hash and ordered preview manifest")
    hashes = []
    for index, item in enumerate(evidence["pages"], 1):
        name = f"slide-{index:03}.png"
        if item.get("slide_index") != index or item.get("file") != name:
            raise ValueError("WPS checkpoint page order differs from its manifest")
        path = folder / "preview" / name
        if not path.is_file() or item.get("sha256") != file_hash(path):
            raise ValueError(f"WPS preview no longer matches its checkpoint: {name}")
        hashes.append(item["sha256"])
    return hashes


def record_review(folder: Path, report: dict) -> dict:
    info = read_json(folder / "release.json")
    if info.get("status") != "wps_rendered":
        raise ValueError("Record complete WPS previews before recording independent review")
    if report.get("schema_version") != 1 or not (report.get("reviewer") or "").strip():
        raise ValueError("Supply a schema-version-1 WPS review and a reviewer label")
    if (report.get("input_deck_sha256") != info["deck_sha256"]
            or file_hash(folder / info["deck"]) != info["deck_sha256"]):
        raise ValueError("Review must identify the exact published PPTX")
    count = info["slide_count"]
    hashes = recorded_preview_hashes(folder, info)
    if report.get("preview_sha256") != hashes:
        raise ValueError("Review requires the hashes of all WPS previews in slide order")
    scores = report.get("scores", {})
    if set(scores) != set(SCORE_DIMENSIONS):
        raise ValueError("Review scores must include content_coherence, reference_style and readability")
    for name, item in scores.items():
        score = item.get("score")
        observations = item.get("observations")
        if type(score) is not int or not 0 <= score <= 4 or not isinstance(observations, list) or not observations:
            raise ValueError(f"{name} needs a 0–4 score and observations")
        for observation in observations:
            _check_observation(observation, count)
    issues = report.get("issues", [])
    if not isinstance(issues, list):
        raise ValueError("Review issues must be a list")
    for issue in issues:
        if issue.get("severity") not in {"warning", "hard"} or not (issue.get("rule") or "").strip():
            raise ValueError("Review issue needs a rule ID and severity")
        _check_observation(issue, count, require_page=True)
    needs_changes = any(item["score"] < 3 for item in scores.values()) or any(
        issue["severity"] == "hard" for issue in issues
    )
    state = "requires_changes" if needs_changes else "passed"
    record = {**report, "status": state}
    stored = folder / "review.json"
    if stored.exists() and read_json(stored) != record:
        raise ValueError("A different review is already recorded for this release")
    write_json(stored, record)
    info["review"] = {"status": state, "report": "review.json", "sha256": file_hash(stored)}
    write_json(folder / "release.json", info)
    return info["review"]


def _check_observation(item: dict, count: int, *, require_page: bool = False) -> None:
    index = item.get("slide_index")
    if (index is None and require_page) or (index is not None and (type(index) is not int or not 1 <= index <= count)):
        raise ValueError("Review evidence points outside the rendered presentation")
    if not isinstance(item.get("detail"), str) or not item["detail"].strip():
        raise ValueError("Review evidence must describe what was observed")
