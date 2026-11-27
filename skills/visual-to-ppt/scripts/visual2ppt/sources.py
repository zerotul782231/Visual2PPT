"""Resolve user sources into portable, attributable evidence and style frames."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, ImageChops, ImageOps, ImageStat

from ._pdf import PAPER_PIPELINE, PAPER_RENDERER, PaperReadError, open_text, page_blocks, render_page
from .io import fingerprint, project_path, read_json, write_json


_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
_ARXIV_ID = re.compile(r"(?:[\w.-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?\Z")
_CAPTION = re.compile(r"^(fig(?:ure)?\.?|table|图|表)\s*([A-Za-z]?\d+(?:[.\-]\d+)*)\s*(?:[:：.．](?:\s*|$)|$)", re.I)
_SECTION_NUMBER = r"\d+(?:\.\d+)*\.?"
_SECTION = re.compile(rf"^(?:{_SECTION_NUMBER}\s+[^\d\W][^.;,]{{1,90}}|abstract|introduction|conclusion|references|摘要|引言|结论|参考文献)$", re.I)
_FRAME_PTS = re.compile(r"\bpts_time:\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)", re.I)
_SOURCE_KINDS = {"text", "style", "image", "paper", "video"}
_WINDOWS_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
SOURCE_PIPELINE_VERSION = 2
_ACQUISITION_VERSION = 1
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class InputUnavailable(Exception):
    """A particular source needs a readable substitute or an explicit choice."""


def _digest(path: Path) -> str:
    with path.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def _is_remote(value: str) -> bool:
    return urlsplit(value).scheme.lower() in {"http", "https"}


def _keep_verified(incoming: Path, destination: Path, expected: str) -> None:
    # Validate stages before publishing or repairing their immutable locations.
    if _digest(incoming) != expected:
        raise InputUnavailable("来源在读取时发生变化。请重新准备来源。")
    if destination.is_file() and _digest(destination) == expected:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    incoming.replace(destination)


def _acquire_media(
    source: dict, project_dir: Path, temporary: Path, *, ffmpeg: str | None = None, refresh: bool = False
) -> tuple[Path, dict]:
    """Reuse verified original PDF/video bytes independently of downstream selection."""
    kind, value = source["kind"], source["value"]
    remote = _is_remote(value)
    original = None if remote else _path(value, "请提供可读取的本地文件或公开 HTTPS 链接。")
    requested_hash = None
    if original is not None:
        requested_hash = source.get("local_sha256") or _digest(original)
        if not isinstance(requested_hash, str) or not _DIGEST.fullmatch(requested_hash):
            raise ValueError("Local source hash must be a SHA-256 digest")
    key = fingerprint({
        "version": _ACQUISITION_VERSION, "kind": kind, "url": value if remote else None,
        "local_sha256": requested_hash,
    })
    index = project_path(project_dir, f".source-cache/requests/{key}.json")
    if index.is_file() and not (remote and refresh):
        try:
            cached = read_json(index)
            digest = cached.get("sha256", "")
            origin = cached.get("origin")
            if (isinstance(digest, str) and _DIGEST.fullmatch(digest) and isinstance(origin, dict)
                    and origin.get("sha256") == digest and cached.get("key") == key
                    and (requested_hash is None or digest == requested_hash)):
                path = project_path(project_dir, f".source-cache/blobs/{digest}/{kind}.media")
                if path.is_file() and _digest(path) == digest:
                    if original is not None:
                        origin["label"] = original.name
                    return path, origin
        except (OSError, ValueError, TypeError, AttributeError):
            # A damaged index can be recreated only by reading the original.
            pass
    if original is not None:
        incoming = temporary / "local-acquisition.media"
        shutil.copyfile(original, incoming)
        digest = requested_hash
        origin = {"kind": "file", "label": original.name}
    elif kind == "paper":
        stage = temporary / "paper-acquisition"
        stage.mkdir()
        incoming, origin = _paper_file(value, stage, temporary)
        digest = _digest(incoming)
    else:
        assert ffmpeg is not None
        incoming, origin = _video_file(value, temporary, ffmpeg)
        digest = origin["sha256"]
    if kind == "paper" and not _is_pdf(incoming):
        raise InputUnavailable("文件内容与 PDF 格式不符。请提供可读的论文 PDF。")
    kept = project_path(project_dir, f".source-cache/blobs/{digest}/{kind}.media")
    _keep_verified(incoming, kept, digest)
    origin = {**origin, "sha256": digest}
    write_json(index, {"key": key, "sha256": digest, "origin": origin})
    return kept, origin


def _path(value: str, suggestion: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_file():
        raise InputUnavailable(suggestion)
    return path.resolve()


def _public_url(value: str) -> str:
    parts = urlsplit(value)
    private_fields = {"auth", "authorization", "credential", "key", "sig", "signature", "token", "access_token"}
    query = [
        (key, item) for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in private_fields and not key.lower().startswith(("x-amz-", "x-goog-"))
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _https_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme.lower() != "https" or not parts.hostname or parts.username or parts.password:
        raise InputUnavailable("请提供可公开访问的 HTTPS 链接，或提供本地文件。")
    return value


class _HttpsRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _https_url(newurl))


def _download(url: str, target: Path, *, video: bool = False, referer: str | None = None) -> tuple[str, str]:
    headers = {
        "User-Agent": "Mozilla/5.0 Visual2PPT/1.0",
        "Accept": "video/*,application/octet-stream,*/*;q=0.1" if video else "application/pdf,text/html,*/*;q=0.1",
    }
    if referer:
        headers["Referer"] = referer
    request = Request(_https_url(url), headers=headers)
    try:
        with build_opener(_HttpsRedirect()).open(request, timeout=35) as response:
            resolved = _https_url(response.geturl())
            media_type = response.headers.get_content_type()
            if video and media_type in {"application/json", "text/html", "text/plain"}:
                raise InputUnavailable("链接返回网页或文本。请提供 B 站视频页、可下载的视频直链、本地视频或截图。")
            with target.open("wb") as output:
                shutil.copyfileobj(response, output, 1024 * 1024)
    except HTTPError as error:
        raise InputUnavailable(f"链接读取失败（HTTP {error.code}）。可改用公开镜像或提供本地文件。") from error
    except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
        raise InputUnavailable("链接未能下载。可改用公开镜像或提供本地文件。") from error
    return resolved, media_type


class _PaperLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pdf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = {key.lower(): value or "" for key, value in attrs}
        if tag == "meta" and (fields.get("name") or fields.get("property", "")).lower() in {"citation_pdf_url", "og:pdf"}:
            if fields.get("content"):
                self.pdf.insert(0, fields["content"])
        href = fields.get("href", "")
        if href and (
            (tag == "link" and fields.get("type") == "application/pdf")
            or (tag == "a" and urlsplit(href).path.lower().endswith(".pdf"))
        ):
            self.pdf.append(href)


def _arxiv_pdf(value: str) -> str | None:
    url = urlsplit(value)
    if url.hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        return None
    for prefix in ("/abs/", "/html/", "/pdf/"):
        if url.path.startswith(prefix):
            key = url.path.removeprefix(prefix).removesuffix(".pdf").rstrip("/")
            if _ARXIV_ID.fullmatch(key):
                return f"https://arxiv.org/pdf/{key}"
    return None


def _is_pdf(path: Path) -> bool:
    with path.open("rb") as content:
        return b"%PDF-" in content.read(1024)


def _paper_file(value: str, stored: Path, temporary: Path) -> tuple[Path, dict]:
    snapshot = stored / "paper.pdf"
    if not urlsplit(value).scheme.lower().startswith("http"):
        source = _path(value, "请提供公开论文链接或可读的本地 PDF。")
        shutil.copyfile(source, snapshot)
        return snapshot, {"label": source.name, "kind": "file"}
    requested = _https_url(value)
    direct = _arxiv_pdf(requested) or requested
    resolved, content_type = _download(direct, snapshot)
    if not _is_pdf(snapshot):
        if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
            raise InputUnavailable("链接没有返回公开 PDF。请提供 arXiv 链接、PDF 直链或本地公开全文。")
        parser = _PaperLinks()
        parser.feed(snapshot.read_text(encoding="utf-8", errors="replace"))
        candidate_path = temporary / "paper-candidate.pdf"
        for href in dict.fromkeys(parser.pdf):
            candidate = urljoin(resolved, href)
            try:
                candidate_url, _ = _download(candidate, candidate_path)
            except InputUnavailable:
                continue
            if _is_pdf(candidate_path):
                candidate_path.replace(snapshot)
                resolved = candidate_url
                break
        else:
            raise InputUnavailable("论文落地页没有可读取的公开 PDF。请提供开放全文或本地 PDF。")
    return snapshot, {"kind": "url", "url": _public_url(requested), "pdf_url": _public_url(resolved)}


def _caption_kind(caption: str) -> tuple[str, str] | None:
    match = _CAPTION.match(caption)
    if not match:
        return None
    label, number = match.groups()
    kind = "table" if label.lower() in {"table", "表"} else "figure"
    return kind, number


def _title(blocks, height: float) -> str | None:
    candidates = [line for block in blocks for line in block
                  if line.bbox[1] < height * 0.4 and len(line.text) >= 8
                  and not line.text.lower().startswith("arxiv:")]
    if not candidates:
        return None
    strongest = max(line.font_size for line in candidates)
    strongest_lines = [line for line in candidates if math.isclose(line.font_size, strongest, abs_tol=0.05)]
    title = " ".join(line.text for line in sorted(strongest_lines, key=lambda line: (line.bbox[1], line.bbox[0])))
    return title if len(title) <= 240 else None


def _block_bounds(lines) -> list[float]:
    return [round(operation(line.bbox[index] for line in lines), 2)
            for index, operation in enumerate((min, min, max, max))]


def _paper(record: dict, snapshot: Path, origin: dict, stored: Path, project_dir: Path) -> None:
    section = None
    text_parts = []
    try:
        with open_text(snapshot) as document:
            if not document.pages:
                raise PaperReadError("论文 PDF 没有可读取的页面。请提供可读副本。")
            record["origin"] = {**origin, "page_count": len(document.pages), "pdf_pipeline": PAPER_PIPELINE}
            metadata_title = str(document.metadata.get("Title") or document.metadata.get("title") or "").strip()
            if metadata_title:
                record["origin"].update(title=metadata_title, title_basis="pdf_metadata")
            for index, page in enumerate(document.pages, start=1):
                height, blocks = page_blocks(page)
                page.close()
                if index == 1 and not metadata_title and (title := _title(blocks, height)):
                    record["origin"].update(title=title, title_basis="first_page_largest_text_candidate")
                page_id = f"{record['id']}-p{index:03d}"
                page_text = "\n\n".join("\n".join(line.text for line in block) for block in blocks)
                record["evidence"].append({"id": page_id, "kind": "page", "locator": {"page": index}, "text": page_text})
                text_parts.append(f"## PDF p. {index}\n\n{page_text}")
                for block_index, block in enumerate(blocks, start=1):
                    section = _paper_block(record, page_id, index, block_index, block, section)
    except PaperReadError as error:
        raise InputUnavailable(str(error)) from error
    record["artifacts"].append({
        "path": snapshot.relative_to(project_dir).as_posix(), "kind": "paper_pdf", "sha256": origin["sha256"]
    })
    text_path = stored / "paper-text.md"
    text_path.write_text("\n\n".join(text_parts) + "\n", encoding="utf-8")
    record["artifacts"].append({"path": text_path.name, "kind": "paper_text"})
    if not any(item["text"] for item in record["evidence"]):
        record["warnings"] = ["PDF 页没有可提取文字。需要逐页实读后再用作事实来源。"]


def _paper_block(record, page_id, page_number, block_index, block, section):
    # Detect a heading or a caption even when the PDF layout combines it with adjacent text.
    headings = {}
    captions = {}
    for offset, line in enumerate(block):
        heading = line.text
        end = offset + 1
        if offset == 0 and len(block) >= 2 and re.fullmatch(_SECTION_NUMBER, heading):
            heading = f"{heading} {block[1].text}"
            end = 2
        if (offset == 0 or not headings) and len(heading) <= 100 and _SECTION.fullmatch(heading):
            headings[offset] = (heading, end)
        if caption := _caption_kind(line.text):
            captions[offset] = caption
    boundaries = sorted({*headings, *captions, len(block)})
    for offset, next_offset in zip(boundaries, boundaries[1:]):
        suffix = f"{block_index:02d}" if offset == 0 else f"{block_index:02d}-l{offset + 1:02d}"
        if offset in headings:
            section, end = headings[offset]
            record["evidence"].append({
                "id": f"{page_id}-section{suffix}", "kind": "section", "text": section,
                "locator": {"page": page_number, "section": section, "bbox_pt": _block_bounds(block[offset:end])},
            })
        if offset in captions:
            kind, number = captions[offset]
            caption_lines = block[offset:next_offset]
            locator = {"page": page_number, kind: number, "caption_bbox_pt": _block_bounds(caption_lines)}
            if section:
                locator["section"] = section
            record["evidence"].append({
                "id": f"{page_id}-{kind}{suffix}", "kind": kind, "locator": locator,
                "text": "\n".join(line.text for line in caption_lines),
            })
    return section


def _paper_box(box) -> tuple[float, float, float, float]:
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(
        not isinstance(coordinate, (int, float)) or isinstance(coordinate, bool)
        or not math.isfinite(coordinate) for coordinate in box
    ):
        raise ValueError("Paper image box requires four finite PDF coordinates")
    return tuple(float(item) for item in box)


def extract_paper_region(pdf_path: Path, page_number: int, box: list[float], output: Path) -> dict:
    """Export an author-verified figure/table rectangle in PDF page coordinates."""
    clip = _paper_box(box)
    render_page(pdf_path, page_number, output, scale=2, box=clip)
    return {"page": page_number, "bbox_pt": list(clip), "sha256": _digest(output)}


def _verified_paper_path(root: Path, source: dict) -> Path:
    raw = next((item for item in source.get("artifacts", []) if item["kind"] == "paper_pdf"), None)
    if raw is None:
        raise ValueError("Original paper bytes are needed to render a new paper image")
    path = project_path(root, raw["path"])
    digest = source["origin"]["sha256"]
    if not path.is_file() or _digest(path) != digest:
        raise ValueError("Original paper bytes differ from their source checkpoint")
    return path


def preview_paper_page(root: Path, source: dict, page_number: int) -> dict:
    """Materialize a single requested locator page without altering its source version."""
    path = _verified_paper_path(root, source)
    digest = source["origin"]["sha256"]
    if not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1:
        raise ValueError("Paper preview page must be a positive integer")
    cache = project_path(root, f".source-cache/previews/{digest}/{PAPER_RENDERER}/page-{page_number:04}.png")
    receipt = cache.with_suffix(".json")
    if cache.is_file() and receipt.is_file():
        try:
            artifact = read_json(receipt)
            if (artifact.get("paper_sha256") == digest and artifact.get("page") == page_number
                    and artifact.get("renderer") == PAPER_RENDERER and artifact.get("sha256") == _digest(cache)):
                return artifact
        except (OSError, ValueError, AttributeError):
            pass
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".preview-", dir=cache.parent) as ordinary_temporary:
        pending = Path(ordinary_temporary) / "preview.png"
        render_page(path, page_number, pending, scale=1.5)
        artifact = {"path": cache.relative_to(root.resolve()).as_posix(), "kind": "paper_page_preview",
                    "page": page_number, "paper_sha256": digest, "renderer": PAPER_RENDERER, "sha256": _digest(pending)}
        pending.replace(cache)
        write_json(receipt, artifact)
    return artifact


def materialize_paper_region(root: Path, source: dict, evidence_id: str, box: list[float]) -> dict:
    """Return an immutable paper image with its source and locator receipt."""
    evidence = next((item for item in source.get("evidence", []) if item["id"] == evidence_id), None)
    if evidence is None or not isinstance(evidence["locator"].get("page"), int):
        raise ValueError("Paper image requires evidence with a PDF page locator")
    path = _verified_paper_path(root, source)
    digest = source["origin"]["sha256"]
    locator = {"evidence_id": evidence_id, "paper_sha256": digest,
               "page": evidence["locator"]["page"], "bbox_pt": list(_paper_box(box)),
               "renderer": PAPER_RENDERER}
    relative = _paper_clip_path(locator)
    output = project_path(root, relative)
    metadata = output.with_suffix(".json")
    if output.is_file() and metadata.is_file():
        try:
            receipt = read_json(metadata)
            if receipt == {**locator, "path": relative, "sha256": _digest(output)}:
                return receipt
        except (OSError, ValueError):
            pass
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".clip-", dir=output.parent) as temporary:
        pending = Path(temporary) / "clip.png"
        result = extract_paper_region(path, locator["page"], locator["bbox_pt"], pending)
        receipt = {**locator, "path": relative, "sha256": result["sha256"]}
        pending.replace(output)
        write_json(metadata, receipt)
    return receipt


def _paper_clip_path(locator: dict) -> str:
    return f".source-cache/clips/{locator['paper_sha256']}/{fingerprint(locator)}.png"


def verify_source_image(root: Path, obj: dict, evidence: dict) -> None:
    expected_path = obj.get("path")
    if not expected_path:
        raise ValueError(f"Source image {obj['id']} is missing its file")
    path = project_path(root, expected_path)
    if not path.is_file():
        raise ValueError(f"Source image file missing for {obj['id']}: {expected_path}")
    digest = _digest(path)
    pairs = [evidence[identifier] for identifier in obj["evidence"]]
    for source, locator in pairs:
        if locator.get("path") == expected_path and any(
            item["path"] == expected_path and item["sha256"] == digest
            and item.get("page") == locator["locator"].get("page") for item in source["artifacts"]
        ):
            return
    receipt = obj.get("source_region")
    if not isinstance(receipt, dict) or receipt.get("path") != expected_path or receipt.get("sha256") != digest:
        raise ValueError(f"Source image {obj['id']} does not match its evidence or a verified PDF crop")
    for source, locator in pairs:
        if (source["kind"] != "paper" or locator["id"] != receipt.get("evidence_id")
                or locator["locator"].get("page") != receipt.get("page")
                or source["origin"].get("sha256") != receipt.get("paper_sha256")):
            continue
        try:
            box = list(_paper_box(receipt.get("bbox_pt")))
        except ValueError:
            continue
        if not 0 <= box[0] < box[2] or not 0 <= box[1] < box[3]:
            continue
        identity = {name: receipt[name] for name in ("evidence_id", "paper_sha256", "page")}
        identity["bbox_pt"] = box
        renderer = receipt.get("renderer")
        historical = renderer is None and "pdf_pipeline" not in source["origin"]
        if not historical:
            if renderer != PAPER_RENDERER:
                continue
            identity["renderer"] = renderer
        if receipt != {**identity, "path": _paper_clip_path(identity), "sha256": digest}:
            continue
        if any(item["kind"] == "paper_pdf" for item in source["artifacts"]):
            if historical:
                # An old pinned handoff cannot be pixel-reproduced by a different renderer.
                _verified_paper_path(root, source)
                return
            if materialize_paper_region(root, source, locator["id"], box) == receipt:
                return
        elif any(item["kind"] == "paper_pdf" and item.get("sha256") == receipt["paper_sha256"]
                 for item in source.get("deferred_artifacts", [])):
            return
    raise ValueError(f"Source image {obj['id']} crop provenance differs from its pinned paper")


def _image(record: dict, source: dict, stored: Path) -> None:
    origin = _path(source["value"], "请提供可读取的本地图片或截图。")
    snapshot = stored / "image.png"
    original_bytes = stored.parent / "original-image"
    try:
        shutil.copyfile(origin, original_bytes)
        with Image.open(original_bytes) as original:
            picture = ImageOps.exif_transpose(original)
            mode = "RGBA" if "A" in picture.getbands() or "transparency" in picture.info else "RGB"
            picture.convert(mode).save(snapshot)
            size = list(picture.size)
    except (OSError, Image.DecompressionBombError) as error:
        raise InputUnavailable("图片格式不可读取或图片已损坏。请另存为 PNG 或 JPG 后重试。") from error
    record["origin"] = {"kind": "file", "label": origin.name, "sha256": _digest(original_bytes)}
    record["artifacts"].append({"path": snapshot.name, "kind": "image", "size": size})
    record["evidence"].append({"id": f"{record['id']}-image", "kind": "image", "locator": {"image": 1}, "path": snapshot.name})


def _text(record: dict, source: dict, stored: Path) -> None:
    value = source["value"]
    if source.get("file"):
        origin = _path(value, "请提供可读取的 UTF-8 文本文件，或直接粘贴文字。")
        try:
            original = origin.read_bytes()
            value = original.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError as error:
            raise InputUnavailable("文本文件不是可识别的 UTF-8。请另存为 UTF-8 或粘贴正文。") from error
        record["origin"] = {"kind": "file", "label": origin.name, "sha256": hashlib.sha256(original).hexdigest()}
    else:
        record["origin"] = {"kind": "inline"}
    snapshot = stored / "source.txt"
    snapshot.write_text(value, encoding="utf-8")
    record["text"] = value
    record["artifacts"].append({"path": snapshot.name, "kind": "text"})
    record["evidence"].append({"id": f"{record['id']}-text", "kind": "text", "locator": {"text": 1}, "path": snapshot.name, "text": value})


def _run(command: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def _bilibili_progressive(url: str, temporary: Path, ffmpeg: str) -> Path:
    parts = urlsplit(url)
    if parts.hostname == "b23.tv":
        resolved, _ = _download(url, temporary / "bilibili-page.html")
        parts = urlsplit(resolved)
    video_id = re.match(r"^/video/(BV[A-Za-z0-9]{10}|av\d+)(?:/|$)", parts.path)
    if not video_id or parts.hostname not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        raise InputUnavailable("此 B 站地址不是公开 BV/av 视频页。")
    identifier = video_id.group(1)
    id_params = {"bvid": identifier} if identifier.startswith("BV") else {"aid": identifier[2:]}
    try:
        page = int(dict(parse_qsl(parts.query)).get("p", "1"))
    except ValueError as error:
        raise InputUnavailable("B 站分 P 页码无效。") from error
    page_url = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    response = temporary / "bilibili-response.json"

    def data(endpoint: str, parameters: dict) -> dict:
        _download(f"https://api.bilibili.com/{endpoint}?{urlencode(parameters)}", response, referer=page_url)
        try:
            result = json.loads(response.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InputUnavailable("公开 B 站接口没有返回可读取的播放信息。") from error
        if not isinstance(result, dict) or result.get("code") != 0 or not isinstance(result.get("data"), dict):
            raise InputUnavailable("公开 B 站接口未提供该视频的播放信息。")
        return result["data"]

    catalog = data("x/web-interface/view", id_params)
    part = next((item for item in catalog.get("pages", []) if item.get("page") == page), None)
    cid = part.get("cid") if part else catalog.get("cid") if page == 1 else None
    if not cid:
        raise InputUnavailable("B 站没有提供该分 P 的播放信息。")
    playback = data("x/player/playurl", {**id_params, "cid": cid, "qn": 32, "fnval": 0, "platform": "html5"})
    segments = playback.get("durl") or []
    if not segments:
        raise InputUnavailable("公开 B 站接口未提供可读取的 HTML5 视频。")
    files = []
    for index, segment in enumerate(segments, start=1):
        output = temporary / f"public-segment-{index:03d}.mp4"
        urls = [segment.get("url"), *(segment.get("backup_url") or [])]
        for media_url in dict.fromkeys(url for url in urls if url):
            try:
                _download(media_url, output, video=True, referer="https://www.bilibili.com/")
            except InputUnavailable:
                continue
            if output.stat().st_size:
                files.append(output)
                break
        else:
            raise InputUnavailable("公开 B 站视频的媒体文件获取失败。")
    if len(files) == 1:
        return files[0]
    listing = temporary / "public-video-list.txt"
    listing.write_text("".join(f"file '{file.name}'\n" for file in files), encoding="utf-8")
    joined = temporary / "public-video.mp4"
    try:
        result = _run([ffmpeg, "-nostdin", "-v", "error", "-f", "concat", "-safe", "1", "-i", str(listing),
                       "-map", "0:V:0", "-an", "-c:v", "copy", str(joined)], 45)
    except subprocess.TimeoutExpired as error:
        raise InputUnavailable("读取 B 站的分段视频超时。") from error
    if result.returncode or not joined.is_file():
        raise InputUnavailable("无法合成 B 站返回的分段视频。")
    return joined


def _video_file(value: str, temporary: Path, ffmpeg: str) -> tuple[Path, dict]:
    scheme = urlsplit(value).scheme.lower()
    if scheme not in {"http", "https"}:
        path = _path(value, "请提供可读取的本地视频、公开视频链接或截图。")
        return path, {"kind": "file", "label": path.name, "sha256": _digest(path)}
    url = _https_url(value)
    hostname = urlsplit(url).hostname or ""
    origin = {"kind": "url", "url": _public_url(url)}
    if hostname == "bilibili.com" or hostname.endswith(".bilibili.com") or hostname == "b23.tv":
        origin["platform"] = "bilibili"
        command = []
        installed_command = shutil.which("yt-dlp")
        if importlib.util.find_spec("yt_dlp"):
            command = [sys.executable, "-m", "yt_dlp"]
        elif installed_command:
            command = [installed_command]
        result = None
        if command:
            try:
                result = _run(command + [
                    "--ignore-config", "--no-playlist", "--no-progress", "--socket-timeout", "20",
                    "--retries", "0", "--extractor-retries", "1", "--no-mtime",
                    "--format", "bestvideo[height<=1080]/best[height<=1080]/bestvideo/best",
                    "--output", str(temporary / "video.%(ext)s"), "--", url,
                ], 150)
            except subprocess.TimeoutExpired:
                origin["yt_dlp_result"] = "timeout"
        paths = [path for path in temporary.glob("video.*") if path.is_file() and path.suffix not in {".part", ".ytdl"}]
        if result and result.returncode == 0 and len(paths) == 1:
            path = paths[0]
            origin["resolver"] = "yt-dlp"
        else:
            http = re.search(r"HTTP (?:Error )?(\d{3})\b", result.stderr) if result else None
            if http:
                origin["yt_dlp_result"] = f"HTTP {http.group(1)}"
            try:
                path = _bilibili_progressive(url, temporary, ffmpeg)
            except InputUnavailable as error:
                first_attempt = f"（yt-dlp {origin['yt_dlp_result']}）" if origin.get("yt_dlp_result") else ""
                raise InputUnavailable(f"未能读取公开 B 站视频{first_attempt}。{error} 可提供本地视频或指定截图。") from error
            origin["resolver"] = "bilibili-public-progressive"
    else:
        path = temporary / "video.media"
        _download(url, path, video=True)
        origin["platform"] = "direct"
    origin["sha256"] = _digest(path)
    return path, origin


def _positive(*values: object) -> float | None:
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number > 0:
            return number
    return None


def _probe(source: Path, ffprobe: str) -> tuple[float, float, dict]:
    try:
        result = _run([ffprobe, "-v", "error", "-select_streams", "V:0", "-show_format", "-show_streams", "-of", "json", str(source)], 30)
    except subprocess.TimeoutExpired as error:
        raise InputUnavailable("读取视频信息超时。请提供可播放的视频副本或截图。") from error
    if result.returncode:
        raise InputUnavailable("视频格式不可读取。可另存为 MP4 或提供截图。")
    probe = json.loads(result.stdout)
    if not probe.get("streams"):
        raise InputUnavailable("链接或文件不包含可读取的视频画面。请提供视频或截图。")
    stream = probe["streams"][0]
    container = probe.get("format", {})
    duration = _positive(stream.get("duration"), container.get("duration"))
    if duration is None:
        raise InputUnavailable("该视频没有可读取的时长信息。可另存为 MP4 或提供截图。")
    try:
        start = float(container.get("start_time", "0"))
    except ValueError:
        start = 0.0
    return duration, start, {"duration_seconds": round(duration, 3), "size": [stream["width"], stream["height"]], "codec": stream.get("codec_name")}


def _timestamp(value: object) -> float:
    try:
        parts = [float(part) for part in str(value).strip().split(":")]
        if len(parts) > 3 or any(not math.isfinite(part) or part < 0 for part in parts):
            raise ValueError
        if len(parts) > 1 and (any(not part.is_integer() for part in parts[:-1]) or any(part >= 60 for part in parts[1:])):
            raise ValueError
        return sum(part * 60 ** index for index, part in enumerate(reversed(parts)))
    except ValueError as error:
        raise ValueError(f"invalid video timestamp {value!r}; use seconds, MM:SS or HH:MM:SS") from error


def _scenes(ffmpeg: str, path: Path, duration: float) -> list[float]:
    scan = f"fps={min(4, max(0.5, 720 / duration)):.2f},scale=320:-2,select=gt(scene\\,0.24),showinfo"
    try:
        result = _run([ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-i", str(path), "-map", "0:V:0",
                       "-vf", scan, "-an", "-f", "null", "-"], 55)
    except subprocess.TimeoutExpired:
        return []
    return [float(item) for item in _FRAME_PTS.findall(result.stderr)] if result.returncode == 0 else []


def _frame(ffmpeg: str, video: Path, position: float, start: float, target: Path) -> tuple[float, str] | None:
    scale = "scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,showinfo"
    try:
        result = _run([ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-y", "-ss", f"{position:.6f}",
                       "-copyts", "-i", str(video), "-map", "0:V:0", "-vf", scale,
                       "-an", "-frames:v", "1", "-update", "1", str(target)], 28)
    except subprocess.TimeoutExpired:
        return None
    if result.returncode or not target.is_file() or not target.stat().st_size:
        return None
    actual = _FRAME_PTS.search(result.stderr)
    if actual:
        return round(max(0.0, float(actual.group(1)) - start), 3), "frame_pts"
    return round(position, 3), "seek"


def _difference(left: Image.Image, right: Image.Image) -> float:
    return sum(ImageStat.Stat(ImageChops.difference(left, right)).mean) / 3


def _automatic_candidates(duration: float, cuts: list[float], maximum: int) -> list[tuple[float, str]]:
    boundaries = [0.0, *(point for point in cuts if 0.0 < point < duration), duration]
    shots = sorted(zip(boundaries, boundaries[1:]), key=lambda interval: interval[1] - interval[0], reverse=True)
    representative = [(begin + (end - begin) * 0.5, "scene") for begin, end in shots[:maximum] if end - begin >= min(0.6, duration / 2)] if cuts else []
    uniform = [(duration * (index + 0.5) / maximum, "uniform") for index in range(maximum)]
    count = min(48, max(6, maximum * 2))
    additional = [(duration * (index + 0.5) / count, "uniform") for index in range(count)]
    chosen = []
    for position, reason in representative + uniform + additional:
        if all(abs(position - point) >= min(0.25, duration / max(1, count * 2)) for point, _ in chosen):
            chosen.append((position, reason))
    return chosen


def _video(record: dict, source: dict, stored: Path, temporary: Path, project_dir: Path, *, refresh: bool) -> None:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise InputUnavailable("当前环境缺少 FFmpeg 或 ffprobe。可提供代表性视频截图继续。")
    explicit = source.get("timestamps") or []
    maximum = source.get("max_frames", 6)
    if not isinstance(maximum, int) or isinstance(maximum, bool) or not 1 <= maximum <= 24:
        raise ValueError("max_frames must be an integer between 1 and 24")
    if not isinstance(explicit, list):
        raise ValueError("timestamps must be a list")
    strategy = source.get("sampling", "scene")
    if strategy not in {"scene", "uniform"}:
        raise ValueError("sampling must be scene or uniform")
    path, origin = _acquire_media(source, project_dir, temporary, ffmpeg=ffmpeg, refresh=refresh)
    duration, start, info = _probe(path, ffprobe)
    record["origin"] = {**origin, **info}
    cuts = []
    if explicit:
        candidates = [(position, "requested") for position in sorted({_timestamp(item) for item in explicit})]
        if candidates[-1][0] >= duration:
            raise InputUnavailable(f"指定时间点超出视频时长 {duration:.2f} 秒。请调整时间点或提供截图。")
    else:
        cuts = _scenes(ffmpeg, path, duration) if strategy == "scene" else []
        candidates = _automatic_candidates(duration, cuts, maximum)
    record["sampling"] = {"strategy": "requested" if explicit else strategy, "scene_cuts_seconds": [round(item, 3) for item in cuts]}
    selected: list[tuple[float, float, str, str, Path, Image.Image]] = []
    dark = None
    for index, (position, reason) in enumerate(candidates, start=1):
        trial = temporary / f"candidate-{index:03d}.png"
        pts = _frame(ffmpeg, path, position, start, trial)
        if pts is None:
            if explicit:
                raise InputUnavailable(f"未能读取 {position:g} 秒附近的视频帧。请调整时间或提供该画面的截图。")
            continue
        with Image.open(trial) as frame:
            reduced = frame.convert("RGB").resize((32, 18), Image.Resampling.LANCZOS)
        entry = (pts[0], position, pts[1], reason, trial, reduced)
        if not explicit:
            levels = ImageStat.Stat(reduced.convert("L"))
            if levels.mean[0] < 12 and levels.stddev[0] < 10:
                dark = dark or entry
                continue
            if any(_difference(reduced, previous[-1]) < 5 for previous in selected):
                continue
        selected.append(entry)
        if not explicit and len(selected) >= maximum:
            break
    if not selected and dark:
        selected.append(dark)
        record["warnings"] = ["自动抽帧只有低亮度画面。可提供具体时间点或截图供确认。"]
    if not selected:
        raise InputUnavailable("视频可读取但无法提取有效画面。请提供指定时间点、本地副本或截图。")
    for index, (position, requested, quality, reason, trial, _) in enumerate(sorted(selected, key=lambda entry: entry[0]), start=1):
        name = f"frame-{index:03d}.png"
        shutil.move(trial, stored / name)
        locator = {"timestamp_seconds": position}
        if origin.get("url"):
            locator["url"] = origin["url"]
        frame_id = f"{record['id']}-frame{index:03d}"
        frame = {"id": frame_id, "path": name, "timestamp_seconds": position, "locator": locator,
                 "requested_seconds": round(requested, 3), "timestamp_kind": quality, "selection_reason": reason}
        record["frames"].append(frame)
        record["artifacts"].append({"path": name, "kind": "video_frame"})
        record["evidence"].append({"id": frame_id, "kind": "video_frame", "path": name, "locator": locator})


def _store(record: dict, stored: Path, source_root: Path, project_dir: Path) -> None:
    content_key = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    artifact_digests = {path.name: _digest(path) for path in sorted(stored.iterdir())}
    content_key.update(json.dumps(artifact_digests, sort_keys=True).encode("utf-8"))
    destination = project_path(project_dir, (source_root / content_key.hexdigest()).relative_to(project_dir).as_posix())
    if not destination.exists():
        try:
            stored.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
    if stored.exists():
        for filename, expected in artifact_digests.items():
            _keep_verified(stored / filename, destination / filename, expected)
    for artifact in record["artifacts"]:
        if artifact["path"] in artifact_digests:
            artifact["sha256"] = artifact_digests[artifact["path"]]
    for group in ("artifacts", "evidence", "frames"):
        for item in record[group]:
            if item.get("path") in artifact_digests:
                item["path"] = (destination / item["path"]).relative_to(project_dir).as_posix()


def ingest_source(source: dict, project_dir: Path, *, refresh: bool = False) -> dict:
    """Resolve a declared content/reference input, or return an actionable missing-input record."""
    source_id, role, kind, value = (source.get(key) for key in ("id", "role", "kind", "value"))
    if not isinstance(source_id, str) or not _SOURCE_ID.fullmatch(source_id) or source_id.endswith(".") or _WINDOWS_RESERVED.match(source_id):
        raise ValueError("source ID must be a portable file name using letters, numbers, dashes, dots or underscores")
    if role not in {"content", "reference"} or kind not in _SOURCE_KINDS:
        raise ValueError("source role or kind is invalid")
    if kind == "video" and role != "reference":
        raise ValueError("video sources are only visual references in v1")
    if kind == "style" and role != "reference":
        raise ValueError("style instructions must use the reference role")
    if kind == "paper" and role != "content":
        raise ValueError("paper sources must use the content role; extract page images for visual references")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("source value must be nonempty text, a path or a URL")
    record = {"id": source_id, "role": role, "kind": kind, "status": "ready", "origin": {}, "artifacts": [], "evidence": [], "frames": []}
    if kind in {"paper", "video"}:
        parts = urlsplit(value)
        if parts.scheme.lower() in {"http", "https"} and parts.netloc and not (parts.username or parts.password):
            record["origin"] = {"kind": "url", "url": _public_url(value)}
    project_dir = Path(project_dir).resolve()
    source_root = project_path(project_dir, f"sources/{source_id}")
    source_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pending-", dir=source_root) as pending:
        temporary = Path(pending)
        stored = temporary / "stored"
        stored.mkdir()
        try:
            if kind == "image":
                _image(record, source, stored)
            elif kind == "paper":
                snapshot, origin = _acquire_media(source, project_dir, temporary, refresh=refresh)
                _paper(record, snapshot, origin, stored, project_dir)
            elif kind == "video":
                _video(record, source, stored, temporary, project_dir, refresh=refresh)
            else:
                _text(record, source, stored)
            if source.get("local_sha256") is not None and record["origin"].get("sha256") != source["local_sha256"]:
                raise InputUnavailable("来源在读取时发生变化。请重新准备来源。")
            _store(record, stored, source_root, project_dir)
        except InputUnavailable as error:
            return {**record, "status": "needs_input", "issue": str(error), "artifacts": [], "evidence": [], "frames": []}
    return record
