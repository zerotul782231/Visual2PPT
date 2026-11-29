from __future__ import annotations

import copy
import re
from pathlib import Path

from .assets import AI_LABEL, MISSING_LABEL, asset_record
from .io import checked_id, file_hash, fingerprint, project_path, read_json, write_json


DEFAULT_CANVAS = {"width": 1600, "height": 900}
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
PRESENTATION_PREFERENCES = {
    "priority": ("quality_first", "balanced", "fidelity_first"),
    "change_scope": ("replicate_only", "preserve_layout", "within_slide", "restructure"),
    "animation": ("none", "explanatory", "broad"),
}
DEFAULT_KEYFRAME_COUNT = "auto"
DEFAULT_ASSET_POLICY = {
    "allow_source_crops": True,
    "allow_web_images": False,
    "allow_ai_images": False,
}


def is_replica_only(project: dict) -> bool:
    return project.get("presentation_preferences", {}).get("change_scope") == "replicate_only"


def resolve_presentation_preferences(preferences: dict) -> dict:
    allowed_keys = {*PRESENTATION_PREFERENCES, "keyframe_count"}
    if not isinstance(preferences, dict) or preferences.keys() - allowed_keys:
        raise ValueError("presentation_preferences must contain only priority, change_scope, animation or keyframe_count")
    for key, choices in PRESENTATION_PREFERENCES.items():
        if key in preferences and preferences[key] not in choices:
            raise ValueError(f"presentation_preferences.{key} must be one of {', '.join(choices)}")
    count = preferences.get("keyframe_count", DEFAULT_KEYFRAME_COUNT)
    if count != DEFAULT_KEYFRAME_COUNT and (type(count) is not int or not 3 <= count <= 8):
        raise ValueError('presentation_preferences.keyframe_count must be "auto" or an integer from 3 to 8')
    return {**preferences, "keyframe_count": count}


def resolve_asset_policy(policy: dict) -> dict:
    if not isinstance(policy, dict) or policy.keys() - DEFAULT_ASSET_POLICY.keys():
        raise ValueError("asset_policy must contain only allow_source_crops, allow_web_images or allow_ai_images")
    for key, value in policy.items():
        if type(value) is not bool:
            raise ValueError(f"asset_policy.{key} must be true or false")
    return {**DEFAULT_ASSET_POLICY, **policy}


def effective_asset_policy(project: dict) -> dict:
    policy = resolve_asset_policy(project.get("asset_policy", {}))
    if is_replica_only(project):
        policy["allow_ai_images"] = False
    return policy


def ai_images_allowed(sources: dict) -> bool:
    if not is_replica_only(sources) and not sources.get("keyframe_gate") and "asset_policy" not in sources:
        return True  # Preserve the prior behavior for ungated projects without a policy.
    return effective_asset_policy(sources)["allow_ai_images"]


def _presentation_settings(request: dict, previous: dict) -> dict:
    settings = {key: request.get(key, previous.get(key))
                for key in ("presentation_preferences", "keyframe_gate", "asset_policy")
                if key in request or key in previous}
    if type(settings.get("keyframe_gate", False)) is not bool:
        raise ValueError("keyframe_gate must be true or false")
    concrete = {item["kind"] for item in request.get("sources", []) if isinstance(item, dict)
                and item.get("role") == "reference" and item.get("kind") in ("image", "video")}
    preferences = settings.get("presentation_preferences", {})
    saved_preferences = previous.get("presentation_preferences", {})
    if isinstance(saved_preferences, dict) and saved_preferences.get("change_scope") and isinstance(preferences, dict):
        preferences = {**saved_preferences, **preferences}
    preferences = resolve_presentation_preferences(preferences)
    empty_intake = (previous.get("status") == "needs_input" and not previous.get("sources")
                    and not previous.get("source_history"))
    first_concrete = bool(concrete) and (not previous or empty_intake)
    if first_concrete:
        preferences.setdefault("change_scope", "replicate_only")
    replica = preferences.get("change_scope") == "replicate_only"
    if replica or first_concrete:
        preferences.setdefault("priority", "fidelity_first")
        preferences.setdefault("animation", "none")
    if "video" in concrete:
        if replica and request.get("keyframe_gate") is False:
            raise ValueError("A replicate_only video requires keyframe_gate approval")
        if replica or (first_concrete and "keyframe_gate" not in settings):
            settings["keyframe_gate"] = True
    elif replica and concrete == {"image"} and "keyframe_gate" not in request:
        settings.pop("keyframe_gate", None)
    if replica or settings.get("keyframe_gate") or "presentation_preferences" in settings:
        settings["presentation_preferences"] = preferences
    if replica or settings.get("keyframe_gate") or "asset_policy" in settings:
        settings["asset_policy"] = resolve_asset_policy(settings.get("asset_policy", {}))
    return settings


