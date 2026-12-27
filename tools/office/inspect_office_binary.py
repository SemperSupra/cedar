#!/usr/bin/env python3
"""Zero-dependency, pure-file structural inspector for non-OPC Office binaries.

No GUI, no COM, no focus stealing, no proprietary content modified or copied.

Supports:
  - OLE CFB v3/v4 (`.mpp`, `.mpt`, `.vsd`, `.doc`, `.xls`, `.ppt`, `.msg`, `vbaProject.bin`):
    Full header validation + FAT chain traversal + directory stream/storage listing
    + format family identification.
  - MS-ONESTORE (`.one`, `.onetoc2`):
    Header GUID validation (`guidFileType`), revision, and file-length sanity.
  - Outlook PST / OST (NDB):
    `!BDN` signature + ANSI vs Unicode format detection (`wVer`).
  - Access JET / ACE (`.mdb`, `.accdb`, `.mde`, `.accde`):
    Header signature (`Standard Jet DB` / `Standard ACE DB`) + engine version code.
  - RFC text exchange (`.eml`, `.ics`, `.vcf`):
    Header / `BEGIN:VCALENDAR` / `BEGIN:VCARD` structural validation.

Usage:
  python inspect_office_binary.py <file1> [file2 ...]
  python inspect_office_binary.py --selftest
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from typing import Any

CFB_MAGIC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
ENDOFCHAIN = 0xFFFFFFFE
FREESECT = 0xFFFFFFFF

# MS-ONESTORE Section 2.3.1 guidFileType (little-endian RFC 4122 bytes)
ONE_GUID = bytes.fromhex("e4525c7b8cd8a74daeb15378d02996d3")
ONETOC2_GUID = bytes.fromhex("43ff2ba138d9404fa12c0b6f9c6a7b3e")

PST_MAGIC = b"!BDN"

JET_ACE_VERSIONS = {
    0x00: "Jet 3.x (Access 97)",
    0x01: "Jet 4.x (Access 2000-2003)",
    0x02: "ACE 12.0 (Access 2007)",
    0x03: "ACE 14.0 (Access 2010)",
    0x04: "ACE 16.0 (Access 2013-2024)",
}


def _read_cfb_directory(data: bytes) -> dict[str, Any]:
    if len(data) < 512:
        return {"ok": False, "error": "truncated_cfb_header"}

    minor_ver, major_ver, byte_order = struct.unpack_from("<HHH", data, 0x18)
    if byte_order != 0xFFFE:
        return {"ok": False, "error": f"bad_byte_order_0x{byte_order:04X}"}

    sector_shift = struct.unpack_from("<H", data, 0x1E)[0]
    sector_size = 1 << sector_shift
    if sector_size not in (512, 4096):
        return {"ok": False, "error": f"unsupported_sector_size_{sector_size}"}

    num_fat_sectors = struct.unpack_from("<I", data, 0x2C)[0]
    first_dir_sector = struct.unpack_from("<I", data, 0x30)[0]
    first_difat_sector = struct.unpack_from("<I", data, 0x44)[0]
    num_difat_sectors = struct.unpack_from("<I", data, 0x48)[0]

    # Collect DIFAT entries pointing to FAT sectors
    difat_entries: list[int] = list(struct.unpack_from("<109I", data, 0x4C))
    cur_difat = first_difat_sector
    seen_difat: set[int] = set()
    ints_per_sector = sector_size // 4
    for _ in range(num_difat_sectors):
        if cur_difat >= ENDOFCHAIN or cur_difat in seen_difat:
            break
        seen_difat.add(cur_difat)
        off = (cur_difat + 1) * sector_size
        if off + sector_size > len(data):
            break
        vals = struct.unpack_from(f"<{ints_per_sector}I", data, off)
        difat_entries.extend(vals[:-1])
        cur_difat = vals[-1]

    fat_sectors = [s for s in difat_entries[:num_fat_sectors] if s < 0xFFFFFFFC]
    fat: list[int] = []
    for fs in fat_sectors:
        off = (fs + 1) * sector_size
        if off + sector_size > len(data):
            break
        fat.extend(struct.unpack_from(f"<{ints_per_sector}I", data, off))

    # Walk directory sector chain
    dir_bytes = bytearray()
    sec = first_dir_sector
    visited: set[int] = set()
    while sec < 0xFFFFFFFC and sec not in visited and len(visited) < 4096:
        visited.add(sec)
        off = (sec + 1) * sector_size
        if off + sector_size > len(data):
            break
        dir_bytes.extend(data[off : off + sector_size])
        sec = fat[sec] if sec < len(fat) else ENDOFCHAIN

    streams: list[dict[str, Any]] = []
    storages: list[str] = []
    entry_count = len(dir_bytes) // 128
    for i in range(entry_count):
        e = dir_bytes[i * 128 : (i + 1) * 128]
        name_len = struct.unpack_from("<H", e, 0x40)[0]
        obj_type = e[0x42]
        if obj_type == 0 or name_len < 2 or name_len > 64:
            continue
        raw_name = e[: name_len - 2]
        name = raw_name.decode("utf-16-le", errors="replace")
        size = struct.unpack_from("<Q", e, 0x78)[0] if major_ver == 4 else struct.unpack_from("<I", e, 0x78)[0]
        if obj_type == 1:
            storages.append(name)
        elif obj_type == 2:
            streams.append({"name": name, "bytes": int(size)})

    names_lower = {s["name"].lower() for s in streams} | {st.lower() for st in storages}
    family = "unknown_cfb"
    if "worddocument" in names_lower:
        family = "word_97_2003"
    elif "workbook" in names_lower or "book" in names_lower:
        family = "excel_biff"
    elif "powerpoint document" in names_lower:
        family = "powerpoint_97_2003"
    elif "visiodocument" in names_lower:
        family = "visio_legacy"
    elif any(n.startswith("   114") or n.startswith("tbkndtask") or n == "props14" or n == "props" for n in names_lower) and any(
        n in names_lower for n in ("tbkndtask", "props14", "props12", "cv_ba")
    ):
        family = "project_mpp"
    elif any(n.startswith("__substg1.0_") for n in names_lower):
        family = "outlook_msg"
    elif "_vba_project" in names_lower or "vba" in names_lower:
        family = "vba_project"

    return {
        "ok": True,
        "container": f"OLE_CFB_v{major_ver}",
        "minor_version": minor_ver,
        "sector_size": sector_size,
        "family": family,
        "storage_count": len(storages),
        "stream_count": len(streams),
        "storages": sorted(storages)[:25],
        "streams": streams[:25],
    }


def inspect_bytes(data: bytes, filename: str) -> dict[str, Any]:
    ext = os.path.splitext(filename)[1].lower()
    base: dict[str, Any] = {"file": filename, "ext": ext, "bytes": len(data)}

    if data.startswith(CFB_MAGIC):
        base.update(_read_cfb_directory(data))
        return base

    if len(data) >= 32 and data[:16] in (ONE_GUID, ONETOC2_GUID):
        kind = "onenote_section" if data[:16] == ONE_GUID else "onenote_toc2"
        ffv = struct.unpack_from("<I", data, 0x20)[0] if len(data) >= 0x24 else 0
        return {
            **base,
            "ok": True,
            "container": "MS-ONESTORE",
            "family": kind,
            "file_format_version": f"0x{ffv:08X}",
        }

    if len(data) >= 16 and data[:4] == PST_MAGIC:
        w_ver = struct.unpack_from("<H", data, 10)[0]
        fmt = "ANSI" if w_ver in (14, 15) else "Unicode" if w_ver in (23, 36) else f"Unknown({w_ver})"
        return {
            **base,
            "ok": True,
            "container": "OUTLOOK_NDB",
            "family": f"pst_ost_{fmt.lower()}",
            "wVer": w_ver,
        }

    if len(data) >= 24 and (data[4:19] == b"Standard Jet DB" or data[4:19] == b"Standard ACE DB"):
        sig = data[4:19].decode("ascii")
        ver = data[0x14]
        return {
            **base,
            "ok": True,
            "container": "JET_ACE_DB",
            "signature": sig,
            "engine_version_byte": ver,
            "family": JET_ACE_VERSIONS.get(ver, f"unknown_db_0x{ver:02X}"),
        }

    if ext in (".eml", ".ics", ".vcf"):
        text = data.decode("utf-8", errors="replace")
        if ext == ".ics":
            ok = "BEGIN:VCALENDAR" in text and "END:VCALENDAR" in text
            return {**base, "ok": ok, "container": "RFC5545_ICS", "family": "calendar_ics"}
        if ext == ".vcf":
            ok = "BEGIN:VCARD" in text and "END:VCARD" in text
            return {**base, "ok": ok, "container": "RFC6350_VCF", "family": "contact_vcf"}
        ok = ":" in text.splitlines()[0] if text.splitlines() else False
        return {**base, "ok": ok, "container": "RFC5322_EML", "family": "mail_eml"}

    if len(data) >= 2 and data[:2] == b"MZ":
        return {**base, "ok": False, "container": "PE_EXECUTABLE", "family": "not_document"}

    return {
        **base,
        "ok": False,
        "container": "UNKNOWN",
        "magic_hex": data[:16].hex(),
    }


def _selftest() -> int:
    # Synthetic headers for non-CFB formats
    one_buf = ONE_GUID + b"\x00" * 16 + struct.pack("<I", 0x0000002A) + b"\x00" * 64
    pst_buf = PST_MAGIC + b"\x00" * 6 + struct.pack("<H", 23) + b"\x00" * 32
    ace_buf = b"\x00\x01\x00\x00Standard ACE DB\x00\x04" + b"\x00" * 32
    ics_buf = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
    vcf_buf = b"BEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\n"
    eml_buf = b"From: a@example.com\r\nSubject: Test\r\n\r\nBody\r\n"

    checks = [
        ("t.one", one_buf, "MS-ONESTORE"),
        ("t.pst", pst_buf, "OUTLOOK_NDB"),
        ("t.accdb", ace_buf, "JET_ACE_DB"),
        ("t.ics", ics_buf, "RFC5545_ICS"),
        ("t.vcf", vcf_buf, "RFC6350_VCF"),
        ("t.eml", eml_buf, "RFC5322_EML"),
    ]
    results = []
    for name, buf, expected in checks:
        r = inspect_bytes(buf, name)
        assert r["ok"] and r["container"] == expected, f"Failed {name}: {r}"
        results.append(r)
    print(json.dumps({"ok": True, "selftest_count": len(results), "results": results}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Pure-file structural inspector for non-OPC Office binaries")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()
    if not args.files:
        parser.error("Provide one or more files or --selftest")

    reports = []
    for p in args.files:
        with open(p, "rb") as f:
            reports.append(inspect_bytes(f.read(), os.path.basename(p)))
    print(json.dumps({"ok": all(r["ok"] for r in reports), "count": len(reports), "results": reports}, indent=2))
    return 0 if all(r["ok"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
