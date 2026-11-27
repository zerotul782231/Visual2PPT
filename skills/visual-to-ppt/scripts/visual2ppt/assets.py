from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .io import checked_id, file_hash, fingerprint, project_path, read_json, write_json


AI_LABEL = "AI 生成示意图，待替换为真实内容图片"
MISSING_LABEL = "缺图，待补真实素材"


def asset_signature(slot: dict) -> str:
    settings = {key: slot.get(key) for key in ("prompt", "model", "size", "quality", "purpose")}
    return fingerprint(settings)


def asset_record(root: Path, object_id: str, slot: dict) -> dict | None:
    path = root / "assets" / checked_id(object_id) / asset_signature(slot) / "asset.json"
    if not path.is_file():
        return None
    record = read_json(path)
    if record.get("status") == "generated":
        image = project_path(root, record["path"])
        if not image.is_file() or file_hash(image) != record["sha256"]:
            raise ValueError(f"Generated image is missing or changed: {object_id}")
    return record


def image_adapter_path() -> Path:
    override = os.environ.get("VISUAL2PPT_IMAGE_SKILL")
    if override:
        return Path(override).expanduser() / "scripts" / "image_api.py"
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    default = codex_home / "skills" / "gpt-image-2-6" / "scripts" / "image_api.py"
    user = Path.home() / ".agents" / "skills" / "gpt-image-2-6" / "scripts" / "image_api.py"
    return user if not os.environ.get("CODEX_HOME") and user.is_file() else default


def generate_asset(root: Path, object_id: str, slot: dict, *, dry_run: bool = False) -> dict:
    object_id = checked_id(object_id)
    prompt = slot["prompt"].strip()
    if not prompt:
        raise ValueError(f"Illustration {object_id} needs a prompt")
    if slot.get("purpose", "presentation-illustration") != "presentation-illustration":
        raise ValueError("Use the configured paper-figure workflow for publication figures")
    existing = asset_record(root, object_id, slot)
    if existing and not dry_run:
        return existing

    script = image_adapter_path()
    if not script.is_file():
        raise ValueError("Set VISUAL2PPT_IMAGE_SKILL to the installed gpt-image-2-6 skill")
    folder = root / "assets" / object_id / asset_signature(slot)
    folder.mkdir(parents=True, exist_ok=True)
    prompt_file = folder / "prompt.txt"
    prompt_file.write_text(prompt + "\n", encoding="utf-8")
    run = folder / ("dry-run" if dry_run else "image-run")
    if run.exists():
        if dry_run:
            return {"object_id": object_id, "status": "dry_run", "run": run.relative_to(root).as_posix()}
        raise ValueError(f"Existing image request requires recovery before retry: {run}")
    model = slot.get("model", "gpt-image-2.6-sunburst")
    command = [
        sys.executable, "-X", "utf8", str(script), "generate",
        "--prompt-file", str(prompt_file), "--run-dir", str(run), "--model", model,
        "--size", slot.get("size", "1024x1024"), "--quality", slot.get("quality", "medium"),
        "--retry-on-error", "--max-attempts", "5",
    ]
    if "model" not in slot:
        command.append("--fallback-on-unavailable")
    if dry_run:
        command.append("--dry-run")
    completed = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8")
    if dry_run:
        if completed.returncode:
            raise ValueError(f"Image request preflight failed for {object_id} (exit {completed.returncode})")
        return {"object_id": object_id, "status": "dry_run", "run": run.relative_to(root).as_posix()}
    return record_image_result(root, object_id, slot, run, completed.returncode)


def record_image_result(root: Path, object_id: str, slot: dict, run: Path, returncode: int) -> dict:
    image = run / "result.png"
    image_report = read_json(run / "run.json") if (run / "run.json").is_file() else {}
    fallback = read_json(run / "fallback.json") if (run / "fallback.json").is_file() else {}
    attempts = fallback.get("attempts", [])
    if not image.is_file():
        for attempt in reversed(attempts):
            directory = attempt.get("run_dir") or attempt.get("attempt_dir")
            if not directory:
                continue
            candidate = (run / directory).resolve()
            if candidate.is_relative_to(run.resolve()) and (candidate / "result.png").is_file():
                image = candidate / "result.png"
                image_report = read_json(candidate / "run.json")
                break
    record = {
        "object_id": object_id,
        "status": "generated" if image.is_file() and returncode == 0 else "missing",
        "provider": "gpt-image-2-6",
        "prompt_sha256": file_hash(run.parent / "prompt.txt"),
        "requested_model": slot.get("model", "gpt-image-2.6-sunburst"),
        "successful_request_model": image_report.get("successful_request_model")
        or image_report.get("model") or image_report.get("requested_model"),
        "returned_model": image_report.get("returned_model"),
        "attempts": len(attempts), "run_status": image_report.get("status"), "exit_code": returncode,
    }
    if record["status"] == "generated":
        kept = run.parent / "illustration.png"
        shutil.copyfile(image, kept)
        record["path"] = kept.relative_to(root).as_posix()
        record["sha256"] = file_hash(kept)
    write_json(run.parent / "asset.json", record)
    return record
