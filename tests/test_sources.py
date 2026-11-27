from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from reportlab.pdfgen.canvas import Canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "visual-to-ppt" / "scripts"))

from visual2ppt.sources import extract_paper_region, ingest_source, preview_paper_page
from visual2ppt import sources


def create_style_video(path: Path, *, short_shot_at: float = 4.125, short_shot_length: float = 0.75) -> None:
    lengths = [short_shot_at, short_shot_length, 12 - short_shot_at - short_shot_length]
    layouts = [
        "color=c=navy:s=320x180:r=24,drawbox=x=34:y=30:w=179:h=45:color=white:t=fill",
        "color=c=yellow:s=320x180:r=24,drawbox=x=30:y=30:w=260:h=120:color=black:t=fill",
        "color=c=white:s=320x180:r=24,drawbox=x=101:y=29:w=146:h=122:color=blue:t=fill",
    ]
    command = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for length, layout in zip(lengths, layouts):
        command.extend(["-f", "lavfi", "-i", f"{layout},trim=duration={length}"])
    command.extend(["-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0", "-c:v", "libx264", str(path)])
    subprocess.run(command, check=True, capture_output=True)


class SourceTests(unittest.TestCase):
    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.project = self.base / "project"

    def test_text_image_preserve_input_and_use_portable_locations(self):
        written = self.base / "讲稿.txt"
        written.write_text("桌面抓取\n三项关键结果", encoding="utf-8-sig")
        recipe = dict(id="script", role="content", kind="text", value=str(written), file=True)
        record = ingest_source(recipe, self.project)
        self.assertEqual(record, ingest_source(recipe, self.project))
        self.assertEqual(record["text"], "桌面抓取\n三项关键结果")
        self.assertEqual(record["origin"]["label"], written.name)
        self.assertTrue((self.project / record["artifacts"][0]["path"]).is_file())

        visual = self.base / "参考图.png"
        Image.new("RGBA", (32, 17), (100, 200, 30, 40)).save(visual)
        recipe = dict(id="layout", role="reference", kind="image", value=str(visual))
        record = ingest_source(recipe, self.project)
        with Image.open(self.project / record["artifacts"][0]["path"]) as image:
            self.assertEqual(image.getpixel((0, 0)), (100, 200, 30, 40))
        self.assertNotIn(str(self.base), str(record))

    def test_local_pdf_extracts_real_locators_and_explicit_figure_crop(self):
        paper = self._paper()
        record = ingest_source(dict(id="paper", role="content", kind="paper", value=str(paper)), self.project)
        self.assertEqual(record["origin"]["title"], "Slide layout study")
        self.assertEqual(record["origin"]["page_count"], 2)
        self.assertEqual(record["origin"]["pdf_pipeline"], "pdfplumber-pdfium-v1")
        evidence = [item for item in record["evidence"] if item["kind"] in {"figure", "table"}]
        self.assertEqual([(item["kind"], item["locator"]["page"]) for item in evidence], [("figure", 1), ("table", 2)])
        self.assertEqual(evidence[0]["locator"]["section"], "1 Experimental Layout")
        self.assertEqual(evidence[1]["locator"]["table"], "1")
        self.assertNotIn("path", evidence[0])
        self.assertFalse(any(item["kind"] == "paper_page_preview" for item in record["artifacts"]))
        preview = preview_paper_page(self.project, record, 1)
        self.assertTrue((self.project / preview["path"]).is_file())
        self.assertEqual(preview["renderer"], "pdfium-v1")
        self.assertEqual(preview, preview_paper_page(self.project, record, 1))
        region = self.base / "exact-figure.png"
        artifact = record["artifacts"][0]
        exact = extract_paper_region(self.project / artifact["path"], 1, [20, 128, 410, 315], region)
        self.assertEqual(exact["page"], 1)
        with Image.open(region) as cropped:
            self.assertEqual(cropped.size, (780, 374))
        with self.assertRaises(ValueError):
            extract_paper_region(paper, 3, [20, 128, 410, 315], region)

    def test_publisher_landing_page_maps_relative_pdf_and_separate_origins(self):
        paper = self._paper()

        def download(url, target, **_):
            if url.endswith("/case"):
                target.write_text('<meta name="citation_pdf_url" content="paper.pdf">', encoding="utf-8")
                return url, "text/html"
            self.assertEqual(url, "https://example.org/papers/paper.pdf")
            shutil.copyfile(paper, target)
            return url, "application/pdf"

        with patch("visual2ppt.sources._download", download):
            record = ingest_source(dict(id="paper", role="content", kind="paper", value="https://example.org/papers/case"), self.project)
        self.assertEqual(record["origin"]["url"], "https://example.org/papers/case")
        self.assertEqual(record["origin"]["pdf_url"], "https://example.org/papers/paper.pdf")

    def test_rotated_cropped_page_uses_display_coordinates_for_text_and_pixels(self):
        filename = self.base / "rotated.pdf"
        document = Canvas(str(filename), pagesize=(420, 330), invariant=True)
        document.setCropBox((80, 45, 300, 180))
        document.setPageRotation(90)
        document.setFillColorRGB(1, 0, 0)
        document.rect(110, 75, 40, 35, fill=1, stroke=0)
        document.setFillColorRGB(0, 0, 0)
        document.saveState()
        document.translate(180, 65)
        document.rotate(90)
        document.drawString(0, 0, "Figure 7: rotation")
        document.restoreState()
        document.drawString(10, 15, "Outside crop")
        document.save()

        record = ingest_source(dict(id="rot", role="content", kind="paper", value=str(filename)), self.project)
        self.assertEqual(record["status"], "ready", record.get("issue"))
        page, caption = record["evidence"]
        self.assertNotIn("Outside crop", page["text"])
        self.assertEqual(caption["locator"]["figure"], "7")
        x0, y0, x1, y1 = caption["locator"]["caption_bbox_pt"]
        self.assertAlmostEqual(x0, 20, delta=1)
        self.assertTrue(85 < y0 < y1 < 105 and x0 < x1 < 135)
        preview = preview_paper_page(self.project, record, 1)
        with Image.open(self.project / preview["path"]) as image:
            self.assertEqual(image.size, (203, 330))
        crop = self.base / "rotated-cut.png"
        extract_paper_region(filename, 1, [34.25, 36.5, 58.75, 62.25], crop)
        with Image.open(crop) as image:
            self.assertEqual(image.size, (50, 52))
            self.assertEqual(image.getpixel((25, 26)), (255, 0, 0))

    def test_password_damage_and_blank_pages_have_distinct_outcomes(self):
        encrypted = self.base / "encrypted.pdf"
        document = Canvas(str(encrypted), encrypt="fixture-password", invariant=True)
        document.drawString(10, 10, "Password fixture")
        document.save()
        result = ingest_source(dict(id="encrypted", role="content", kind="paper", value=str(encrypted)), self.project)
        self.assertEqual(result["status"], "needs_input")
        self.assertIn("密码", result["issue"])

        damaged = self.base / "damaged.pdf"
        damaged.write_bytes(b"%PDF-1.7\nMissing document body")
        result = ingest_source(dict(id="damaged", role="content", kind="paper", value=str(damaged)), self.project)
        self.assertEqual(result["status"], "needs_input")
        self.assertIn("损坏", result["issue"])

        blank = self.base / "blank.pdf"
        document = Canvas(str(blank), invariant=True)
        document.rect(10, 10, 40, 40, fill=1, stroke=0)
        document.save()
        result = ingest_source(dict(id="blank", role="content", kind="paper", value=str(blank)), self.project)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["evidence"][0]["text"], "")
        self.assertIn("没有可提取文字", result["warnings"][0])

    def test_missing_inputs_and_invalid_role_are_distinct(self):
        unavailable = ingest_source(dict(id="missing", role="reference", kind="image", value="missing-image"), self.project)
        self.assertEqual(unavailable["status"], "needs_input")
        self.assertTrue(unavailable["issue"])
        self.assertFalse(unavailable["artifacts"])
        with self.assertRaisesRegex(ValueError, "only visual references"):
            ingest_source(dict(id="video", role="content", kind="video", value="any"), self.project)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required for actual-frame test")
    def test_gets_requested_frames_and_reports_outside_media(self):
        video = self.base / "风格样片.mp4"
        create_style_video(video)
        parameters = dict(id="requested", role="reference", kind="video", value=str(video))
        record = ingest_source(dict(parameters, timestamps=["00:00:01.1", 4.5, 9.0]), self.project)
        self.assertEqual(record["status"], "ready")
        for frame, requested in zip(record["frames"], [1.1, 4.5, 9.0]):
            self.assertAlmostEqual(frame["timestamp_seconds"], requested, delta=0.06)
            self.assertEqual(frame["timestamp_kind"], "frame_pts")
            self.assertEqual(frame["selection_reason"], "requested")
            self.assertTrue((self.project / frame["path"]).is_file())
        self.assertEqual(ingest_source(dict(parameters, timestamps=[200]), self.project)["status"], "needs_input")
        with self.assertRaisesRegex(ValueError, "invalid video timestamp"):
            ingest_source(dict(parameters, timestamps=["01:61"]), self.project)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required for RSI test")
    def test_scene_sampling_recovers_brief_distinct_layout_missed_by_uniform(self):
        video = self.base / "rare-style.mp4"
        create_style_video(video)
        source = dict(id="rsi", role="reference", kind="video", value=str(video), max_frames=3)
        uniform = ingest_source(dict(source, sampling="uniform"), self.project)
        scene = ingest_source(dict(source, sampling="scene"), self.project)
        self.assertEqual([uniform["status"], scene["status"]], ["ready", "ready"])
        self.assertFalse(any(4.125 <= item["timestamp_seconds"] < 4.875 for item in uniform["frames"]))
        self.assertTrue(any(4.125 <= item["timestamp_seconds"] < 4.875 for item in scene["frames"]))
        self.assertEqual(len(scene["frames"]), 3)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required for platform fallback test")
    def test_bilibili_uses_public_progressive_fallback_and_correct_part(self):
        import json

        video = self.base / "platform-clip.mp4"
        create_style_video(video)
        real_run = sources._run

        def run(command, timeout):
            if "yt_dlp" in command:
                return subprocess.CompletedProcess(command, 1, "", "HTTP Error 567")
            return real_run(command, timeout)

        def download(url, target, **_):
            parts = urlsplit(url)
            if parts.hostname == "b23.tv":
                return "https://www.bilibili.com/video/BV1ZZAFzWEPJ/?p=2", "text/html"
            if parts.path.endswith("/view"):
                payload = {"cid": 1, "pages": [{"page": 1, "cid": 1}, {"page": 2, "cid": 410}]}
            elif parts.path.endswith("/playurl"):
                self.assertEqual(parse_qs(parts.query)["cid"], ["410"])
                payload = {"durl": [{"url": "https://cdn.example.org/video.mp4?token=example"}]}
            else:
                shutil.copyfile(video, target)
                return url, "video/mp4"
            target.write_text(json.dumps({"code": 0, "data": payload}), encoding="utf-8")
            return url, "application/json"

        with patch("visual2ppt.sources.importlib.util.find_spec", return_value=True), \
             patch("visual2ppt.sources._download", download), patch("visual2ppt.sources._run", run):
            source = dict(id="bili", role="reference", kind="video", value="https://b23.tv/test", timestamps=[2])
            record = ingest_source(source, self.project)
        self.assertEqual(record["status"], "ready")
        self.assertEqual(record["origin"]["resolver"], "bilibili-public-progressive")
        self.assertEqual(record["origin"]["yt_dlp_result"], "HTTP 567")
        self.assertNotIn("token=", str(record))
        self.assertEqual(record["frames"][0]["timestamp_seconds"], 2.0)

    def _paper(self) -> Path:
        filename = self.base / "paper.pdf"
        document = Canvas(str(filename), pagesize=(595, 842), invariant=True)
        document.setTitle("Slide layout study")
        document.setFont("Helvetica", 22)
        document.drawString(30, 842 - 50, "Slide layout study")
        heading = document.beginText(30, 842 - 100)
        heading.setFont("Helvetica", 14, leading=16)
        heading.textLines("1\nExperimental Layout")
        document.drawText(heading)
        document.setFillColorRGB(0.1, 0.45, 0.8)
        document.rect(25, 842 - 300, 345, 150, fill=1, stroke=0)
        document.setFillColorRGB(0, 0, 0)
        document.setFont("Helvetica", 11)
        document.drawString(30, 842 - 330, "Figure 2: source layout image")
        document.drawString(30, 842 - 380, "Figure 2 shows how this statement mentions a figure.")
        document.showPage()
        document.setFont("Helvetica", 11)
        document.drawString(30, 842 - 90, "Table 1: measured data")
        document.save()
        return filename


if __name__ == "__main__":
    unittest.main()
