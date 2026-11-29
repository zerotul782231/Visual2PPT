"""Create the original Visual2PPT quickstart inputs and optional example draft."""

import argparse
import json
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


PALETTE = {"paper": "#F4F4EE", "deep": "#172F2B", "green": "#17564B",
           "mint": "#DCE9DF", "muted": "#4E655E", "accent": "#DDF27C", "border": "#C4D6CB"}


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def reference(path):
    image = Image.new("RGB", (1600, 900), PALETTE["paper"])
    draw = ImageDraw.Draw(image)
    font_root = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    sizes = (24, 30, 78)
    try:
        fonts = {size: ImageFont.truetype(str(font_root / "msyh.ttc"), size) for size in sizes}
        header, title = "FIELD NOTES   /   参考视觉", "以空间为线索"
        subtitle, callout = "深绿标题、留白、等比媒体框。", "将重点放进浅绿卡片"
    except OSError:
        fonts = {size: ImageFont.load_default(size=size) for size in sizes}
        header, title = "FIELD NOTES   /   VISUAL REFERENCE", "Start with space"
        subtitle, callout = "Forest green, open space and proportional media.", "Use a light green callout."
    draw.rounded_rectangle((65, 51, 1535, 850), radius=28, outline=PALETTE["border"], width=3)
    draw.text((92, 85), header, fill=PALETTE["green"], font=fonts[24])
    draw.line((92, 141, 1508, 141), fill=PALETTE["border"], width=2)
    draw.text((92, 232), title, fill=PALETTE["deep"], font=fonts[78])
    draw.text((96, 393), subtitle, fill=PALETTE["muted"], font=fonts[30])
    draw.rounded_rectangle((94, 562, 649, 694), radius=18, fill=PALETTE["mint"])
    draw.text((123, 596), callout, fill=PALETTE["green"], font=fonts[30])
    draw.rounded_rectangle((785, 181, 1508, 760), radius=26, fill=PALETTE["green"])
    for x in range(831, 1470, 72):
        draw.line((x, 211, x, 723), fill="#387160", width=1)
    for y in range(216, 725, 72):
        draw.line((819, y, 1470, y), fill="#387160", width=1)
    draw.arc((950, 273, 1350, 661), 12, 342, fill=PALETTE["accent"], width=6)
    draw.ellipse((1092, 409, 1200, 517), outline=PALETTE["accent"], width=5)
    draw.text((94, 798), "VISUAL REFERENCE", fill=PALETTE["green"], font=fonts[24])
    image.save(path)


def illustration(path):
    """Draw the supplied scene with geometric shapes and no external assets."""
    image = Image.new("RGB", (920, 710), PALETTE["green"])
    draw = ImageDraw.Draw(image)
    for offset in range(-470, 1200, 53):
        draw.line((offset, 0, offset + 410, 710), fill="#2B6B5C", width=2)
        draw.line((offset + 410, 0, offset, 710), fill="#2B6B5C", width=2)
    floor = [(111, 503), (430, 298), (812, 459), (485, 660)]
    draw.polygon([(x, y + 28) for x, y in floor], fill="#103E37")
    draw.polygon(floor, fill="#D9E7C9")
    draw.line(floor + [floor[0]], fill="#F0F4D5", width=5)
    for index in range(1, 6):
        left = (111 + round(index * 53), 503 - round(index * 34))
        draw.line((*left, left[0] + 375, left[1] + 156), fill="#AFCAB0", width=2)
    for x, y in ((332, 410), (382, 450), (549, 360), (598, 389)):
        draw.line((x, y, x, y + 94), fill="#7A593C", width=14)
    table = [(286, 355), (493, 229), (637, 293), (428, 418)]
    draw.polygon([(x, y + 24) for x, y in table], fill="#A98153")
    draw.polygon(table, fill="#E2C28B")
    draw.line(table + [table[0]], fill="#F3DAA5", width=5)
    draw.polygon([(362, 315), (417, 283), (467, 305), (411, 340)], fill="#A2BDA3")
    draw.polygon([(411, 340), (467, 305), (467, 329), (411, 363)], fill="#759785")
    draw.polygon([(362, 315), (411, 340), (411, 363), (362, 337)], fill="#8CAC94")
    draw.ellipse((483, 453, 667, 563), fill="#6D9B82")
    draw.rounded_rectangle((494, 400, 653, 530), 40, fill="#233F39")
    draw.rounded_rectangle((479, 385, 665, 493), 45, fill="#F1ECD1")
    draw.rounded_rectangle((520, 398, 620, 443), 18, fill="#406758")
    draw.ellipse((544, 413, 554, 423), fill=PALETTE["accent"])
    draw.ellipse((585, 413, 595, 423), fill=PALETTE["accent"])
    draw.rounded_rectangle((532, 470, 613, 480), 5, fill=PALETTE["accent"])
    for x, y in ((147, 434), (710, 416), (684, 547)):
        draw.ellipse((x, y, x + 28, y + 16), outline="#5C8D78", width=3)
    image.save(path)


