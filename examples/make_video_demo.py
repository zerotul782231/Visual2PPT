"""Make the original DFS video demo or continue from its approved native sample."""

from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
from posixpath import normpath, relpath
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree

from dfs_demo_slides import GRAPH, backtrack, dfs, draw_reference, implementation, opener, presentation, rules, verification


CLI = Path(__file__).resolve().parents[1] / "skills/visual-to-ppt/scripts/visual2ppt_cli.py"
TIMES = (1, 4, 7)
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
APP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
SLIDE_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_cli(root, *arguments):
    process = subprocess.run(
        [sys.executable, "-X", "utf8", str(CLI), "--project", str(root), *map(str, arguments)],
        capture_output=True, text=True, encoding="utf-8",
    )
    if process.returncode:
        raise ValueError(process.stderr.strip() or process.stdout.strip())
    return json.loads(process.stdout)


def encode_reference(root, pages):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        raise ValueError("This optional demo needs FFmpeg and ffprobe on PATH.")
    with tempfile.TemporaryDirectory(prefix="visual2ppt-dfs-") as scratch:
        work = Path(scratch)
        names = [f"scene-{i}.png" for i in range(1, len(pages) + 1)]
        for name, page in zip(names, pages):
            draw_reference(page, work / name)
        segments = [f"file {name}\nduration 3\n" for name in names]
        (work / "video.ffconcat").write_text("ffconcat version 1.0\n" + "".join(segments) +
                                             f"file {names[-1]}\n", encoding="ascii")
        subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
             "-i", "video.ffconcat", "-t", "9", "-vf", "fps=24,format=yuv420p",
             "-c:v", "libx264", "-movflags", "+faststart", str(root / "dfs-reference.mp4")],
            cwd=work, check=True,
        )


def make_sample(root):
    root.mkdir(parents=True, exist_ok=True)
    pages = [opener(), backtrack(), rules()]
    encode_reference(root, pages)
    request = root / "request.json"
    write_json(request, {
        "schema_version": 1,
        "keyframe_gate": True,
        "presentation_preferences": {
            "priority": "quality_first", "change_scope": "within_slide",
            "animation": "explanatory", "keyframe_count": 3,
        },
        "asset_policy": {"allow_source_crops": False, "allow_web_images": False, "allow_ai_images": False},
        "sources": [
            {"id": "dfs-reference", "kind": "video", "role": "reference",
             "value": "dfs-reference.mp4", "timestamps": list(TIMES)},
            {"id": "dfs-content", "kind": "text", "role": "content",
             "value": "Original undirected graph A: BC, B: ADE, C: AF, D: B, E: BF, F: CE. "
                      "Mark on arrival, pick an unvisited neighbor, and backtrack after exhaustion. "
                      "From A in alphabetical neighbor order the visit order is A B D E F C."},
        ],
    })
    run_cli(root, "prepare", request)
    sources = read_json(root / "checkpoints/01-sources.json")["sources"]
    video = next(record for record in sources if record["id"] == "dfs-reference")
    selected = {frame["requested_seconds"]: frame for frame in video["frames"]}
    frames = [selected[second] for second in TIMES]
    if len({hashlib.sha256((root / frame["path"]).read_bytes()).digest() for frame in frames}) != len(TIMES):
        raise ValueError("The extracted keyframes must depict three distinct scenes.")
    path = root / "dfs-sample.pptx"
    presentation(pages).save(path)
    write_json(root / "keyframes.json", {"schema_version": 1, "frame_ids": [frame["id"] for frame in frames]})
    report = {
        "sample_pptx": path.name, "reference_video": "dfs-reference.mp4",
        "frame_manifest": "keyframes.json", "approval": "awaiting_review",
        "native_click_effect": {"slide": 2, "effect": "Appear", "target": "Next visit: E"},
        "pages": [{"sample_slide": i, "intended_final_slide": i, **frame}
                  for i, frame in enumerate(frames, 1)],
    }
    write_json(root / "sample-report.json", report)
    return report


def tag(namespace, local_name):
    return f"{{{namespace}}}{local_name}"


def part_target(base, target):
    return target.lstrip("/") if target.startswith("/") else normpath(f"{base}/{target}")


def xml_bytes(element):
    return etree.tostring(element, encoding="UTF-8", xml_declaration=True, standalone=True)


def slide_rels_path(name):
    path = PurePosixPath(name)
    return str(path.parent / "_rels" / f"{path.name}.rels")


