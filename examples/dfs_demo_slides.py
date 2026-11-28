"""Original DFS artwork shared by the reference video and native slides."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from inspect import getsource

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.util import Inches, Pt


WIDTH, HEIGHT = 1280, 720
PAPER, WHITE, INK, MUTED = "#F7F5EF", "#FFFFFF", "#142F31", "#435B5B"
DARK, TEAL, MINT, LIME = "#153D3A", "#076C63", "#DCEDE7", "#DFFA83"
EDGE, SOFT = "#435D5D", "#B8D0C9"
GRAPH = dict(A="BC", B="ADE", C="AF", D="B", E="BF", F="CE")


def dfs(graph, start):
    seen, order = set(), []

    def visit(node):
        seen.add(node)
        order.append(node)
        for neighbor in graph[node]:
            if neighbor not in seen:
                visit(neighbor)

    visit(start)
    return order


@dataclass
class Page:
    background: str = PAPER
    art: list[tuple] = field(default_factory=list)

    def rect(self, box, fill, *, border=None):
        self.art.append(("rect", box, fill, border))

    def circle(self, x, y, size, fill, border):
        self.art.append(("circle", (x - size // 2, y - size // 2, size, size), fill, border))

    def line(self, a, b, color=EDGE, width=3):
        self.art.append(("line", a, b, color, width))

    def text(self, value, box, size, *, color=INK, bold=False, center=False, mono=False, name=None):
        self.art.append(("text", value, box, size, color, bold, center, mono, name))

    def heading(self, title, detail):
        self.text(title, (80, 58, 1130, 70), 57, bold=True)
        self.text(detail, (82, 145, 1106, 43), 27, color=MUTED)

    def footer(self, sentence, dark=False):
        self.line((81, 631), (1199, 631), "#53827D" if dark else SOFT, 2)
        self.text(sentence, (81, 652, 1118, 40), 24, color=WHITE if dark else MUTED)


def draw_graph(page, coords, *, active=(), bright=False):
    for src in coords:
        for dst in GRAPH[src]:
            if dst in coords and src < dst:
                emphasis = src in active and dst in active
                page.line(coords[src], coords[dst], LIME if bright and emphasis else TEAL if emphasis else EDGE,
                          7 if emphasis else 3)
    for node, (x, y) in coords.items():
        fill = LIME if node in active else DARK if bright else WHITE
        border = LIME if node in active else SOFT if bright else EDGE
        page.circle(x, y, 76, fill, border)
        page.text(node, (x - 32, y - 24, 64, 48), 29,
                  color=WHITE if bright and node not in active else INK,
                  bold=True, center=True)


def opener():
    page = Page(DARK)
    page.text("Depth-first", (78, 193, 593, 97), 77, color=WHITE, bold=True)
    page.text("search", (78, 282, 585, 96), 77, color=WHITE, bold=True)
    page.text("Follow one branch as far as it goes.", (82, 414, 548, 55), 28, color=MINT)
    page.rect((684, 107, 519, 464), "#224B47", border="#52756E")
    draw_graph(page, {"A": (767, 326), "B": (935, 222), "D": (1106, 222), "C": (935, 434), "F": (1106, 434)},
               active="ABD", bright=True)
    page.footer("DFS explores an unvisited neighbor before trying the next one.", dark=True)
    return page


def backtrack():
    page = Page()
    page.heading("When a branch ends", "From D, the only neighbor is B. B has already been visited.")
    page.rect((80, 211, 629, 379), WHITE, border=SOFT)
    draw_graph(page, {"A": (170, 403), "B": (370, 403), "D": (594, 311), "E": (594, 491)},
               active="ABD")
    page.rect((737, 211, 462, 379), MINT)
    page.text("Call stack", (773, 247, 382, 49), 36, bold=True)
    page.text("At D     [A, B, D]", (773, 318, 380, 43), 27, mono=True)
    page.text("Back    [A, B]", (773, 378, 380, 43), 27, mono=True)
    page.rect((770, 468, 394, 76), LIME)
    page.text("Next visit: E", (794, 482, 338, 48), 31, bold=True, name="next-visit")
    page.footer("Return to B and resume its neighbor list.")
    return page


def rules():
    page = Page()
    page.heading("The three DFS steps", "Check neighbors in a fixed order so the walk is reproducible.")
    cards = (("Mark", "Record this vertex\nas visited."),
             ("Go deeper", "Visit the next\nunvisited neighbor."),
             ("Backtrack", "Return when no new\nneighbor remains."))
    for index, (title, detail) in enumerate(cards):
        x = 80 + 380 * index
        page.rect((x, 219, 360, 334), MINT if index == 1 else WHITE, border=SOFT)
        page.line((x + 28, 264), (x + 80, 264), TEAL, 6)
        page.text(title, (x + 27, 295, 307, 59), 39, bold=True)
        page.text(detail, (x + 27, 387, 307, 103), 29, color=MUTED)
    page.footer("Marking on entry stops cycles from repeating the same visit.")
    return page


def implementation():
    page = Page()
    page.heading("DFS in Python", "The recursive call keeps your place in the current list of neighbors.")
    page.rect((80, 209, 694, 395), DARK)
    page.text(getsource(dfs).rstrip(), (110, 232, 633, 350), 21, mono=True, color=WHITE, name="python-code")
    page.rect((804, 209, 395, 395), MINT)
    page.text("Example input", (833, 244, 342, 52), 33, bold=True)
    page.text("A: B C   B: A D E\nC: A F   D: B\nE: B F   F: C E", (834, 320, 339, 136), 23, mono=True)
    page.text("Start at A", (835, 484, 315, 55), 28, bold=True)
    page.footer("Use an empty neighbor list for any isolated vertex.")
    return page


def verification():
    page = Page(DARK)
    page.text("Read the visit order", (78, 67, 1122, 94), 62, color=WHITE, bold=True)
    page.text("Starting at A and checking neighbors alphabetically gives this walk.", (82, 165, 1116, 56),
              28, color=MINT)
    for index, node in enumerate("ABDEFC"):
        x = 166 + 190 * index
        if index:
            page.line((x - 142, 348), (x - 49, 348), LIME, 3)
        page.circle(x, 348, 96, LIME, LIME)
        page.text(node, (x - 42, 316, 84, 64), 39, bold=True, center=True)
    page.text("A different neighbor order can produce a different DFS walk.", (81, 469, 1118, 50), 27, color=MINT)
    page.footer("With adjacency lists, DFS takes O(V + E) time on the reachable component.", dark=True)
    return page


@lru_cache
def bitmap_font(size, bold, mono):
    for name in (("consola.ttf", "DejaVuSansMono.ttf") if mono else
                 ("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else
                 ("arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def draw_reference(page, path):
    image = Image.new("RGB", (WIDTH, HEIGHT), page.background)
    draw = ImageDraw.Draw(image)
    for kind, *args in page.art:
        if kind == "text":
            value, (x, y, w, h), size, color, bold, center, mono, _ = args
            font = bitmap_font(size, bold, mono)
            if "\n" in value:
                rows = value.splitlines()
                spacing = round(size * 1.27)
                top = y + (h - spacing * (len(rows) - 1)) // 2
                for index, row in enumerate(rows):
                    draw.text((x, top + index * spacing), row, fill=color, font=font, anchor="lm")
            else:
                draw.text((x + w // 2 if center else x, y + h // 2), value, fill=color, font=font,
                          anchor="mm" if center else "lm")
        elif kind == "line":
            a, b, color, width = args
            draw.line((a, b), fill=color, width=width)
        else:
            (x, y, w, h), fill, border = args
            fn = draw.ellipse if kind == "circle" else draw.rectangle
            fn((x, y, x + w, y + h), fill=fill, outline=border, width=2)
    image.save(path)


def rgb(color):
    return RGBColor.from_string(color.lstrip("#"))


def unit(px):
    return Inches(px / 96)


def native_text(slide, value, box, size, color, bold, center, mono, name):
    shape = slide.shapes.add_textbox(*map(unit, box))
    if name:
        shape.name = name
    frame = shape.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.word_wrap = False
    frame.text = value
    for paragraph in frame.paragraphs:
        paragraph.alignment = PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
        paragraph.space_before = paragraph.space_after = Pt(0)
        paragraph.line_spacing = Pt(size * 0.94)
        paragraph.font.name = "Consolas" if mono else "Arial"
        paragraph.font.size = Pt(size * 0.75)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = rgb(color)
    if name == "next-visit":
        appear_on_click(slide, shape.shape_id)


def appear_on_click(slide, shape_id):
    # PresentationML Appear is a click effect that sets the target's visibility.
    timing = f"""
    <p:timing xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
      <p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">
        <p:childTnLst><p:seq concurrent="1" nextAc="seek">
          <p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst><p:par><p:cTn id="3" fill="hold">
            <p:stCondLst><p:cond delay="indefinite"/></p:stCondLst>
            <p:childTnLst><p:par><p:cTn id="4" fill="hold">
              <p:stCondLst><p:cond delay="0"/></p:stCondLst>
              <p:childTnLst><p:par>
                <p:cTn id="5" presetID="1" presetClass="entr" presetSubtype="0" fill="hold" grpId="0"
                        nodeType="clickEffect">
                  <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                  <p:childTnLst><p:set><p:cBhvr>
                    <p:cTn id="6" dur="1" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>
                    <p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl>
                    <p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst>
                  </p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set></p:childTnLst>
                </p:cTn>
              </p:par></p:childTnLst>
            </p:cTn></p:par></p:childTnLst>
          </p:cTn></p:par></p:childTnLst></p:cTn>
          <p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>
          <p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>
        </p:seq></p:childTnLst>
      </p:cTn></p:par></p:tnLst>
      <p:bldLst><p:bldP spid="{shape_id}" grpId="0"/></p:bldLst>
    </p:timing>
    """
    slide._element.append(parse_xml(timing))


def presentation(pages):
    deck = Presentation()
    deck.slide_width, deck.slide_height = unit(WIDTH), unit(HEIGHT)
    for page in pages:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = rgb(page.background)
        for kind, *args in page.art:
            if kind == "text":
                native_text(slide, *args)
            elif kind == "line":
                (x, y), (xx, yy), color, width = args
                shape = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *map(unit, (x, y, xx, yy)))
                shape.line.color.rgb = rgb(color)
                shape.line.width = Pt(width * 0.75)
            else:
                box, fill, border = args
                shape_type = MSO_SHAPE.OVAL if kind == "circle" else MSO_SHAPE.RECTANGLE
                shape = slide.shapes.add_shape(shape_type, *map(unit, box))
                shape.fill.solid()
                shape.fill.fore_color.rgb = rgb(fill)
                if border:
                    shape.line.color.rgb = rgb(border)
                    shape.line.width = Pt(1.5)
                else:
                    shape.line.fill.background()
    return deck
