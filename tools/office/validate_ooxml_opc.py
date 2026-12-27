#!/usr/bin/env python3
"""Unified OPC / OOXML structural validator for installed Microsoft Office formats.

Covers:
  - Visio:      .vsdx, .vsdm, .vssx, .vssm, .vstx, .vstm
  - Word:       .docx, .docm, .dotx, .dotm
  - Excel:      .xlsx, .xlsm, .xltx, .xltm
  - PowerPoint: .pptx, .pptm, .potx, .potm
  - Theme:      .thmx

Validates:
  1. ZIP integrity
  2. XML well-formedness on every `.xml` and `.rels` part
  3. `[Content_Types].xml` Override existence + expected main ContentType prefix
  4. Relationship Target resolution (excluding `TargetMode="External"`)
  5. Optional summary of core parts (`docProps/core.xml`, `docProps/app.xml`, themes, media)

Usage:
  python validate_ooxml_opc.py <file1> [file2 ...]
  python validate_ooxml_opc.py --selftest
"""

from __future__ import annotations

import argparse
import io
import json
import os
import posixpath
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

MAIN_CONTENT_TYPES: dict[str, tuple[str, ...]] = {
    ".vsdx": ("application/vnd.ms-visio.drawing.main+xml",),
    ".vsdm": ("application/vnd.ms-visio.drawing.macroEnabled.main+xml",),
    ".vssx": ("application/vnd.ms-visio.stencil.main+xml",),
    ".vssm": ("application/vnd.ms-visio.stencil.macroEnabled.main+xml",),
    ".vstx": ("application/vnd.ms-visio.template.main+xml",),
    ".vstm": ("application/vnd.ms-visio.template.macroEnabled.main+xml",),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",),
    ".docm": ("application/vnd.ms-word.document.macroEnabled.main+xml",),
    ".dotx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml",),
    ".dotm": ("application/vnd.ms-word.template.macroEnabled.main+xml",),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",),
    ".xlsm": ("application/vnd.ms-excel.sheet.macroEnabled.main+xml",),
    ".xltx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",),
    ".xltm": ("application/vnd.ms-excel.template.macroEnabled.main+xml",),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",),
    ".pptm": ("application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",),
    ".potx": ("application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",),
    ".potm": ("application/vnd.ms-powerpoint.template.macroEnabled.main+xml",),
    ".thmx": ("application/vnd.openxmlformats-officedocument.theme+xml",),
}


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _resolve_target(rels_path: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    if rels_path == "_rels/.rels":
        return posixpath.normpath(target)
    base_dir = posixpath.dirname(posixpath.dirname(rels_path))
    return posixpath.normpath(posixpath.join(base_dir, target))


def validate_ooxml_file(path: str) -> dict[str, Any]:
    with open(path, "rb") as f:
        return validate_ooxml_bytes(f.read(), os.path.basename(path))


def validate_ooxml_bytes(raw: bytes, filename: str) -> dict[str, Any]:
    ext = os.path.splitext(filename)[1].lower()
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": msg})

    def warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": msg})

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except Exception as exc:
        err("BAD_ZIP", str(exc))
        return {"ok": False, "file": filename, "ext": ext, "errors": errors, "warnings": warnings}

    with zf:
        parts = {n for n in zf.namelist() if not n.endswith("/")}
        for req in ("[Content_Types].xml", "_rels/.rels"):
            if req not in parts:
                err("MISSING_PART", f"Missing required OPC part: {req}")

        parsed: dict[str, ET.Element] = {}
        for p in sorted(parts):
            if p.lower().endswith((".xml", ".rels")):
                try:
                    parsed[p] = ET.fromstring(zf.read(p))
                except ET.ParseError as exc:
                    err("XML_PARSE_ERROR", f"{p}: {exc}")

        found_cts: set[str] = set()
        ct_root = parsed.get("[Content_Types].xml")
        if ct_root is not None:
            for el in ct_root:
                if _local(el.tag) == "Override":
                    pn = el.attrib.get("PartName", "").lstrip("/")
                    ct = el.attrib.get("ContentType", "")
                    if ct:
                        found_cts.add(ct)
                    if pn and pn not in parts:
                        err("DANGLING_OVERRIDE", f"[Content_Types].xml -> missing part '{pn}'")

        expected_cts = MAIN_CONTENT_TYPES.get(ext)
        if expected_cts and not any(c in found_cts for c in expected_cts):
            warn("UNEXPECTED_MAIN_CT", f"Expected main ContentType {expected_cts} not seen for {ext}")

        for rp, root in parsed.items():
            if not rp.lower().endswith(".rels"):
                continue
            for el in root:
                if _local(el.tag) != "Relationship":
                    continue
                if el.attrib.get("TargetMode", "").lower() == "external":
                    continue
                tgt = el.attrib.get("Target", "")
                if not tgt or tgt.startswith("#"):
                    continue
                resolved = _resolve_target(rp, tgt)
                if resolved not in parts:
                    err("DANGLING_REL", f"{rp} -> '{tgt}' (resolved '{resolved}') missing")

        theme_parts = [p for p in parts if "theme" in p.lower() and p.lower().endswith(".xml")]
        media_parts = [p for p in parts if "/media/" in p.lower()]

    return {
        "ok": len(errors) == 0,
        "file": filename,
        "ext": ext,
        "parts": len(parts),
        "themes": len(theme_parts),
        "media": len(media_parts),
        "has_core_props": "docProps/core.xml" in parts,
        "has_app_props": "docProps/app.xml" in parts,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def _selftest() -> int:
    hdr = '<?xml version="1.0" encoding="utf-8"?>\n'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", hdr + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        zf.writestr("_rels/.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="word/document.xml"/></Relationships>')
        zf.writestr("word/document.xml", hdr + "<document/>")
    good = validate_ooxml_bytes(buf.getvalue(), "test.docx")
    assert good["ok"] and good["error_count"] == 0
    print(json.dumps({"ok": True, "selftest": good}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Office OOXML & Visio OPC packages")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()
    if not args.files:
        parser.error("Provide one or more files or --selftest")

    reports = [validate_ooxml_file(p) for p in args.files]
    print(json.dumps(reports, indent=2))
    return 0 if all(r["ok"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