def text(id_, value, box, size=20, **style):
    return {"id": id_, "type": "text", "text": value, "box": box,
            "style": {"font": "Microsoft YaHei", "font_size": size, "color": PALETTE["deep"],
                      "valign": "center", **style}}


def block(id_, box, fill, *, kind="roundRect", stroke=None):
    style = {"fill": fill, "radius_px": 16}
    if stroke:
        style.update(stroke=stroke, stroke_width=1)
    return {"id": id_, "type": "shape", "kind": kind, "box": box, "style": style}


def heading(prefix, title, subtitle):
    return [
        text(prefix + "-section", subtitle, [86, 46, 1428, 41], 18, color=PALETTE["green"], bold=True),
        block(prefix + "-divider", [86, 112, 1428, 3], PALETTE["border"], kind="rect"),
        text(prefix + "-title", title, [86, 136, 1428, 92], 33, bold=True),
    ]


def draft():
    source = ["demo-content-text"]
    open_page = [
        text("cover-kicker", "FIELD NOTES   /   场景资产管理", [86, 49, 1428, 45],
             19, color=PALETTE["green"], bold=True),
        block("cover-divider", [86, 122, 1428, 3], PALETTE["border"], kind="rect"),
        text("cover-title", "把室内任务拆成\n可替换的场景资产", [82, 160, 670, 248], 39, bold=True),
        text("cover-body", "先记录布局关系，再绑定资产来源。\n局部替换时，只复核受影响的对象。",
             [88, 418, 663, 123], 20, color=PALETTE["muted"]),
        block("cover-callout", [85, 593, 636, 126], PALETTE["mint"]),
        text("cover-emphasis", "场景关系   /   资产清单   /   局部复核", [113, 622, 585, 68], 18,
             color=PALETTE["green"], bold=True),
        block("cover-media-frame", [775, 149, 739, 605], PALETTE["green"]),
        {
            "id": "cover-robot-image", "type": "image", "box": [795, 173, 699, 552], "fit": "cover",
            "path": "illustration.png",
        },
        text("cover-art-note", "原创示意图 · 非实验画面", [790, 762, 680, 39], 14, color=PALETTE["green"]),
        text("cover-footer", "VISUAL2PPT   /   SYNTHETIC DEMO", [86, 790, 630, 47], 14,
             color=PALETTE["green"]),
    ]
    method_page = heading("method", "三个检查点把设计与换图连起来", "WORKFLOW   /   处理流程")
    for i, (title, description) in enumerate((
        ("确认布局", "记录房间区域、通道与任务目标"),
        ("登记资产", "关联对象身份、素材来源和位置"),
        ("复核修改", "替换资产后复核遮挡与关系"),
    )):
        x = 88 + i * 491
        method_page += [
            block(f"method-card-{i}", [x, 281, 430, 269], PALETTE["mint"]),
            text(f"method-number-{i}", f"0{i+1}", [x + 27, 304, 372, 51], 18, color=PALETTE["green"]),
            text(f"method-card-title-{i}", title, [x + 27, 368, 372, 66], 24, bold=True),
            text(f"method-card-body-{i}", description, [x + 27, 442, 372, 77], 16,
                 color=PALETTE["muted"]),
        ]
        if i < 2:
            method_page += [block(f"method-arrow-{i}", [x + 439, 397, 43, 30], PALETTE["green"],
                                  kind="rightArrow")]
    method_page += [
        text("method-note", "合成验证数据只用于检查对象编辑。", [86, 595, 882, 62], 18,
             color=PALETTE["muted"]),
        text("method-footer", "流程节点和连接箭头可以独立编辑", [86, 781, 1428, 53], 15,
             color=PALETTE["green"]),
    ]
    results_page = heading("results", "表格和图表的数据可以单独编辑", "EDITABILITY   /   合成数据")
    for id_, chart_type, values, x in (
        ("data-column", "column", [2, 4, 6], 86), ("data-line", "line", [1, 3, 5], 821),
    ):
        results_page.append({"id": id_, "type": "chart", "box": [x, 260, 678, 329], "chart_type": chart_type,
                             "category_axis": {"tick_font_size": 11},
                             "value_axis": {"min": 0, "max": 6, "major_unit": 2, "tick_font_size": 11},
                             "data": {"categories": ["A", "B", "C"],
                                      "series": [{"name": "合成读数", "values": values, "color": PALETTE["green"]}]}})
    results_page += [
        {"id": "data-table", "type": "table", "box": [86, 634, 1428, 122],
         "style": {"font_size": 15, "valign": "center", "align": "center",
                   "fill": "#F1F6EF", "stroke": PALETTE["border"], "stroke_width": 0.6},
         "cells": [
            [{"text": value, "style": {"fill": PALETTE["mint"], "bold": True}}
             for value in ["样本", "A", "B", "C"]],
            ["柱状图", "2", "4", "6"], ["折线图", "1", "3", "5"],
         ]},
        text("results-footer", "合成数据用于演示 WPS 原生表格和图表编辑", [86, 781, 1428, 52],
             15, color=PALETTE["green"]),
    ]
    for obj in (*open_page, *method_page, *results_page):
        if obj["type"] in {"text", "chart", "table", "equation"}:
            obj["evidence"] = source
    return {"schema_version": 1, "title": "可替换的场景资产", "canvas": {"width": 1600, "height": 900},
            "style": {"description": "森林绿与纸白、粗标题、浅绿卡片、宽图框与细分隔线",
                      "source_ids": ["demo-style"], "palette": PALETTE},
            "slides": [{"id": id_, "title": title, "background": PALETTE["paper"], "objects": objects}
                       for id_, title, objects in (
                           ("cover", "把室内任务拆成可替换的场景资产", open_page),
                           ("method", "三个检查点把设计与换图连起来", method_page),
                           ("results", "表格和图表的数据可以单独编辑", results_page),
                       )]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the demo inputs")
    parser.add_argument("--inputs-only", action="store_true", help="Omit the prepared draft for a fresh Codex task")
    args = parser.parse_args()
    root = args.output.resolve()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        parser.error(f"Choose a new demo directory: {root}")
    reference(root / "style-reference.png")
    illustration(root / "illustration.png")
    brief = (
        "为课程展示制作 3 页简体中文、16:9、可在 WPS 二次编辑的幻灯片，主题为室内场景资产管理。\n"
        "封面解释为何把室内任务拆成可替换的场景资产。使用 illustration.png 作为可独立替换的原创示意图，"
        "标明它非实验画面。第二页呈现确认布局、登记资产、复核修改三个检查点和流程关系。"
        "第三页用可编辑柱状图、折线图和原生表格呈现合成样本 A、B、C。"
        "柱状图数据为 2、4、6，折线图数据为 1、3、5，清楚标注为合成数据。"
        "采用 style-reference.png 的纸白背景、深绿标题、浅绿卡片、细分隔线和留白。"
        "文字、形状和数据对象应保留原生编辑能力。使用现有示意图，无需额外生成图片或公式。\n"
    )
    (root / "brief.txt").write_text(brief, encoding="utf-8")
    write(root / "request.json", {
        "schema_version": 1, "title": "可替换的场景资产",
        "presentation_preferences": {"priority": "quality_first", "change_scope": "within_slide", "animation": "none"},
        "sources": [
            {"id": "demo-content", "role": "content", "kind": "text", "file": True, "value": "brief.txt"},
            {"id": "demo-style", "role": "reference", "kind": "image", "value": "style-reference.png"},
        ],
    })
    if not args.inputs_only:
        write(root / "draft.json", draft())
    print(root)


if __name__ == "__main__":
    main()
