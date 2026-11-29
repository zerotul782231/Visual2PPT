from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from zipfile import BadZipFile

from .assets import generate_asset
from .handoff import make_handoff, verify_handoff
from .io import file_hash, project_path, read_json, write_json
from .project import ai_images_allowed, compile_draft, is_replica_only, load_ready_sources, prepare_sources


def release(root: Path, version: str | None = None) -> Path:
    versions = root / "versions"
    if version is None:
        choices = sorted((path for path in versions.glob("v[0-9]*") if re.fullmatch(r"v\d{3,}", path.name)),
                         key=lambda path: int(path.name[1:]))
        if not choices:
            raise ValueError("No compiled deck version")
        version = choices[-1].name
    if not re.fullmatch(r"v\d{3,}", version) or not (versions / version / "release.json").is_file():
        raise ValueError(f"Unknown version: {version}")
    return versions / version


def publish(root: Path, design: dict, assets: list[dict], draft: dict, sources: dict, build) -> dict:
    from .revision import snapshot_deck

    versions = root / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    latest = max((int(path.name[1:]) for path in versions.iterdir()
                  if re.fullmatch(r"v\d{3,}", path.name)), default=0)
    version = f"v{latest + 1:03}"
    destination = versions / version
    temporary = Path(tempfile.mkdtemp(prefix=".build-", dir=versions))
    try:
        result = build(temporary / "deck.pptx")
        deck = temporary / "deck.pptx"
        snapshot = result.get("snapshot") or snapshot_deck(deck)
        result = {key: value for key, value in result.items() if key != "snapshot"}
        for key in ("pptx", "output"):
            if result.get(key):
                result[key] = "deck.pptx"
        info = {
            "schema_version": 1, "version": version, "status": "needs_wps",
            "deck": "deck.pptx", "deck_sha256": file_hash(deck),
            "slide_count": len(snapshot["slides"]), "operation": result,
        }
        for key in ("keyframe_gate", "presentation_preferences", "asset_policy"):
            if key in sources:
                info[key] = sources[key]
        write_json(temporary / "design.json", design)
        write_json(temporary / "draft.json", draft)
        write_json(temporary / "sources.json", sources)
        write_json(temporary / "assets.json", assets)
        write_json(temporary / "snapshot.json", snapshot)
        write_json(temporary / "release.json", info)
        if destination.exists():
            raise FileExistsError(f"Parallel build already reserved {version}")
        temporary.rename(destination)
    finally:
        if temporary.is_dir():
            shutil.rmtree(temporary)
    return info | {"path": destination.relative_to(root).as_posix()}


def build_deck(root: Path, draft_path: Path, *, from_sources: str | None = None) -> dict:
    from .layout import repair_layout
    from .render import render_deck
    from .review import validate_chart_sources, validate_style_anchors

    source_checkpoint = root / "checkpoints" / "01-sources.json"
    if source_checkpoint.is_file() and read_json(source_checkpoint).get("keyframe_gate"):
        raise ValueError("For a keyframe-gated project, use start-keyframe-adaptation and adapt a copy of the approved PPTX")
    source_report = load_ready_sources(root, version=from_sources)
    if source_report.get("keyframe_gate"):
        raise ValueError("For a keyframe-gated project, use start-keyframe-adaptation and adapt a copy of the approved PPTX")
    draft = read_json(draft_path)
    design, assets = compile_draft(root, draft, source_report)
    validate_style_anchors(design)
    validate_chart_sources(design, source_report)
    draft = {**draft, "source_versions": design["source_versions"], "style": design["style"]}
    if is_replica_only(source_report):
        design, check = repair_layout(design, root, max_repairs=0)
    else:
        design, check = repair_layout(design, root)
    write_json(root / "checkpoints" / "05-layout.json", check)
    hard = [item for item in check["after"]["issues"] if item["severity"] == "hard"]
    if hard:
        sample = ", ".join(f"{item['slide_id']}/{item['code']}" for item in hard[:5])
        raise ValueError(f"Layout requires repair: {sample}. See checkpoints/05-layout.json")
    design["checkpoint_role"] = "authored_layout"
    write_json(root / "checkpoints" / "02-design.json", draft)

    def build(path):
        result = render_deck(design, root, path)
        return result | {"layout": check}

    return publish(root, design, assets, draft, source_report, build)


