"""Run the pinned upstream writer with Visual2PPT's native gradient support."""

import math
import os
from pathlib import Path
import re
import sys


VENDOR_WRITER = (Path(__file__).resolve().parents[2] / "vendor" / "image-to-editable-ppt"
                 / "build_pptx_from_manifest.py")


def native_backend_path() -> Path:
    override = os.environ.get("VISUAL2PPT_EDITPPT_SKILL")
    if override:
        return (Path(override).expanduser().resolve() / "cli" / "editppt" / "runtime"
                / VENDOR_WRITER.name)
    return VENDOR_WRITER


def _gradient(fill: dict) -> str:
    if fill.get("type") != "linear-gradient":
        raise ValueError("Shape fill dictionaries require type='linear-gradient'.")
    angle = float(fill.get("angle", 0))
    if not math.isfinite(angle):
        raise ValueError("A gradient angle must be finite.")
    stops = fill.get("stops")
    if not isinstance(stops, (list, tuple)) or len(stops) < 2:
        raise ValueError("A linear gradient requires at least two stops.")

    entries = []
    for stop in stops:
        if not isinstance(stop, (list, tuple)) or len(stop) != 2:
            raise ValueError("Gradient stops must be [position, '#RRGGBB'] pairs.")
        position, color = stop
        position = float(position)
        if not 0 <= position <= 1 or (entries and position <= entries[-1][0]):
            raise ValueError("Gradient stops must be ordered positions in 0..1.")
        if not isinstance(color, str) or re.fullmatch(r"#?[0-9A-Fa-f]{6}", color) is None:
            raise ValueError("Gradient stop colors must be six-digit RGB values.")
        entries.append((position, color.lstrip("#").upper()))
    if entries[0][0] != 0:
        entries.insert(0, (0, entries[0][1]))
    if entries[-1][0] != 1:
        entries.append((1, entries[-1][1]))

    nodes = "".join(f'<a:gs pos="{round(offset * 100000)}"><a:srgbClr val="{rgb}"/></a:gs>'
                    for offset, rgb in entries)
    rotation = round((angle % 360) * 60000) % 21600000
    return (f'<a:gradFill rotWithShape="1"><a:gsLst>{nodes}</a:gsLst>'
            f'<a:lin ang="{rotation}" scaled="1"/></a:gradFill>')


def _run_vendor():
    sys.path.insert(0, str(VENDOR_WRITER.parent))
    import build_pptx_from_manifest as upstream

    solid_fill = upstream.shape_fill

    def shape_fill(fill):
        return _gradient(fill) if isinstance(fill, dict) else solid_fill(fill)

    upstream.shape_fill = shape_fill
    upstream.main()


if __name__ == "__main__":
    _run_vendor()
