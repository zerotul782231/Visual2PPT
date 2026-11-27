"""Convert complete LaTeX expressions into native, editable slide equations."""

from collections import defaultdict
from copy import deepcopy
from math import isfinite
import os
from pathlib import Path
import re
from zipfile import ZipFile

from lxml import etree


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "a14": "http://schemas.microsoft.com/office/drawing/2010/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "mml": "http://www.w3.org/1998/Math/MathML",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "xsl": "http://www.w3.org/1999/XSL/Transform",
}
MATH_SCRIPTS = {"roman", "script", "fraktur", "double-struck", "sans-serif", "monospace"}
MATH_STRUCTURES = {
    "acc", "bar", "box", "borderBox", "d", "eqArr", "f", "func", "groupChr", "limLow", "limUpp",
    "m", "nary", "phant", "rad", "sPre", "sSub", "sSubSup", "sSup",
}
EMPTY_NARY_MARKER = "\u200b"


class EquationError(ValueError):
    """A native equation could not be generated or placed."""


def find_stylesheet() -> Path:
    """Use a local Microsoft Office installation or an explicit user-supplied path."""
    filename = "MML2OMML.XSL"
    override = os.environ.get("MML2OMML_XSL")
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_file():
            raise EquationError(f"MML2OMML_XSL does not point to a file: {path}")
        return path
    program_folders = dict.fromkeys(os.environ.get(key) for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"))
    for folder in filter(None, program_folders):
        office = Path(folder) / "Microsoft Office"
        for version in ("Office16", "Office15", "Office14"):
            for parent in (office / "root", office):
                candidate = parent / version / filename
                if candidate.is_file():
                    return candidate
    raise EquationError("Native equations require Microsoft's MML2OMML.XSL. Install Microsoft Office or set "
                        "MML2OMML_XSL to a legitimate installed copy.")


def _qualified(name):
    prefix, local = name.split(":")
    return f"{{{NS[prefix]}}}{local}"


def _element(parent, name, **attrs):
    return etree.SubElement(parent, _qualified(name), **{key: str(value) for key, value in attrs.items()})


def _parse(data):
    node = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    if node.getroottree().docinfo.doctype:
        raise EquationError("Equation XML must not use a DTD.")
    return node


def _load_transform(path):
    stylesheet = _parse(path.read_bytes())
    if stylesheet.xpath(".//xsl:include | .//xsl:import", namespaces=NS):
        raise EquationError("Use a standalone MML2OMML.XSL. External stylesheet imports are disabled.")
    return etree.XSLT(stylesheet, access_control=etree.XSLTAccessControl.DENY_ALL)


def _typeface(parent, tag, font_size, rgb):
    props = _element(parent, tag, lang="en-US", sz=font_size)
    _element(_element(props, "a:solidFill"), "a:srgbClr", val=rgb)
    for font in ("latin", "ea", "cs"):
        _element(props, f"a:{font}", typeface="Cambria Math")
    return props


def _office_math(tex, convert, transform, font_size, rgb, script):
    mathml = _parse(convert(tex).encode("utf-8"))
    for operator in mathml.findall(".//mml:mo", NS):
        if any(symbol.isalpha() for symbol in (operator.text or "")):
            operator.attrib.setdefault("mathvariant", "normal")
    tokens = mathml.xpath(".//mml:mi/text() | .//mml:mo/text()", namespaces=NS)
    if mathml.find(".//mml:merror", NS) is not None or any(re.search(r"\\[A-Za-z]+", token) for token in tokens):
        raise EquationError("The LaTeX converter did not resolve every command.")

    math = transform(mathml).getroot()
    if math is None or math.tag != _qualified("m:oMath") or math.find(".//m:oMath", NS) is not None:
        raise EquationError("The stylesheet must return one complete Office Math object.")
    if not any(token.text for token in math.findall(".//m:t", NS)):
        raise EquationError("The native equation contains no text.")

    # The Office stylesheet leaves an empty operand when the term was not
    # grouped after the operator in MathML. WPS displays empty arguments as
    # dotted editing boxes. A zero-width run fills the slot without changing
    # the scope of the terms that the stylesheet emitted as siblings.
    for operand in math.xpath(".//m:nary/m:e[not(*)]", namespaces=NS):
        _element(_element(operand, "m:r"), "m:t").text = EMPTY_NARY_MARKER

    for node in list(math.iter()):
        if not isinstance(node.tag, str):
            continue
        kind = etree.QName(node).localname
        if node.tag == _qualified("m:r"):
            run_properties = node.find("m:rPr", NS)
            if script is not None:
                if run_properties is None:
                    run_properties = etree.Element(_qualified("m:rPr"))
                    node.insert(0, run_properties)
                if run_properties.find("m:scr", NS) is None:
                    script_tag = etree.Element(_qualified("m:scr"), {_qualified("m:val"): script})
                    index = next((i for i, child in enumerate(run_properties)
                                  if child.tag in {_qualified("m:sty"), _qualified("m:brk"), _qualified("m:aln")}),
                                 len(run_properties))
                    run_properties.insert(index, script_tag)
            for existing in node.findall("a:rPr", NS):
                node.remove(existing)
            props = _typeface(node, "a:rPr", font_size, rgb)
            token = node.find("m:t", NS)
            if token is not None:
                token.addprevious(props)
        elif node.tag.startswith(f"{{{NS['m']}}}") and kind in MATH_STRUCTURES:
            properties = node.find(f"m:{kind}Pr", NS)
            if properties is None:
                properties = etree.Element(_qualified(f"m:{kind}Pr"))
                node.insert(0, properties)
            control = properties.find("m:ctrlPr", NS)
            if control is None:
                control = _element(properties, "m:ctrlPr")
            for existing in control.findall("a:rPr", NS):
                control.remove(existing)
            _typeface(control, "a:rPr", font_size, rgb)
    return math


def _shape(slot, data, math, font_size, rgb):
    shape = deepcopy(slot)
    shape.find("p:nvSpPr/p:cNvPr", NS).set("descr", f"LaTeX: {data['tex']}")
    shape.find("p:nvSpPr/p:cNvSpPr", NS).set("txBox", "1")
    text = shape.find("p:txBody", NS)
    text.clear()
    body = _element(text, "a:bodyPr", wrap="none", anchor="ctr", lIns=0, tIns=0, rIns=0, bIns=0)
    _element(body, "a:noAutofit")
    _element(text, "a:lstStyle")
    paragraph = _element(text, "a:p")
    paragraph_properties = _element(paragraph, "a:pPr", algn="ctr")
    _element(_element(paragraph_properties, "a:lnSpc"), "a:spcPct", val=100000)
    _typeface(paragraph_properties, "a:defRPr", font_size, rgb)

    if math is None:
        run = _element(paragraph, "a:r")
        _typeface(run, "a:rPr", font_size, rgb)
        _element(run, "a:t").text = data["tex"]
    else:
        display = _element(_element(paragraph, "a14:m"), "m:oMathPara")
        props = _element(display, "m:oMathParaPr")
        etree.SubElement(props, _qualified("m:jc"), {_qualified("m:val"): "centerGroup"})
        display.append(math)
    _typeface(paragraph, "a:endParaRPr", font_size, rgb)
    return shape


def _embed(slot, data, convert, transform):
    raw_size = data["font_pt"]
    color = data["color"]
    script = data.get("math_script")
    if (not isinstance(raw_size, (int, float)) or isinstance(raw_size, bool)
            or not 1 <= raw_size <= 4000 or not isfinite(raw_size)):
        raise EquationError("An equation font size must be in 1..4000 points.")
    if not isinstance(color, str) or re.fullmatch(r"#?[0-9A-Fa-f]{6}", color) is None:
        raise EquationError("An equation color must be a six-digit RGB value.")
    if script is not None and (not isinstance(script, str) or script not in MATH_SCRIPTS):
        raise EquationError("Unsupported equation math_script.")
    font_size, rgb = round(raw_size * 100), color.lstrip("#").upper()
    math = _office_math(data["tex"], convert, transform, font_size, rgb, script)

    # See MS-ODRAWXML §2.1.2.1. The editable math object is the first
    # alternative. Older consumers receive a whole equation as text.
    wrapper = etree.Element(_qualified("mc:AlternateContent"),
                            nsmap={key: NS[key] for key in ("mc", "a14", "m")})
    _element(wrapper, "mc:Choice", Requires="a14").append(_shape(slot, data, math, font_size, rgb))
    _element(wrapper, "mc:Fallback").append(_shape(slot, data, None, font_size, rgb))
    wrapper.tail = slot.tail
    slot.getparent().replace(slot, wrapper)

    names = {"subscripts": "sSub", "superscripts": "sSup", "subsuperscripts": "sSubSup", "accents": "acc",
             "fractions": "f", "radicals": "rad"}
    stats = {label: len(math.findall(f".//m:{name}", NS)) for label, name in names.items()}
    stats["linear_text"] = "".join(math.xpath(".//m:t/text()", namespaces=NS)).replace(EMPTY_NARY_MARKER, "")
    return {**data, "color": rgb, "whole_math_count": 1, "math": stats}


def render_equations(source, output, equations):
    """Replace invisible rectangles in a generated deck without touching media relationships."""
    try:
        from latex2mathml.converter import convert
    except ImportError as error:
        raise EquationError("Install the optional latex2mathml dependency to generate native equations.") from error

    try:
        transform = _load_transform(find_stylesheet())
    except (OSError, etree.LxmlError) as error:
        raise EquationError(f"Could not initialize the local Office equation stylesheet: {error}") from error

    parts = defaultdict(list)
    for data in equations:
        parts[f"ppt/slides/slide{data['slide_index']}.xml"].append(data)
    results = []
    with ZipFile(source) as deck:
        rewritten = {}
        for name, items in parts.items():
            slide = _parse(deck.read(name))
            for data in items:
                try:
                    slot, = slide.xpath("p:cSld/p:spTree/p:sp[p:nvSpPr/p:cNvPr/@name=$name]",
                                        namespaces=NS, name=data["id"])
                    results.append(_embed(slot, data, convert, transform))
                except Exception as error:
                    raise EquationError(f"{data['id']}: native equation conversion failed: {error}") from error
            rewritten[name] = etree.tostring(slide, encoding="UTF-8", xml_declaration=True, standalone=True)
        with ZipFile(output, "w") as updated:
            for entry in deck.infolist():
                payload = rewritten[entry.filename] if entry.filename in rewritten else deck.read(entry)
                updated.writestr(entry, payload)
    return results