def revise_deck(root: Path, returned: Path, changes_path: Path, version: str | None, reflow: bool) -> dict:
    from .revision import apply_revision

    baseline_dir = release(root, version)
    info = read_json(baseline_dir / "release.json")
    baseline = read_json(baseline_dir / "snapshot.json")
    design = read_json(baseline_dir / "design.json")
    assets = read_json(baseline_dir / "assets.json")
    draft = read_json(baseline_dir / "draft.json")
    sources = read_json(baseline_dir / "sources.json")
    request = read_json(changes_path)
    if request.get("schema_version") != 1 or not request.get("changes"):
        raise ValueError("Revision requires a version 1 request and at least one explicit change")
    changes = request["changes"]
    if not reflow and any(change["op"] == "reorder_slides" for change in changes):
        raise ValueError("Reordering the whole deck needs an explicit --reflow request")
    asset_by_id = {asset["object_id"]: asset for asset in assets}
    for change in changes:
        if change["op"] != "replace_image":
            continue
        image = Path(change["path"])
        image = image.resolve() if image.is_absolute() else (changes_path.parent / image).resolve()
        if not image.is_file():
            raise ValueError(f"Replacement image is not available: {image}")
        digest = file_hash(image)
        filename = f"assets/replacements/{digest[:24]}{image.suffix.lower()}"
        kept = project_path(root, filename)
        kept.parent.mkdir(parents=True, exist_ok=True)
        if not kept.is_file():
            shutil.copyfile(image, kept)
        change["path"] = filename
        object_id = change["object_id"]
        asset = asset_by_id.get(object_id)
        if change.get("real") and asset and asset.get("label_id"):
            change.setdefault("label_id", asset["label_id"])
        asset_by_id[object_id] = {
            "object_id": object_id, "status": "user" if change.get("real") else "replacement",
            "path": filename, "sha256": digest, "origin": change.get("source") or image.name,
            **({"label_id": asset["label_id"]} if asset and asset.get("label_id") and not change.get("real") else {}),
        }
    update_authored_layout(design, changes)
    design["revision"] = {"baseline_version": info["version"], "reflow": reflow, "changes": changes,
                          "returned_deck_sha256": file_hash(returned)}
    return publish(root, design, list(asset_by_id.values()), draft, sources, lambda path: apply_revision(
        returned, path, changes, root, baseline=baseline, reflow=reflow,
        canvas=design["canvas"], locked_ids=request.get("locked_ids", []),
    ))


def update_authored_layout(design: dict, changes: list[dict]) -> None:
    design["checkpoint_role"] = "authored_layout_with_applied_changes"
    by_id = {slide["id"]: slide for slide in design["slides"]}
    objects = {obj["id"]: (slide, obj) for slide in design["slides"] for obj in slide["objects"]}
    for change in changes:
        operation = change["op"]
        if operation == "reorder_slides":
            identifiers = change["slide_ids"]
            if set(identifiers) == by_id.keys():
                design["slides"] = [by_id[identifier] for identifier in identifiers]
            continue
        target = objects.get(change["object_id"])
        if target is None:
            continue  # A WPS-added object is represented by the exact snapshot instead.
        slide, obj = target
        if operation == "replace_image":
            obj.update(type="image", path=change["path"], fit=change.get("fit", "contain"))
            if change.get("real"):
                obj["slot"] = {"kind": "user"}
                obj.pop("alt", None)
                label_id = change.get("label_id", obj["id"] + "-ai-label")
                slide["objects"] = [item for item in slide["objects"] if item["id"] != label_id]
        elif operation == "set_text":
            if "range" not in change and not obj.get("paragraphs") and not obj.get("runs"):
                obj["text"] = change["text"]
        elif operation == "set_geometry" and "box" in change:
            obj["box"] = change["box"]
        elif operation == "set_style":
            obj.setdefault("style", {}).update(change["style"])