def prepare_sources(root: Path, request: dict, input_dir: Path, *, refresh: bool = False) -> dict:
    from .sources import PAPER_PIPELINE, SOURCE_PIPELINE_VERSION, _is_remote, ingest_source

    if request.get("schema_version") != 1:
        raise ValueError("Request schema_version must be 1")
    report_path = root / "checkpoints" / "01-sources.json"
    previous = read_json(report_path) if report_path.is_file() else {}
    settings = _presentation_settings(request, previous)
    replica = is_replica_only(settings)
    items = request.get("sources", [])
    identifiers = set()
    roles = set()
    normalized = []
    for item in items:
        source = dict(item)
        if replica and source.get("role") == "content":
            continue
        source_id = checked_id(source["id"])
        if source_id in identifiers:
            raise ValueError(f"Duplicate source ID: {source_id}")
        identifiers.add(source_id)
        role, kind = source["role"], source["kind"]
        if role not in {"content", "reference"}:
            raise ValueError(f"Set an explicit content or reference role for {source_id}")
        if kind not in {"text", "image", "paper", "video", "style"}:
            raise ValueError(f"Unsupported source kind: {kind}")
        if kind in {"video", "style"} and role != "reference":
            raise ValueError(f"{kind} is a visual reference in the current release")
        if kind == "paper" and role != "content":
            raise ValueError("A paper is a content source in the current release")
        value = source["value"]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Source {source_id} needs a value")
        local = kind == "image" or source.get("file") or (
            kind in {"paper", "video"} and not _is_remote(value)
        )
        if local:
            source["value"] = str((input_dir / value).resolve())
        normalized.append(source)
        roles.add(role)
    history = {key: list(versions) for key, versions in previous.get("source_history", {}).items()}
    _remember_versions(history, source_versions(previous))
    required = {"reference"} if replica else {"content", "reference"}
    missing = sorted(required - roles)
    if replica and not missing and all(source["kind"] not in {"image", "video"} for source in normalized):
        raise ValueError("replicate_only requires a concrete image or video reference")
    sample_ready_for_intake = settings.get("keyframe_gate") and "reference" in roles
    if sample_ready_for_intake and all(source["kind"] != "video" for source in normalized):
        raise ValueError("keyframe_gate requires a video reference")
    if missing and not sample_ready_for_intake:
        result = {"schema_version": 1, "status": "needs_input", "missing_roles": missing,
                  "sources": [], "source_history": history, **settings}
        write_json(report_path, result)
        return result
    cached = {record["id"]: record for record in previous.get("sources", [])} if not refresh else {}
    evidence = []
    for source in normalized:
        if "local_sha256" in source:
            source.pop("local_sha256")
        kind = source["kind"]
        if kind == "image" or source.get("file") or (kind in {"paper", "video"} and not _is_remote(source["value"])):
            path = Path(source["value"])
            source["local_sha256"] = file_hash(path) if path.is_file() else None
        preparation = {"pipeline": SOURCE_PIPELINE_VERSION, "request": source}
        if kind == "paper":
            preparation["paper_pipeline"] = PAPER_PIPELINE
        identity = fingerprint(preparation)
        old = cached.get(source["id"], {})
        if not refresh and old.get("fingerprint") == identity and old.get("status") == "ready" and _assets_intact(root, old):
            evidence.append(old)
            continue
        record = ingest_source(source, root, refresh=refresh)
        record["fingerprint"] = identity
        if record["status"] == "ready":
            if not _assets_intact(root, record):
                raise ValueError(f"Published source artifacts failed integrity checks: {source['id']}")
            record["version"] = _source_version(record)
        evidence.append(record)
    result = {
        "schema_version": 1,
        "status": "ready" if not missing and all(record["status"] == "ready" for record in evidence) else "needs_input",
        "sources": evidence,
        "source_history": history,
        **settings,
    }
    if missing:
        result["missing_roles"] = missing
    count = settings.get("presentation_preferences", {}).get("keyframe_count", DEFAULT_KEYFRAME_COUNT)
    if settings.get("keyframe_gate") and type(count) is int:
        available = sum(len(record.get("frames", [])) for record in evidence
                        if record["role"] == "reference" and record["status"] == "ready")
        result["keyframe_candidates"] = {"available": available, "required": count,
                                         "status": "ready" if available >= count else "insufficient"}
    result["source_versions"] = source_versions(result)
    _remember_versions(history, result["source_versions"])
    write_json(report_path, result)
    return result


