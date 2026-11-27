"""Optional text and raster adapters for portable PDF evidence."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from math import ceil, floor, isfinite
from pathlib import Path


PAPER_PIPELINE = "pdfplumber-pdfium-v1"
PAPER_RENDERER = "pdfium-v1"
Box = tuple[float, float, float, float]


class PaperReadError(ValueError):
    """A paper could not be read or rendered by the optional PDF adapter."""


@dataclass(frozen=True)
class TextLine:
    text: str
    bbox: Box
    font_size: float


@contextmanager
def open_text(path: Path):
    try:
        import pdfplumber
        from pdfminer.pdfdocument import PDFPasswordIncorrect
        from pdfminer.psparser import PSException
        from pdfplumber.utils.exceptions import PdfminerException
    except ImportError as error:
        raise PaperReadError("当前环境缺少 pdfplumber，无法提取论文证据。请安装论文输入依赖。") from error
    try:
        # Supply LAParams so each page exposes deterministic groups of text lines.
        with pdfplumber.open(path, laparams={"boxes_flow": None}) as document:
            yield document
    except (PdfminerException, PSException) as error:
        cause = error.args[0] if isinstance(error, PdfminerException) and error.args else error
        if isinstance(cause, PDFPasswordIncorrect):
            raise PaperReadError("论文 PDF 有密码。请提供可读副本。") from error
        raise PaperReadError("论文 PDF 已损坏或无法读取。请提供可读副本。") from error


def _crop_in_media(page) -> Box:
    """Map the PDF crop box to the rotated media box, with a top-left origin."""
    media = page.page_obj.mediabox
    crop = page.page_obj.cropbox
    x0, y0, x1, y1 = media
    width, height = x1 - x0, y1 - y0
    left, right = sorted((crop[0], crop[2]))
    bottom, top = sorted((crop[1], crop[3]))
    left, right = max(0, left - x0), min(width, right - x0)
    bottom, top = max(0, bottom - y0), min(height, top - y0)
    if left >= right or bottom >= top:
        raise PaperReadError("论文 PDF 的页面裁切边界无效。请提供可读副本。")
    if page.rotation == 90:
        return bottom, left, top, right
    if page.rotation == 180:
        return width - right, bottom, width - left, top
    if page.rotation == 270:
        return height - top, width - right, height - bottom, width - left
    return left, height - top, right, height - bottom


def page_blocks(page) -> tuple[float, list[list[TextLine]]]:
    """Return the visible page height and sorted blocks in display coordinates."""
    from pdfminer.layout import LTAnno, LTChar, LTFigure, LTTextBox, LTTextLine

    page.pdf.laparams.detect_vertical = page.rotation in {90, 270}
    frame = page.layout
    left, top, right, bottom = _crop_in_media(page)
    width, height = right - left, bottom - top
    blocks = []

    def relative_box(item):
        x0, y0, x1, y1 = item.bbox
        return x0 - left, frame.height - y1 - top, x1 - left, frame.height - y0 - top

    def intersects(box):
        return 0 < box[2] and 0 < box[3] and box[0] < width and box[1] < height

    def visit(group):
        for item in group:
            if isinstance(item, LTFigure):
                visit(item)
                continue
            if not isinstance(item, LTTextBox):
                continue
            lines = []
            for line in item:
                if not isinstance(line, LTTextLine):
                    continue
                x0, y0, x1, y1 = relative_box(line)
                if not intersects((x0, y0, x1, y1)):
                    continue
                bbox = max(0, x0), max(0, y0), min(width, x1), min(height, y1)
                if bbox == (x0, y0, x1, y1):
                    text = line.get_text().strip()
                else:
                    text = "".join(
                        char.get_text() for char in line if isinstance(char, LTAnno)
                        or (isinstance(char, LTChar) and intersects(relative_box(char)))
                    ).strip()
                if not text:
                    continue
                size = max((char.size for char in line if isinstance(char, LTChar)), default=0.0)
                lines.append(TextLine(text, bbox, float(size)))
            if lines:
                blocks.append(lines)

    visit(frame)
    blocks.sort(key=lambda block: (min(line.bbox[1] for line in block), min(line.bbox[0] for line in block)))
    return height, blocks


def render_page(path: Path, page_number: int, output: Path, *, scale: float, box: Box | None = None) -> None:
    """Rasterize one visible page or a rectangle in its top-left PDF coordinates."""
    try:
        import pypdfium2
    except ImportError as error:
        raise PaperReadError("当前环境缺少 pypdfium2，无法渲染论文页面。请安装论文输入依赖。") from error
    if not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1:
        raise ValueError("paper locator page is out of range")
    try:
        with pypdfium2.PdfDocument(path) as document:
            if page_number > len(document):
                raise ValueError("paper locator page is out of range")
            with closing(document[page_number - 1]) as page:
                crop = (0, 0, 0, 0)
                if box is not None:
                    x0, y0, x1, y1 = box
                    width, height = page.get_size()
                    if not (all(isfinite(value) for value in box) and
                            0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                        raise ValueError("paper locator box must be inside the PDF page")
                    # Select all pixels touched by the locator, including fractional edges.
                    removed = (floor(x0 * scale), ceil(height * scale) - ceil(y1 * scale),
                               ceil(width * scale) - ceil(x1 * scale), floor(y0 * scale))
                    crop = tuple(count / scale for count in removed)
                with closing(page.render(scale=scale, crop=crop, draw_annots=True)) as bitmap:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    bitmap.to_pil().convert("RGB").save(output, format="PNG")
    except pypdfium2.PdfiumError as error:
        raise PaperReadError("论文 PDF 页面无法渲染。请提供可读副本。") from error