def ordered_wps_previews(previews: Path, expected: int, evidence: dict) -> list[Path]:
    files = [path for path in previews.iterdir() if path.is_file() and path.suffix.lower() == ".png"]
    if len(files) != expected:
        raise ValueError(f"Expected {expected} WPS page images, received {len(files)}")
    explicit = evidence.get("preview_files")
    if explicit is not None:
        if not isinstance(explicit, list) or len(explicit) != expected or any(not isinstance(name, str) for name in explicit):
            raise ValueError("preview_files must list one filename per slide in slide order")
        by_name = {path.name: path for path in files}
        if set(explicit) != by_name.keys():
            raise ValueError("preview_files must identify each supplied WPS preview exactly once")
        return [by_name[name] for name in explicit]
    indexed = {}
    for path in files:
        match = re.fullmatch(r"(?:slide[-_ ]?)?(\d+)\.png", path.name, flags=re.IGNORECASE)
        if not match:
            raise ValueError(f"Unrecognized WPS page filename {path.name!r}. Supply preview_files in the WPS report.")
        index = int(match[1])
        if index in indexed:
            raise ValueError(f"Duplicate WPS preview for page {index}")
        indexed[index] = path
    if set(indexed) != set(range(1, expected + 1)):
        raise ValueError("WPS previews must cover every 1-based slide index")
    return [indexed[index] for index in range(1, expected + 1)]


def record_wps(root: Path, version: str | None, previews: Path, evidence_path: Path) -> dict:
    from PIL import Image

    folder = release(root, version)
    info = read_json(folder / "release.json")
    evidence = read_json(evidence_path)
    if evidence.get("application") != "WPS" or evidence.get("input_deck_sha256") != info["deck_sha256"]:
        raise ValueError("The WPS report must identify the exact validated deck and application")
    if file_hash(folder / info["deck"]) != info["deck_sha256"]:
        raise ValueError("The deck changed after publication")
    expected = info["slide_count"]
    if evidence.get("rendered_slides") != expected:
        raise ValueError("The WPS report must indicate the number of rendered pages")
    image_paths = ordered_wps_previews(previews, expected, evidence)
    for path in image_paths:
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError(f"WPS page is not a PNG: {path.name}")
            image.verify()
    out_previews = folder / "preview"
    if out_previews.exists():
        raise FileExistsError("This version already has recorded WPS previews")
    with tempfile.TemporaryDirectory(prefix=".wps-render-", dir=folder) as work:
        staged = Path(work) / "pages"
        staged.mkdir()
        manifest = []
        for index, path in enumerate(image_paths, 1):
            source_hash = file_hash(path)
            name = f"slide-{index:03}.png"
            shutil.copyfile(path, staged / name)
            if file_hash(staged / name) != source_hash:
                raise ValueError(f"WPS preview changed while recording: {path.name}")
            manifest.append({"slide_index": index, "file": name, "source_file": path.name,
                             "sha256": source_hash})
        staged.rename(out_previews)
    evidence["pages"] = manifest
    write_json(folder / "wps.json", evidence)
    info["status"] = "wps_rendered"
    write_json(folder / "release.json", info)
    return info


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Visual2PPT project and version commands")
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project directory")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Report local runtime and independent adapter prerequisites")
    prepare = commands.add_parser("prepare", help="Ingest content and visual references")
    prepare.add_argument("request", type=Path)
    prepare.add_argument("--refresh", action="store_true")
    bind = commands.add_parser("bind-sources", help="Bind a draft to reviewed source versions")
    bind.add_argument("draft", type=Path)
    bind.add_argument("output", type=Path)
    bind.add_argument("--reviewed", action="store_true", help="Confirm reviewed replacements of existing pins")
    inspect = commands.add_parser("inspect-layout", help="Check a draft and optionally write a repaired copy")
    inspect.add_argument("draft", type=Path)
    inspect.add_argument("--repair-output", type=Path)
    assets = commands.add_parser("generate-assets", help="Run configured generation for illustration slots")
    assets.add_argument("draft", type=Path)
    assets.add_argument("--id", action="append", help="Limit to these object IDs")
    assets.add_argument("--dry-run", action="store_true")
    build = commands.add_parser("build", help="Compile a design into a new native PPTX version")
    build.add_argument("draft", type=Path)
    build.add_argument("--from-sources", help="Use the source snapshot of a preserved version")
    sample = commands.add_parser("register-keyframe-sample", help="Register an editable keyframe PPTX and ordered previews")
    sample.add_argument("pptx", type=Path)
    sample.add_argument("manifest", type=Path)
    sample.add_argument("--preview-dir", type=Path, required=True)
    approve = commands.add_parser("approve-keyframe-sample", help="Record explicit approval of one exact keyframe sample")
    approve.add_argument("sample_id")
    approve.add_argument("--sha256", required=True, help="Exact SHA-256 of the approved sample PPTX")
    adaptation = commands.add_parser("start-keyframe-adaptation", help="Open the full-deck phase from an approved sample")
    adaptation.add_argument("sample_id")
    status = commands.add_parser("status", help="Read the project checkpoints")
    status.add_argument("--version")
    record = commands.add_parser("record-wps", help="Attach actual WPS page exports and evidence")
    record.add_argument("--version")
    record.add_argument("--preview-dir", type=Path, required=True)
    record.add_argument("--report", type=Path, required=True)
    review = commands.add_parser("record-review", help="Attach an independent WPS review")
    review.add_argument("report", type=Path)
    review.add_argument("--version")
    handoff = commands.add_parser("handoff", help="Package a portable checkpoint for a new chat")
    handoff.add_argument("output", type=Path)
    handoff.add_argument("--version")
    verify = commands.add_parser("verify-handoff", help="Check member paths and SHA-256 digests")
    verify.add_argument("archive", type=Path)
    revise = commands.add_parser("revise", help="Apply explicit changes to a user's returned deck")
    revise.add_argument("returned_deck", type=Path)
    revise.add_argument("changes", type=Path)
    revise.add_argument("--from-version")
    revise.add_argument("--reflow", action="store_true", help="Apply an explicitly requested full reflow")
    return parser


