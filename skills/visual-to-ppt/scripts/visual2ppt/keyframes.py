from __future__ import annotations

import re
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image

from .io import checked_id, file_hash, fingerprint, project_path, read_json, write_json
from .project import (
    DEFAULT_ASSET_POLICY, DEFAULT_KEYFRAME_COUNT, effective_asset_policy, is_replica_only,
    load_ready_sources, resolve_presentation_preferences,
)
from .revision import snapshot_deck


_SAMPLE_ID = re.compile(r"kf-[a-f0-9]{64}\Z")
_NATIVE_OBJECTS = {"text", "shape", "connector", "equation", "chart", "table"}
_ASSET_POLICY_BY_ORIGIN = {
    "user": None,
    "source_crop": "allow_source_crops",
    "web_image": "allow_web_images",
    "ai_image": "allow_ai_images",
}


def manifest_frame_ids(manifest: dict) -> list[str]:
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise ValueError("Keyframe sample manifest requires schema_version 1")
    values = manifest.get("frame_ids")
    if not isinstance(values, list) or not values:
        raise ValueError("Keyframe sample manifest requires frame_ids in slide order")
    frame_ids = [checked_id(value) for value in values]
    if len(frame_ids) != len(set(frame_ids)):
        raise ValueError("Keyframe sample frame_ids must be unique")
    return frame_ids


def _reference_context(sources: dict) -> dict:
    if not sources.get("keyframe_gate"):
        raise ValueError("Enable keyframe_gate in the project intake request")
    references = [record for record in sources["sources"] if record["role"] == "reference"]
    preferences = resolve_presentation_preferences(sources.get("presentation_preferences", {}))
    if preferences["keyframe_count"] == DEFAULT_KEYFRAME_COUNT:
        del preferences["keyframe_count"]
    policy = effective_asset_policy(sources)
    context = {
        "reference_versions": {record["id"]: sources["source_versions"][record["id"]] for record in references},
        "presentation_preferences": preferences,
    }
    # Default-equivalent choices retain the existing sample identity and approval.
    if policy != DEFAULT_ASSET_POLICY:
        context["asset_policy"] = policy
    return context


def _selected_frames(sources: dict) -> dict:
    frames = {}
    for reference in sources["sources"]:
        if reference["role"] != "reference":
            continue
        artifacts = {artifact["path"]: artifact["sha256"] for artifact in reference["artifacts"]}
        for frame in reference.get("frames", []):
            frames[frame["id"]] = {
                "frame_id": frame["id"], "source_id": reference["id"],
                "timestamp_seconds": frame["timestamp_seconds"],
                "requested_seconds": frame["requested_seconds"],
                "frame_path": frame["path"], "frame_sha256": artifacts[frame["path"]],
            }
    return frames


def _sample_folder(root: Path, sample_id: str) -> Path:
    if not isinstance(sample_id, str) or not _SAMPLE_ID.fullmatch(sample_id):
        raise ValueError("Use the exact sample ID returned by register-keyframe-sample")
    return project_path(root, f"keyframe-samples/{sample_id}")


def _sample_record(root: Path, sample_id: str) -> tuple[Path, dict]:
    folder = _sample_folder(root, sample_id)
    if not (folder / "sample.json").is_file():
        raise ValueError("Unknown keyframe sample. Register its PPTX and previews first")
    record = read_json(folder / "sample.json")
    if record["schema_version"] != 1 or sample_id != f"kf-{fingerprint(record)}":
        raise ValueError("The registered keyframe sample manifest changed")
    if file_hash(folder / "sample.pptx") != record["deck_sha256"]:
        raise ValueError("The registered keyframe PPTX changed. Register its edited copy as a new sample")
    for page in record["pages"]:
        preview = folder / "preview" / f"slide-{page['slide_index']:03}.png"
        if file_hash(preview) != page["preview_sha256"]:
            raise ValueError(f"The registered keyframe preview changed on slide {page['slide_index']}")
    return folder, record


def _assert_active_context(sources: dict, sample: dict) -> None:
    if _reference_context(sources) != sample["context"]:
        raise ValueError("Visual references or presentation preferences changed, including the asset policy. Register and approve a new keyframe sample")


def _approval_record(sample_id: str, deck_sha256: str) -> dict:
    return {"schema_version": 1, "sample_id": sample_id, "deck_sha256": deck_sha256}


def _is_approved(folder: Path, sample_id: str, deck_sha256: str) -> bool:
    path = folder / "approval.json"
    return path.is_file() and read_json(path) == _approval_record(sample_id, deck_sha256)


def _asset_provenance(slides: list[dict], rows: list, policy: dict) -> dict:
    if not isinstance(rows, list):
        raise ValueError("asset_origins must be a list of picture provenance declarations")
    pictures = {}
    for slide in slides:
        for obj in slide["objects"]:
            if obj["type"] == "image":
                pictures.setdefault((slide["index"], obj["id"]), []).append(obj)
    declared = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each asset origin must specify slide_index, object_id, origin and locator")
        index, name = row.get("slide_index"), row.get("object_id")
        origin, locator = row.get("origin"), row.get("locator")
        if (type(index) is not int or index < 1 or not isinstance(name, str) or not name.strip()
                or not isinstance(locator, str) or not locator.strip()
                or not isinstance(origin, str) or origin not in _ASSET_POLICY_BY_ORIGIN):
            raise ValueError("Each asset origin must specify a slide_index, picture object_id, supported origin and locator")
        key = (index, name)
        matches = pictures.get(key, [])
        if len(matches) != 1 or not matches[0].get("image_sha256"):
            raise ValueError(f"Declared asset on slide {index} must identify one embedded picture: {name}")
        if key in declared:
            raise ValueError(f"Duplicate asset declaration on slide {index}: {name}")
        switch = _ASSET_POLICY_BY_ORIGIN[origin]
        if switch and not policy[switch]:
            raise ValueError(f"Declared {origin} on slide {index} is disabled by asset_policy.{switch}: {name}")
        declared[key] = {"slide_index": index, "object_id": name, "origin": origin, "locator": locator.strip(),
                         "image_sha256": matches[0]["image_sha256"]}
    return {"asset_origins": [declared[key] for key in sorted(declared)],
            "undeclared_picture_count": sum(map(len, pictures.values())) - len(declared)}


