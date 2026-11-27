from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from .io import file_hash, project_path, read_json


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def make_handoff(root: Path, folder: Path, output: Path) -> dict:
    info = read_json(folder / "release.json")
    draft = read_json(folder / "draft.json")
    sources = read_json(folder / "sources.json")
    assets = read_json(folder / "assets.json")
    version = info["version"]
    asset_paths = {asset["path"] for asset in assets if asset.get("path")}
    deferred_paths = set()
    members = {}
    for name in ("release.json", "deck.pptx", "draft.json", "design.json", "sources.json", "snapshot.json", "assets.json"):
        path = folder / name
        members[path.relative_to(root).as_posix()] = path
    for name in ("wps.json", "review.json"):
        if (folder / name).is_file():
            members[f"versions/{version}/{name}"] = folder / name
    if "review" in info and file_hash(folder / "review.json") != info["review"]["sha256"]:
        raise ValueError("Published review no longer matches its checkpoint")
    if "review" in info:
        from .review import recorded_preview_hashes

        hashes = recorded_preview_hashes(folder, info)
        if read_json(folder / "review.json").get("preview_sha256") != hashes:
            raise ValueError("Published review no longer matches its WPS previews")
    if info["status"] == "wps_rendered":
        for image in sorted((folder / "preview").glob("*.png")):
            members[image.relative_to(root).as_posix()] = image
    for record in sources["sources"]:
        required = []
        deferred = []
        for artifact in record.get("artifacts", []):
            name = artifact["path"]
            keep_original = record.get("origin", {}).get("kind") != "url"
            optional = artifact.get("kind") == "paper_page_preview" or (
                artifact.get("kind") == "paper_pdf" and not keep_original
            ) or Path(name).suffix.lower() in {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".ts"}
            if optional and name not in asset_paths:
                deferred.append(artifact)
                deferred_paths.add(name)
                continue
            path = project_path(root, name)
            if file_hash(path) != artifact["sha256"]:
                raise ValueError(f"Source checkpoint changed: {name}")
            members[name] = path
            required.append(artifact)
        record["artifacts"] = required
        if deferred:
            record["deferred_artifacts"] = [*record.get("deferred_artifacts", []), *deferred]
        origin = record.get("origin", {})
        for key in ("path", "local_path", "download_path"):
            if key in origin and Path(str(origin[key])).is_absolute():
                origin[key] = Path(origin[key]).name
    for record in assets:
        name = record.get("path")
        if name:
            asset_path = project_path(root, name)
            if file_hash(asset_path) != record["sha256"]:
                raise ValueError(f"Asset checkpoint changed: {name}")
            members[name] = asset_path
            record_path = asset_path.parent / "asset.json"
            if record["status"] == "generated" and record_path.is_file():
                members[record_path.relative_to(root).as_posix()] = record_path
    # Keep files that a confirmed design references even when they were manually cropped after ingestion.
    for record in sources["sources"]:
        for entry in [*record.get("evidence", []), *record.get("frames", [])]:
            name = entry.get("path")
            if name in deferred_paths:
                entry["source_path"] = entry.pop("path")
            elif name:
                path = project_path(root, name)
                if path.is_file():
                    members[name] = path
    payload = {
        "README.md": (
            "# Visual2PPT 交接\n\n"
            f"当前版本为 **{version}**，验收状态是 `{info['status']}`。\n\n"
            f"原版与实际对象快照位于 `versions/{version}/`。先用 `verify-handoff` 核对归档，再解包。"
            "用 `snapshot.json` 中的页和对象 ID 确认目标。传入你编辑过的 PPTX，保留这份输入以供核对。\n\n"
            "## 回传修改\n\n"
            "保存 `changes.json`。下面使用替图示例，换成自己的页 ID、对象 ID 和图片路径。"
            "`path` 相对这份 JSON。真实替换图使用 `real: true`，技能会移除该图的临时标注。\n\n"
            '```json\n{"schema_version":1,"changes":[{"op":"replace_image","slide_id":"overview",'
            '"object_id":"cover-illustration","path":"real.png","fit":"contain","real":true}]}\n```\n\n'
            "用 Visual2PPT 技能的 Python 和 CLI 执行。将变量分别指向解释器、CLI、解包目录、"
            "回传文件和修改 JSON。\n\n"
            "```powershell\n"
            f"& $visualPython -X utf8 -B $visualCli --project $visualProject revise $visualReturned $visualChanges --from-version {version}\n"
            "```\n\n"
            "只改文字用 `set_text` 加 `text`。只改字号或颜色用 `set_style` 加 `style`，"
            '例如 `"style":{"color":"#1E776E"}`。只改位置或大小用 `set_geometry` 加 `box`，'
            "需要时加 `rotation`。目标选择和改动以回传稿及对象快照为准。"
            "`design.json` 保留作者版式和已应用指令，实际 WPS 对象状态见 `snapshot.json`。\n\n"
            "`checkpoints` 含已确认的来源、设计与素材记录。原始长视频通过来源定位和帧时间戳追溯。"
            "公开论文全文和未使用的定位页预览保留来源与校验信息。需要重新读取原始媒体时，提供原文件或链接。\n"
        ).encode("utf-8"),
        "checkpoints/01-sources.json": _json_bytes(sources),
        "checkpoints/02-design.json": _json_bytes(draft),
        "checkpoints/03-assets.json": _json_bytes(assets),
        "checkpoints/04-export.json": _json_bytes(info),
        f"versions/{version}/sources.json": _json_bytes(sources),
    }
    members.pop(f"versions/{version}/sources.json")
    if file_hash(folder / "deck.pptx") != info["deck_sha256"]:
        raise ValueError("Published PPTX no longer matches its checkpoint")
    manifest = {
        "schema_version": 1, "version": version,
        "sha256": {**{name: file_hash(path) for name, path in members.items()},
                   **{name: hashlib.sha256(data).hexdigest() for name, data in payload.items()}},
    }
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(f"Handoff already exists: {output}")
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".zip", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for name, path in sorted(members.items()):
                archive.write(path, name)
            for name, data in sorted(payload.items()):
                archive.writestr(name, data)
            archive.writestr("manifest.json", _json_bytes(manifest))
        verify_handoff(temporary)
        temporary.rename(output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"status": "verified", "version": version, "sha256": file_hash(output), "path": str(output),
            "files": len(manifest["sha256"])}


def verify_handoff(path: Path) -> dict:
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or len(names) != len({name.casefold() for name in names}):
            raise ValueError("Archive contains duplicate paths")
        for name in names:
            relative = PurePosixPath(name)
            if relative.is_absolute() or "\\" in name or ":" in name or ".." in relative.parts or relative.as_posix() != name:
                raise ValueError(f"Invalid archive member: {name}")
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("schema_version") != 1 or set(manifest["sha256"]) != set(names) - {"manifest.json"}:
            raise ValueError("Archive inventory differs from its manifest")
        for name, expected in manifest["sha256"].items():
            with archive.open(name) as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                    raise ValueError(f"Archive hash verification failed: {name}")
    return {"status": "verified", "version": manifest["version"], "files": len(names) - 1}