def run(args: argparse.Namespace) -> dict:
    root = args.project.resolve()
    if args.command == "doctor":
        return doctor()
    if args.command == "prepare":
        return prepare_sources(root, read_json(args.request), args.request.resolve().parent, refresh=args.refresh)
    if args.command == "bind-sources":
        from .project import bind_draft_sources
        bound = bind_draft_sources(read_json(args.draft), load_ready_sources(root), reviewed=args.reviewed)
        if args.output.resolve() == args.draft.resolve() or args.output.exists():
            raise ValueError("Choose a new output for the source-bound draft")
        write_json(args.output, bound)
        return {"status": "bound", "source_versions": bound["source_versions"], "path": str(args.output)}
    if args.command == "inspect-layout":
        from .layout import diagnose_layout, repair_layout
        draft = read_json(args.draft)
        if not args.repair_output:
            return diagnose_layout(draft, root)
        if args.repair_output.resolve() == args.draft.resolve() or args.repair_output.exists():
            raise ValueError("Choose a new output for the repaired draft")
        repaired, result = repair_layout(draft, root)
        write_json(args.repair_output, repaired)
        return result
    if args.command == "generate-assets":
        ready = load_ready_sources(root)
        if is_replica_only(ready):
            raise ValueError("AI illustration generation is disabled in replicate_only projects")
        if not ai_images_allowed(ready):
            raise ValueError("AI image generation is disabled by asset_policy.allow_ai_images")
        draft = read_json(args.draft)
        compile_draft(root, draft, ready)
        slots = {obj["id"]: obj["slot"] for slide in draft["slides"] for obj in slide["objects"]
                 if obj.get("slot", {}).get("kind") == "illustration"}
        ids = args.id or list(slots)
        unknown = set(ids) - slots.keys()
        if unknown:
            raise ValueError(f"Unknown illustration IDs: {', '.join(sorted(unknown))}")
        return {"assets": [generate_asset(root, id_, slots[id_], dry_run=args.dry_run) for id_ in ids]}
    if args.command == "build":
        return build_deck(root, args.draft, from_sources=args.from_sources)
    if args.command == "register-keyframe-sample":
        from .keyframes import manifest_frame_ids, register_sample
        manifest = read_json(args.manifest)
        frame_ids = manifest_frame_ids(manifest)
        preview_pages = ordered_wps_previews(args.preview_dir, len(frame_ids), manifest)
        if "asset_origins" in manifest and not isinstance(manifest["asset_origins"], list):
            raise ValueError("asset_origins must be a list of picture provenance declarations")
        return register_sample(root, args.pptx, frame_ids, preview_pages, asset_origins=manifest.get("asset_origins"))
    if args.command == "approve-keyframe-sample":
        from .keyframes import approve_sample
        return approve_sample(root, args.sample_id, args.sha256)
    if args.command == "start-keyframe-adaptation":
        from .keyframes import start_adaptation
        return start_adaptation(root, args.sample_id)
    if args.command == "revise":
        return revise_deck(root, args.returned_deck, args.changes, args.from_version, args.reflow)
    if args.command == "record-wps":
        return record_wps(root, args.version, args.preview_dir, args.report)
    if args.command == "record-review":
        from .review import record_review
        return record_review(release(root, args.version), read_json(args.report))
    if args.command == "handoff":
        return make_handoff(root, release(root, args.version), args.output)
    if args.command == "verify-handoff":
        return verify_handoff(args.archive)
    sources = root / "checkpoints" / "01-sources.json"
    try:
        version = read_json(release(root, args.version) / "release.json")
    except ValueError:
        if args.version:
            raise
        version = None
    current = read_json(sources) if sources.is_file() else {}
    settings = {key: current[key] for key in ("keyframe_gate", "presentation_preferences", "asset_policy", "keyframe_candidates")
                if key in current}
    return {"sources": current.get("status"), "version": version, **settings}