def _publish_sample(root: Path, pending: Path, destination: Path) -> None:
    # Windows file scanners can briefly hold freshly created media open.
    for attempt in range(5):
        try:
            pending.rename(destination)
            return
        except OSError as error:
            if destination.is_dir():
                _sample_record(root, destination.name)
                return
            if attempt == 4 or getattr(error, "winerror", None) not in {5, 32, 33}:
                raise
            time.sleep(0.05 * (attempt + 1))


def register_sample(root: Path, deck: Path, frame_ids: list[str], preview_pages: list[Path],
                    *, asset_origins: list | None = None) -> dict:
    sources = load_ready_sources(root, reference_only=True)
    context = _reference_context(sources)
    frames = _selected_frames(sources)
    count = context["presentation_preferences"].get("keyframe_count")
    if count is not None:
        if len(frames) < count:
            raise ValueError(f"Fixed keyframe count is {count}, but only {len(frames)} are prepared. Increase candidate max_frames or supply additional timestamps")
        if len(frame_ids) != count:
            raise ValueError(f"Fixed keyframe count is {count}; register exactly {count} sample slides")
    if not frame_ids or len(frame_ids) != len(preview_pages) or len(set(frame_ids)) != len(frame_ids):
        raise ValueError("Register one unique frame ID and one preview per sample slide")
    for frame_id in frame_ids:
        if frame_id not in frames:
            raise ValueError(f"Keyframe sample references an unprepared video frame: {frame_id}")
    if deck.suffix.lower() != ".pptx":
        raise ValueError("Keyframe sample must be an editable .pptx")
    versions = project_path(root, "keyframe-samples")
    versions.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sample-", dir=versions) as scratch:
        pending = Path(scratch) / "version"
        preview_dir = pending / "preview"
        preview_dir.mkdir(parents=True)
        local_deck = pending / "sample.pptx"
        shutil.copyfile(deck, local_deck)
        slides = snapshot_deck(local_deck)["slides"]
        if len(slides) != len(frame_ids):
            raise ValueError("The PPTX slide count must match the ordered frame IDs")
        pages = []
        for slide, frame_id, image in zip(slides, frame_ids, preview_pages):
            index = slide["index"]
            if not any(obj["type"] in _NATIVE_OBJECTS for obj in slide["objects"]):
                raise ValueError(f"Keyframe sample slide {index} needs independently editable objects")
            preview = preview_dir / f"slide-{index:03}.png"
            shutil.copyfile(image, preview)
            with Image.open(preview) as actual:
                if actual.format != "PNG":
                    raise ValueError(f"Keyframe preview is not a PNG: {image.name}")
                actual.verify()
            pages.append({**frames[frame_id], "slide_index": index, "slide_id": slide["id"],
                          "preview_sha256": file_hash(preview)})
        sample = {"schema_version": 1, "deck_sha256": file_hash(local_deck), "context": context,
                  "pages": pages}
        if asset_origins is not None:
            policy = effective_asset_policy(sources)
            sample.update(_asset_provenance(slides, asset_origins, policy))
        sample_id = f"kf-{fingerprint(sample)}"
        destination = _sample_folder(root, sample_id)
        write_json(pending / "sample.json", sample)
        _publish_sample(root, pending, destination)
    status = "approved" if _is_approved(destination, sample_id, sample["deck_sha256"]) else "awaiting_approval"
    return {"status": status, "sample_id": sample_id, **sample,
            "path": destination.relative_to(root.resolve()).as_posix()}


def approve_sample(root: Path, sample_id: str, deck_sha256: str) -> dict:
    folder, sample = _sample_record(root, sample_id)
    if deck_sha256 != sample["deck_sha256"]:
        raise ValueError("Approval must specify the registered sample PPTX's exact SHA-256")
    _assert_active_context(load_ready_sources(root, reference_only=True), sample)
    approval = _approval_record(sample_id, deck_sha256)
    write_json(folder / "approval.json", approval)
    return {"status": "approved", **approval}


def start_adaptation(root: Path, sample_id: str) -> dict:
    folder, sample = _sample_record(root, sample_id)
    if not _is_approved(folder, sample_id, sample["deck_sha256"]):
        raise ValueError("Approve the exact keyframe sample before starting the full deck")
    sources = load_ready_sources(root)
    _assert_active_context(sources, sample)
    receipt = {"schema_version": 1, "sample_id": sample_id, "deck_sha256": sample["deck_sha256"],
               "keyframe_gate": True,
               "presentation_preferences": resolve_presentation_preferences(sources.get("presentation_preferences", {})),
               "asset_policy": effective_asset_policy(sources),
               "source_versions": sources["source_versions"],
               "sample_path": (folder / "sample.pptx").relative_to(root.resolve()).as_posix()}
    identifier = f"adapt-{fingerprint(receipt)}"
    path = project_path(root, f"keyframe-adaptations/{identifier}.json")
    write_json(path, receipt)
    status = "ready_for_replication" if is_replica_only(sources) else "ready_for_adaptation"
    return {"status": status, "adaptation_id": identifier, **receipt,
            "receipt_path": path.relative_to(root.resolve()).as_posix()}
