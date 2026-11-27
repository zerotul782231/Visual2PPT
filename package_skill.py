"""Build the self-contained Codex skill ZIP and verify its release inventory."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "visual-to-ppt"
BASE_FILES = (
    "SKILL.md", "requirements.txt", "requirements-paper.txt",
    "requirements-video.txt", "requirements-formula.txt",
)
DIRECTORY_RULES = {
    "agents": {".yaml"},
    "references": {".md"},
    "scripts": {".py"},
    "vendor": {".py", ".md"},
}


def release_files() -> dict[str, Path]:
    payload = {name: SKILL / name for name in BASE_FILES}
    payload["LICENSE"] = ROOT / "LICENSE"
    payload["THIRD_PARTY_NOTICES.md"] = ROOT / "THIRD_PARTY_NOTICES.md"
    for directory, suffixes in DIRECTORY_RULES.items():
        root = SKILL / directory
        for path in sorted(root.rglob("*")):
            if path.is_file() and (path.suffix in suffixes or (directory == "vendor" and path.name == "LICENSE")):
                relative = path.relative_to(SKILL)
                if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                    continue
                payload[relative.as_posix()] = path
    if not any(name.startswith("vendor/") and name.endswith("/LICENSE") for name in payload):
        raise ValueError("Missing license for the bundled native backend")
    for name, path in payload.items():
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Expected a regular release source: {name}")
    return payload


def build(output: Path) -> str:
    payload = release_files()
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x") as archive:
        for name, path in sorted(payload.items()):
            entry = ZipInfo("visual-to-ppt/" + name)
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, path.read_bytes())
    with ZipFile(output) as archive:
        expected = {"visual-to-ppt/" + name for name in payload}
        if set(archive.namelist()) != expected or len(archive.namelist()) != len(expected) or archive.testzip():
            raise ValueError("Skill ZIP does not match the release inventory")
        for name, path in payload.items():
            if archive.read("visual-to-ppt/" + name) != path.read_bytes():
                raise ValueError(f"Skill ZIP differs from its input: {name}")
    with output.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(build(args.archive))


if __name__ == "__main__":
    main()