def append_slides(baseline, additions, output):
    """Append original shapes on new OPC parts. Preserve every approved slide part byte-for-byte."""
    with ZipFile(baseline) as original, ZipFile(additions) as fresh:
        # Only package indexes change in the approved file. Existing slide-local relationships are untouched.
        pres_name = "ppt/presentation.xml"
        rel_name = "ppt/_rels/presentation.xml.rels"
        types_name = "[Content_Types].xml"
        app_name = "docProps/app.xml"
        pres = etree.fromstring(original.read(pres_name))
        rels = etree.fromstring(original.read(rel_name))
        types = etree.fromstring(original.read(types_name))
        slide_list = pres.find(tag(P, "sldIdLst"))
        ids = {relation.get("Id"): relation.get("Target") for relation in rels}
        original_pages = [
            part_target("ppt", ids[entry.get(tag(R, "id"))])
            for entry in slide_list
        ]
        if len(original_pages) != 3:
            raise ValueError("The DFS demo expects its three approved sample slides.")
        dimensions = pres.find(tag(P, "sldSz"))
        fresh_dimensions = etree.fromstring(fresh.read(pres_name)).find(tag(P, "sldSz"))
        if [dimensions.get(key) for key in ("cx", "cy")] != [fresh_dimensions.get(key) for key in ("cx", "cy")]:
            raise ValueError("The approved sample uses a different canvas size than the demo.")
        first_slide_rels = etree.fromstring(original.read(slide_rels_path(original_pages[0])))
        layout_rel = next(relation for relation in first_slide_rels if relation.get("Type") == f"{R}/slideLayout")
        layout_part = part_target(str(PurePosixPath(original_pages[0]).parent), layout_rel.get("Target"))

        part_names = set(original.namelist())
        rid_pool = set(ids)
        next_slide_id = max(int(entry.get("id")) for entry in slide_list) + 1
        next_part, next_rid = 1, 1
        new_parts = {}
        for donor_name in ("ppt/slides/slide1.xml", "ppt/slides/slide2.xml"):
            while f"ppt/slides/slide{next_part}.xml" in part_names:
                next_part += 1
            while f"rId{next_rid}" in rid_pool:
                next_rid += 1
            name = f"ppt/slides/slide{next_part}.xml"
            rid = f"rId{next_rid}"
            etree.SubElement(slide_list, tag(P, "sldId"), {"id": str(next_slide_id), tag(R, "id"): rid})
            etree.SubElement(rels, tag(REL, "Relationship"), Id=rid, Type=f"{R}/slide",
                             Target=name.removeprefix("ppt/"))
            etree.SubElement(types, tag(CT, "Override"), PartName=f"/{name}", ContentType=SLIDE_TYPE)
            page = etree.fromstring(fresh.read(donor_name))
            page.set("showMasterSp", "0")
            new_parts[name] = xml_bytes(page)
            child_rels = etree.Element(tag(REL, "Relationships"), nsmap={None: REL})
            etree.SubElement(child_rels, tag(REL, "Relationship"), Id="rId1", Type=f"{R}/slideLayout",
                             Target=relpath(layout_part, "ppt/slides"))
            new_parts[slide_rels_path(name)] = xml_bytes(child_rels)
            next_slide_id += 1
            next_part += 1
            next_rid += 1
        updates = {pres_name: xml_bytes(pres), rel_name: xml_bytes(rels), types_name: xml_bytes(types)}
        if app_name in part_names:
            app = etree.fromstring(original.read(app_name))
            count = app.find(tag(APP, "Slides"))
            if count is not None:
                count.text = str(len(slide_list))
                updates[app_name] = xml_bytes(app)
        # Writing in a temporary sibling makes a failed build leave the last completed final intact.
        with tempfile.TemporaryDirectory(prefix=".dfs-final-", dir=output.parent) as scratch:
            pending = Path(scratch) / output.name
            with ZipFile(pending, "w", compression=ZIP_DEFLATED) as composed:
                for name in original.namelist():
                    composed.writestr(name, updates[name] if name in updates else original.read(name))
                for name, payload in new_parts.items():
                    composed.writestr(name, payload)
            with ZipFile(pending) as delivered:
                report = []
                for index, name in enumerate(original_pages, 1):
                    for part in (name, slide_rels_path(name)):
                        if delivered.read(part) != original.read(part):
                            raise ValueError(f"An approved slide part changed: {part}")
                    report.append({"approved_slide": index, "final_slide": index, "part": name,
                                   "slide_sha256": hashlib.sha256(delivered.read(name)).hexdigest()})
            pending.replace(output)
    return report


def adapt(root, sample_id):
    receipt = run_cli(root, "start-keyframe-adaptation", sample_id)
    approved = root / receipt["sample_path"]
    # These exercise slides are authored only after the public guard succeeds.
    if dfs(GRAPH, "A") != list("ABDEFC"):
        raise ValueError("The example code and displayed traversal disagree.")
    donor = BytesIO()
    presentation([implementation(), verification()]).save(donor)
    output = root / "dfs-final.pptx"
    report = {
        "final_pptx": output.name, "approved_sample_sha256": receipt["deck_sha256"],
        "adaptation_receipt": receipt["receipt_path"],
        "reused_approved_slides": append_slides(approved, donor, output),
        "new_slides": [4, 5],
    }
    write_json(root / "reuse-report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="phase", required=True)
    subcommands.add_parser("sample", help="Generate the local video, three true frames and three native sample slides")
    adapt_parser = subcommands.add_parser("adapt", help="Append two slides to the explicitly approved sample")
    for command in subcommands.choices.values():
        command.add_argument("project", type=Path)
    adapt_parser.add_argument("sample_id", help="Exact ID returned by register-keyframe-sample")
    args = parser.parse_args()
    root = args.project.resolve()
    try:
        result = make_sample(root) if args.phase == "sample" else adapt(root, args.sample_id)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