def _assets_intact(root: Path, source: dict) -> bool:
    for artifact in source.get("artifacts", []):
        path = project_path(root, artifact["path"])
        expected = artifact.get("sha256")
        if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
            return False
        if not path.is_file() or file_hash(path) != expected:
            return False
    return True


def _source_version(source: dict) -> str:
    """Identify source bytes and semantic evidence across packaging and path moves."""
    origin = source["origin"]
    artifacts = [*source.get("artifacts", []), *source.get("deferred_artifacts", [])]
    hashes = {item["path"]: item["sha256"] for item in artifacts}
    return fingerprint({
        "source": {key: source[key] for key in ("id", "role", "kind")},
        "origin": {key: origin[key] for key in ("kind", "url", "pdf_url", "sha256", "pdf_pipeline") if key in origin},
        "artifacts": sorted((item["kind"], item["sha256"]) for item in artifacts
                            if item["kind"] != "paper_page_preview"),
        "evidence": [
            {**{key: item[key] for key in ("id", "kind", "locator", "text") if key in item},
             **({"recorded_asset_sha256": hashes.get(item.get("path"))} if item["kind"] == "image" else {})}
            for item in source.get("evidence", [])
        ],
        "frames": [
            {**{key: item[key] for key in ("id", "timestamp_seconds", "requested_seconds", "timestamp_kind") if key in item},
             "recorded_frame_sha256": hashes.get(item.get("path"))}
            for item in source.get("frames", [])
        ],
    })


def source_versions(sources: dict) -> dict[str, str]:
    versions = {}
    for source in sources.get("sources", []):
        if source["status"] != "ready":
            continue
        identifier = source["id"]
        if identifier in versions:
            raise ValueError(f"Duplicate source checkpoint ID: {identifier}")
        digest = _source_version(source)
        if source.get("version", digest) != digest:
            raise ValueError(f"Source checkpoint version hash changed: {identifier}")
        versions[identifier] = digest
    return versions


def _remember_versions(history: dict, versions: dict) -> None:
    for identifier, digest in versions.items():
        known = history.setdefault(identifier, [])
        if digest not in known:
            known.append(digest)


def load_ready_sources(root: Path, *, version: str | None = None, reference_only: bool = False) -> dict:
    if version is None:
        path = root / "checkpoints" / "01-sources.json"
    elif re.fullmatch(r"v[0-9]{3,}", version):
        path = root / "versions" / version / "sources.json"
    else:
        raise ValueError("Source release must match vNNN")
    if not path.is_file():
        raise ValueError("Prepare source and reference inputs or select a valid source release")
    sources = read_json(path)
    if not reference_only and sources.get("status") != "ready":
        raise ValueError("Source or reference input still needs a decision")
    records = sources["sources"]
    if reference_only:
        records = [record for record in records if record["role"] == "reference"]
        if not records or any(record["status"] != "ready" for record in records):
            raise ValueError("Visual references are not ready for a keyframe sample")
    versions = source_versions(sources)
    if sources.get("source_versions", versions) != versions:
        raise ValueError("Prepared source version index changed")
    damaged = [record["id"] for record in records if not _assets_intact(root, record)]
    if damaged:
        raise ValueError(f"Source artifacts changed or disappeared: {', '.join(damaged)}. Reprepare or restore the pinned artifacts.")
    return sources


