#!/usr/bin/env python3
"""Deep OPC / Visio XML / COM diagnostics for `.vssx` and `.vsdx` packages.

Provides the missing validation layer that stock C# Visio COM probes lack:
  1. Verifies ZIP structure, well-formed XML on every `.xml`/`.rels` part,
     `[Content_Types].xml` overrides, and Relationship targets.
  2. Checks Visio `<Master>` / `<MasterContents>` invariants learned from live
     Visio 16.0 COM tests (catches `MasterRefId`, `Connection` row `N` attr,
     missing `UniqueID`/`BaseID`/`MasterType`/`PageSheet`, missing `pages.xml`).
  3. Optional `--ref <good.vssx>` reports exact OPC part-set diff.
  4. Optional `--com-check` opens read-only in `VISIO.EXE` COM and captures
     exact hex `HRESULT` + message alongside the structural report.

Usage:
  python validate_vsdx_opc.py <file.vssx|file.vsdx> [--ref good.vssx] [--com-check]
  python validate_vsdx_opc.py --selftest
"""

from __future__ import annotations

import argparse
import io
import json
import os
import posixpath
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

REQUIRED_COMMON = [
    "[Content_Types].xml",
    "_rels/.rels",
    "visio/document.xml",
    "visio/_rels/document.xml.rels",
]
REQUIRED_STENCIL_EXTRA = [
    "docProps/core.xml",
    "docProps/app.xml",
    "visio/windows.xml",
    "visio/pages/pages.xml",
    "visio/masters/masters.xml",
    "visio/masters/_rels/masters.xml.rels",
]


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _resolve_target(rels_path: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    if rels_path == "_rels/.rels":
        return posixpath.normpath(target)
    base_dir = posixpath.dirname(posixpath.dirname(rels_path))
    return posixpath.normpath(posixpath.join(base_dir, target))


def validate_package_bytes(raw: bytes, filename: str, ref_parts: set[str] | None = None) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    is_stencil = filename.lower().endswith(".vssx") or filename.lower().endswith(".vssm")

    def err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": msg})

    def warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": msg})

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except Exception as exc:
        err("BAD_ZIP", str(exc))
        return {"ok": False, "file": filename, "errors": errors, "warnings": warnings}

    with zf:
        parts = {n for n in zf.namelist() if not n.endswith("/")}
        required = list(REQUIRED_COMMON) + (REQUIRED_STENCIL_EXTRA if is_stencil else [])
        for req in required:
            if req not in parts:
                err("MISSING_PART", f"Required OPC part missing: {req}")

        # 1. XML well-formedness check across all .xml and .rels parts
        parsed: dict[str, ET.Element] = {}
        for p in sorted(parts):
            if p.lower().endswith(".xml") or p.lower().endswith(".rels"):
                try:
                    parsed[p] = ET.fromstring(zf.read(p))
                except ET.ParseError as exc:
                    err("XML_PARSE_ERROR", f"{p}: {exc}")

        # 2. [Content_Types].xml override existence
        ct = parsed.get("[Content_Types].xml")
        if ct is not None:
            for el in ct:
                if _local(el.tag) == "Override":
                    pn = el.attrib.get("PartName", "").lstrip("/")
                    if pn and pn not in parts:
                        err("DANGLING_CONTENT_TYPE", f"[Content_Types].xml Override points to missing part: {pn}")

        # 3. Relationship target resolution
        for rp, root in parsed.items():
            if not rp.lower().endswith(".rels"):
                continue
            for el in root:
                if _local(el.tag) != "Relationship":
                    continue
                if el.attrib.get("TargetMode", "").lower() == "external":
                    continue
                tgt = el.attrib.get("Target", "")
                if not tgt:
                    continue
                resolved = _resolve_target(rp, tgt)
                if resolved not in parts:
                    err("DANGLING_REL", f"{rp} -> '{tgt}' (resolved '{resolved}') not found in package")

        # 4. Visio <Masters> & <MasterContents> invariants (learned from Visio 16.0 COM)
        masters_root = parsed.get("visio/masters/masters.xml")
        if masters_root is not None:
            seen_ids: set[str] = set()
            for el in masters_root:
                if _local(el.tag) != "Master":
                    continue
                mid = el.attrib.get("ID", "")
                name_u = el.attrib.get("NameU", "")
                if not mid:
                    err("MASTER_NO_ID", f"Master '{name_u}' missing ID attribute")
                elif mid in seen_ids:
                    err("MASTER_DUP_ID", f"Duplicate Master ID='{mid}'")
                seen_ids.add(mid)
                for attr in ("UniqueID", "BaseID", "MasterType"):
                    if attr not in el.attrib:
                        warn("MASTER_MISSING_ATTR", f"Master ID={mid} ({name_u}) missing '{attr}' (required by strict Visio 16.0 standalone .vssx)")
                if not any(_local(c.tag) == "PageSheet" for c in el):
                    warn("MASTER_NO_PAGESHEET", f"Master ID={mid} ({name_u}) missing <PageSheet>")

        for p, root in parsed.items():
            if not (p.startswith("visio/masters/") and p.endswith(".xml") and p != "visio/masters/masters.xml"):
                continue
            for cell in root.iter():
                if _local(cell.tag) == "Cell" and cell.attrib.get("N") == "MasterRefId":
                    err("INVALID_CELL_MASTERREFID", f"{p}: <Cell N='MasterRefId'> is rejected by Visio 16.0")
            for sec in root.iter():
                if _local(sec.tag) == "Section" and sec.attrib.get("N") == "Connection":
                    for row in sec:
                        if _local(row.tag) == "Row" and "N" in row.attrib:
                            warn("CONNECTION_ROW_N_ATTR", f"{p}: Connection <Row IX='{row.attrib.get('IX')}' N='{row.attrib.get('N')}'> — Visio 16.0 expects IX only")

        part_diff: dict[str, list[str]] | None = None
        if ref_parts is not None:
            part_diff = {
                "missing_from_target": sorted(ref_parts - parts),
                "extra_in_target": sorted(parts - ref_parts),
            }

    return {
        "ok": len(errors) == 0,
        "file": filename,
        "part_count": len(parts),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "part_diff": part_diff,
    }


def run_com_check(path: str) -> dict[str, Any]:
    abs_path = os.path.abspath(path).replace("'", "''")
    ps = (
        "$v=$null;$d=$null;try{"
        "$v=New-Object -ComObject Visio.InvisibleApp;$v.AlertResponse=1;"
        f"$d=$v.Documents.OpenEx('{abs_path}',6);"
        "$res=@{ok=$true;version=[string]$v.Version;masters=$d.Masters.Count;pages=$d.Pages.Count};"
        "$res|ConvertTo-Json -Compress"
        "}catch{"
        "$hr=if($_.Exception.HResult){'0x{0:X8}' -f ($_.Exception.HResult -band 0xFFFFFFFF)}else{'unknown'};"
        "@{ok=$false;hresult=$hr;message=$_.Exception.Message.Trim()}|ConvertTo-Json -Compress"
        "}finally{if($d){$d.Close()};if($v){$v.Quit()}}"
    )
    proc = subprocess.run(["pwsh", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60, check=False)
    raw = proc.stdout.strip()
    try:
        return json.loads(raw)
    except Exception:
        return {"ok": False, "raw_stdout": raw, "raw_stderr": proc.stderr.strip()}


def _selftest() -> int:
    hdr = '<?xml version="1.0" encoding="utf-8"?>\n'
    buf_bad = io.BytesIO()
    with zipfile.ZipFile(buf_bad, "w") as zf:
        zf.writestr("[Content_Types].xml", hdr + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/visio/missing.xml" ContentType="application/xml"/></Types>')
        zf.writestr("_rels/.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="visio/document.xml"/></Relationships>')
        zf.writestr("visio/document.xml", hdr + "<VisioDocument/>")
        zf.writestr("visio/_rels/document.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        zf.writestr("visio/masters/masters.xml", hdr + '<Masters><Master ID="1" NameU="Bad"><Rel r:id="rId1" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></Master></Masters>')
        zf.writestr("visio/masters/_rels/masters.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="master1.xml"/></Relationships>')
        zf.writestr("visio/masters/master1.xml", hdr + '<MasterContents><Shapes><Shape ID="5"><Cell N="MasterRefId" V="1"/><Section N="Connection"><Row IX="0" N="top"/></Section></Shape></Shapes></MasterContents>')

    bad_report = validate_package_bytes(buf_bad.getvalue(), "bad.vssx")
    codes = {e["code"] for e in bad_report["errors"]}
    wcodes = {w["code"] for w in bad_report["warnings"]}
    assert not bad_report["ok"]
    assert "INVALID_CELL_MASTERREFID" in codes
    assert "DANGLING_CONTENT_TYPE" in codes
    assert "MISSING_PART" in codes
    assert "CONNECTION_ROW_N_ATTR" in wcodes
    assert "MASTER_MISSING_ATTR" in wcodes

    print(json.dumps({"ok": True, "selftest_caught_errors": sorted(codes), "selftest_caught_warnings": sorted(wcodes)}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate .vssx/.vsdx OPC + Visio XML invariants + optional COM check")
    parser.add_argument("file", nargs="?", help="Path to .vssx or .vsdx")
    parser.add_argument("--ref", help="Optional reference good .vssx/.vsdx for part-set diff")
    parser.add_argument("--com-check", action="store_true", help="Open read-only in real VISIO.EXE via COM")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()
    if not args.file:
        parser.error("Provide a file path or --selftest")

    ref_parts = None
    if args.ref:
        with zipfile.ZipFile(args.ref, "r") as zr:
            ref_parts = {n for n in zr.namelist() if not n.endswith("/")}

    with open(args.file, "rb") as f:
        report = validate_package_bytes(f.read(), os.path.basename(args.file), ref_parts)
    if args.com_check:
        report["com_check"] = run_com_check(args.file)
        if not report["com_check"].get("ok"):
            report["ok"] = False

    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