def doctor() -> dict:
    from .assets import image_adapter_path
    from .equations import EquationError, find_stylesheet
    from .native_backend import native_backend_path

    base = ("python-pptx", "XlsxWriter", "Pillow", "lxml")
    modules = {}
    for name in (*base, "pdfplumber", "pypdfium2", "latex2mathml", "yt-dlp"):
        try:
            modules[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            modules[name] = None
    backend = native_backend_path()
    image_script = image_adapter_path()
    tools = {name: shutil.which(name) for name in ("ffmpeg", "ffprobe")}
    try:
        stylesheet, formula_help = find_stylesheet(), None
    except EquationError as exc:
        stylesheet, formula_help = None, str(exc)
    return {
        "python": sys.executable, "modules": modules,
        "native_pptx_ready": backend.is_file() and all(modules[name] for name in base),
        "native_backend": {"mode": "override" if os.environ.get("VISUAL2PPT_EDITPPT_SKILL") else "bundled",
                           "found": backend.is_file(), "path": backend},
        "optional": {
            "paper_ready": bool(modules["pdfplumber"] and modules["pypdfium2"]),
            "local_video_ready": all(tools.values()),
            "bilibili_ready": all(tools.values()) and bool(modules["yt-dlp"]),
            "equation_ready": bool(stylesheet and modules["latex2mathml"]),
            "equation_stylesheet": stylesheet,
            "equation_help": formula_help or (None if modules["latex2mathml"] else "Install requirements-formula.txt"),
            "image_adapter_found": image_script.is_file(),
        },
        "tools": tools,
        "wps": "Open the finished deck in WPS to verify the actual render and editing",
    }


def main() -> int:
    args = make_parser().parse_args()
    try:
        result = run(args)
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        result = {"status": "error", "error": str(exc)}
        if getattr(exc, "targets", None):
            result["status"] = "revision_conflict"
            result["targets"] = exc.targets
        print(json.dumps(result, ensure_ascii=False, default=str), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 2 if result.get("status") == "needs_input" else 0