def bind_draft_sources(draft: dict, sources: dict, *, reviewed: bool = False) -> dict:
    """Pin a new draft, or explicitly adopt changed sources after reviewing it."""
    versions = source_versions(sources)
    style = draft.get("style")
    references = style.get("source_ids") if isinstance(style, dict) else None
    if not isinstance(references, list) or not references or any(not isinstance(identifier, str) for identifier in references):
        raise ValueError("Draft style.source_ids must list its reference sources")
    needed = set(references)
    # Even non-cited prose may have been authored from any content source.
    needed.update(source["id"] for source in sources["sources"] if source["role"] == "content")
    if needed - versions.keys():
        raise ValueError("Source binding requires all selected content and reference sources to be ready")
    current = {identifier: versions[identifier] for identifier in sorted(needed)}
    before = draft.get("source_versions")
    if before is not None and (not isinstance(before, dict) or any(
        not isinstance(value, str) or not _SHA256.fullmatch(value) for value in before.values()
    )):
        raise ValueError("Draft source_versions must map source IDs to SHA-256 hashes")
    if before is None:
        # An unbound first draft can adopt a single unambiguous version. Honor an
        # explicit older release when its saved source history was unambiguous.
        historical = sources.get("source_history", {})
        ambiguous = [identifier for identifier in current
                     if len(set(historical.get(identifier, [])) | {current[identifier]}) > 1]
        if ambiguous and not reviewed:
            raise ValueError(f"Unbound draft has changed sources: {', '.join(ambiguous)}. Review and bind sources explicitly.")
    elif before != current and not reviewed:
        affected = sorted(key for key in before.keys() | current.keys() if before.get(key) != current.get(key))
        raise ValueError(f"Draft source versions changed: {', '.join(affected)}. Use the pinned release or review and rebind explicitly.")
    return {**draft, "source_versions": current}


def compile_draft(root: Path, draft: dict, sources: dict) -> tuple[dict, list[dict]]:
    if draft.get("schema_version") != 1 or not draft.get("slides"):
        raise ValueError("Draft requires schema_version 1 and at least one slide")
    style = draft.get("style")
    if not isinstance(style, dict) or not style.get("description"):
        raise ValueError("Draft needs a style description derived from a confirmed reference")
    draft = copy.deepcopy(bind_draft_sources(draft, sources))
    replica = is_replica_only(sources)
    allow_generated = ai_images_allowed(sources)
    style = draft["style"]
    draft.setdefault("canvas", DEFAULT_CANVAS)
    evidence = {}
    style_ids = set()
    style_frames = {}
    for source in sources["sources"]:
        for item in source.get("evidence", []):
            if source["role"] == "content" or (replica and source["kind"] in {"image", "video"}
                                               and source["id"] in style["source_ids"]):
                evidence[item["id"]] = (source, item)
        if source["role"] == "reference":
            style_ids.add(source["id"])
            if source["id"] in style.get("source_ids", []):
                style_frames.update({frame["id"]: frame for frame in source.get("frames", [])})
    if not style.get("source_ids") or not set(style["source_ids"]).issubset(style_ids):
        raise ValueError("Draft style.source_ids must identify prepared visual references")
    if "frame_ids" in style:
        if "reference_frames" in style:
            raise ValueError("Use only style.reference_frames, without legacy style.frame_ids")
        frame_ids = style.pop("frame_ids")
        if not isinstance(frame_ids, list) or any(not isinstance(identifier, str) for identifier in frame_ids):
            raise ValueError("Legacy style.frame_ids must list frame identifiers")
        style["reference_frames"] = [{"id": identifier,
                                     "timestamp_seconds": style_frames.get(identifier, {}).get("timestamp_seconds")}
                                    for identifier in frame_ids]
    reference_frames = style.get("reference_frames", [])
    if not isinstance(reference_frames, list):
        raise ValueError("style.reference_frames must be a list")
    for frame in reference_frames:
        identifier = frame.get("id") if isinstance(frame, dict) else None
        original = style_frames.get(identifier) if isinstance(identifier, str) else None
        if not original or isinstance(frame.get("timestamp_seconds"), bool) or frame.get("timestamp_seconds") != original["timestamp_seconds"]:
            raise ValueError(f"Style frame does not match the source checkpoint: {identifier!r}")
    object_ids = set()
    slide_ids = set()
    assets = []
    for slide in draft["slides"]:
        slide_id = checked_id(slide["id"])
        if slide_id in slide_ids:
            raise ValueError(f"Duplicate slide ID: {slide_id}")
        slide_ids.add(slide_id)
        citations = {}
        output_objects = []
        for obj in slide["objects"]:
            _claim_id(object_ids, obj["id"])
            refs = obj.get("evidence", [])
            if obj.get("type") == "chart" and not refs:
                raise ValueError(f"Chart {obj['id']} requires verifiable evidence")
            if obj.get("type") == "image" and obj.get("slot", {}).get("kind") == "source" and not refs:
                raise ValueError(f"Source image {obj['id']} requires a content evidence ID")
            for evidence_id in refs:
                if evidence_id not in evidence:
                    raise ValueError(f"Unknown content evidence: {evidence_id}")
                citations[evidence_id] = _readable_locator(evidence[evidence_id][1]["locator"])
            if obj.get("type") == "image":
                slot_kind = obj.get("slot", {}).get("kind")
                if replica and slot_kind == "illustration":
                    raise ValueError(f"Replica image {obj['id']} must be reconstructed or retained from the reference")
                if slot_kind == "source":
                    from .sources import verify_source_image

                    verify_source_image(root, obj, evidence)
                image, label, record = _compile_image(root, obj, allow_generated=allow_generated)
                assets.append(record)
                output_objects.append(image)
                if label:
                    _claim_id(object_ids, label["id"])
                    output_objects.append(label)
            else:
                output_objects.append(obj)
        slide["objects"] = output_objects
        if citations:
            note = "\n".join(f"{key} {value}" for key, value in citations.items())
            slide["notes"] = "\n\n".join(part for part in (slide.get("notes", ""), "来源\n" + note) if part)
    return draft, assets


