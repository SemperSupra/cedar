#!/usr/bin/env python3
"""Extract shared clean-room `cedar.theme.v1` IR from Office OPC packages.

Works identically across `.thmx`, `.vstx`, `.vsdx`, `.dotx`, `.docx`, `.xltx`, `.xlsx`,
`.potx`, and `.pptx` by locating `theme*.xml` inside the ZIP and extracting:
  - Color scheme name + 12 canonical slots (`dk1`, `lt1`, `dk2`, `lt2`, `accent1..6`, `hlink`, `folHlink`)
  - Font scheme name + `majorFont` / `minorFont` latin typefaces

Usage:
  python extract_office_theme_ir.py <file1> [file2 ...]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

SLOTS = ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _extract_color(slot_el: ET.Element) -> str | None:
    for c in slot_el:
        t = _local(c.tag)
        if t == "srgbClr":
            return "#" + c.attrib.get("val", "").lower()
        if t == "sysClr":
            last = c.attrib.get("lastClr")
            if last:
                return "#" + last.lower()
            return f"sys:{c.attrib.get('val', '')}"
    return None


def extract_theme_ir(path: str) -> dict[str, Any]:
    with zipfile.ZipFile(path, "r") as zf:
        candidates = [
            n for n in zf.namelist()
            if n.lower().endswith(".xml") and "override" not in n.lower() and "variant" not in n.lower()
        ]
        # Prefer canonical OOXML theme definition parts (e.g. theme/theme/theme1.xml, word/theme/theme1.xml)
        theme_files = sorted(n for n in candidates if "/theme/theme" in n.lower() or n.lower().endswith("/theme1.xml"))
        if not theme_files:
            theme_files = sorted(n for n in candidates if "theme" in os.path.basename(n).lower())
        if not theme_files:
            return {"schema": "cedar.theme.v1", "source": os.path.basename(path), "found": False}
        part = theme_files[0]
        root = ET.fromstring(zf.read(part))

    colors: dict[str, str] = {}
    color_scheme_name = ""
    font_scheme_name = ""
    major_latin = ""
    minor_latin = ""

    for el in root.iter():
        t = _local(el.tag)
        if t == "clrScheme":
            color_scheme_name = el.attrib.get("name", "")
            for ch in el:
                name = _local(ch.tag)
                if name in SLOTS:
                    val = _extract_color(ch)
                    if val:
                        colors[name] = val
        elif t == "fontScheme":
            font_scheme_name = el.attrib.get("name", "")
            for ch in el:
                ct = _local(ch.tag)
                if ct == "majorFont":
                    lat = next((x for x in ch if _local(x.tag) == "latin"), None)
                    if lat is not None:
                        major_latin = lat.attrib.get("typeface", "")
                elif ct == "minorFont":
                    lat = next((x for x in ch if _local(x.tag) == "latin"), None)
                    if lat is not None:
                        minor_latin = lat.attrib.get("typeface", "")

    return {
        "schema": "cedar.theme.v1",
        "source": os.path.basename(path),
        "ext": os.path.splitext(path)[1].lower(),
        "theme_part": part,
        "found": True,
        "theme_name": root.attrib.get("name", ""),
        "color_scheme": color_scheme_name,
        "color_count": len(colors),
        "colors": colors,
        "font_scheme": font_scheme_name,
        "major_font": major_latin,
        "minor_font": minor_latin,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract cedar.theme.v1 IR from Office files")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    out = [extract_theme_ir(p) for p in args.files]
    print(json.dumps(out, indent=2))
    return 0 if all(x.get("found") for x in out) else 1


if __name__ == "__main__":
    sys.exit(main())