def _readable_locator(locator: dict) -> str:
    return " · ".join(f"{key} {value}" for key, value in locator.items() if not key.endswith("_pt"))


def _claim_id(ids: set[str], value: str) -> None:
    checked_id(value)
    if value in ids:
        raise ValueError(f"Duplicate object ID: {value}")
    ids.add(value)


def _compile_image(root: Path, obj: dict, *, allow_generated: bool) -> tuple[dict, dict | None, dict]:
    slot = obj.get("slot", {})
    kind = slot.get("kind", "user")
    if kind in {"user", "source"}:
        if not obj.get("path"):
            raise ValueError(f"Image {obj['id']} requires a file or illustration slot")
        path = project_path(root, obj["path"])
        if not path.is_file():
            raise ValueError(f"Image file missing for {obj['id']}: {obj['path']}")
        record = {
            "object_id": obj["id"], "status": kind, "path": obj["path"],
            "sha256": file_hash(path), "evidence": obj.get("evidence", []),
        }
        return obj, None, record
    if kind != "illustration" or obj.get("path"):
        raise ValueError(f"Illustration {obj['id']} must be tied to a prompt and a generation record")
    if not slot.get("prompt"):
        raise ValueError(f"Illustration {obj['id']} requires a prompt")
    record = asset_record(root, obj["id"], slot) if allow_generated else None
    record = record or {"object_id": obj["id"], "status": "missing"}
    generated = record["status"] == "generated"
    record["label_id"] = obj["id"] + "-ai-label"
    label_box = obj.get("label_box")
    if label_box is None:
        x, y, width, height = obj["box"]
        if height < 56 or width < 168:
            raise ValueError(f"Picture slot {obj['id']} needs an explicit label_box")
        label_box = [x, y + height - 32, width, 32]
        obj["box"] = [x, y, width, height - 34]
    label = {
        "id": record["label_id"], "type": "text", "box": label_box,
        "text": AI_LABEL if generated else MISSING_LABEL,
        "style": {"font_size": 11, "color": "#604900", "bold": True, "valign": "center"},
    }
    if "z" in obj:
        label["z"] = obj["z"] + 0.01
    if generated:
        obj["path"] = record["path"]
        obj.setdefault("alt", AI_LABEL)
    else:
        obj.update(type="shape", kind="roundRect", style={
            "fill": "#F5F3EC", "stroke": "#B9AC88", "stroke_width": 1, "dash": "dash",
        })
    return obj, label, record
