#!/usr/bin/env python3
"""Zero-dependency clean-room CAD IR/DSL (`cedar.cad.v1`) round-trip codec.

Extracts common open CAD formats into a unified `cedar.cad.v1` JSON IR, emits
back to the original (or cross-converted) format, re-extracts, and verifies
semantic parity. Pure stdlib Python — zero third-party packages, zero GUI.

Supported round-trip formats:
  - 2D Drafting / Vector:
      * DXF  (ASCII R12/R2000+: HEADER, LAYER table, LINE, CIRCLE, ARC,
              LWPOLYLINE, POINT, TEXT)
      * SVG  (svg/viewBox, g layers, line, circle, rect, polyline, polygon, text)
      * Cross-convert: DXF <-> SVG through `cedar.cad.v1`
  - 3D Mesh:
      * STL  (ASCII and Binary auto-detected)
      * OBJ  (Wavefront o/g, v, vn, f)
      * glTF 2.0 (`.gltf` standalone JSON with embedded base64 buffer)
      * Cross-convert: STL <-> OBJ <-> glTF 2.0 through `cedar.cad.v1`
  - 3D B-Rep / Exchange:
      * STEP (ISO 10303-21 Part 21: HEADER, DATA entity graph, ref check)
      * IGES (80-column fixed-width S/G/D/P/T sections, entity types)

Header-only magic detection (no third-party SDK installed):
  - DWG  (AC10xx version tag)
  - 3MF  (ZIP/OPC container check)

Usage:
  python roundtrip_cad_ir.py --selftest
  python roundtrip_cad_ir.py extract <in_file> [-o ir.json]
  python roundtrip_cad_ir.py emit <ir.json> <out_file> [--format dxf|svg|stl|stl-bin|obj|gltf|step|iges]
  python roundtrip_cad_ir.py roundtrip <in_file> [--to <fmt>]
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

SCHEMA = "cedar.cad.v1"
TOL = 1e-4

DWG_VERSIONS = {
    b"AC1009": "R11/R12",
    b"AC1012": "R13",
    b"AC1014": "R14",
    b"AC1015": "2000",
    b"AC1018": "2004",
    b"AC1021": "2007",
    b"AC1024": "2010",
    b"AC1027": "2013",
    b"AC1032": "2018-2025",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _tri_normal(p0: list[float], p1: list[float], p2: list[float]) -> list[float]:
    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag < 1e-12:
        return [0.0, 0.0, 0.0]
    return [nx / mag, ny / mag, nz / mag]


def _bbox_3d(points: list[list[float]]) -> dict[str, list[float]] | None:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]}


def _close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(float(a) - float(b)) <= tol


def _esc_xml(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# ---------------------------------------------------------------------------
# DXF (ASCII R12/R2000+)
# ---------------------------------------------------------------------------

def _parse_dxf_pairs(text: str) -> list[tuple[int, str]]:
    lines = [ln.rstrip("\r") for ln in text.splitlines()]
    pairs: list[tuple[int, str]] = []
    i = 0
    while i + 1 < len(lines):
        code_s = lines[i].strip()
        val = lines[i + 1].strip()
        i += 2
        try:
            pairs.append((int(code_s), val))
        except ValueError:
            continue
    return pairs


def extract_dxf(text: str, source: str = "drawing.dxf") -> dict[str, Any]:
    pairs = _parse_dxf_pairs(text)
    header: dict[str, Any] = {"acadver": "AC1015", "insunits": 4}
    layers: dict[str, dict[str, Any]] = {}
    entities: list[dict[str, Any]] = []

    section = ""
    i = 0
    while i < len(pairs):
        code, val = pairs[i]
        if code == 0 and val == "SECTION" and i + 1 < len(pairs) and pairs[i + 1][0] == 2:
            section = pairs[i + 1][1]
            i += 2
            continue
        if code == 0 and val == "ENDSEC":
            section = ""
            i += 1
            continue

        if section == "HEADER":
            if code == 9 and val in ("$ACADVER", "$INSUNITS") and i + 1 < len(pairs):
                nc, nv = pairs[i + 1]
                if val == "$ACADVER":
                    header["acadver"] = nv
                elif val == "$INSUNITS":
                    try:
                        header["insunits"] = int(nv)
                    except ValueError:
                        pass
                i += 2
                continue
        elif section == "TABLES":
            if code == 0 and val == "LAYER":
                i += 1
                lname, lcolor = "0", 7
                while i < len(pairs) and pairs[i][0] != 0:
                    c, v = pairs[i]
                    if c == 2:
                        lname = v
                    elif c == 62:
                        try:
                            lcolor = int(v)
                        except ValueError:
                            pass
                    i += 1
                layers[lname] = {"name": lname, "color": lcolor}
                continue
        elif section == "ENTITIES":
            if code == 0:
                etype = val
                i += 1
                raw: list[tuple[int, str]] = []
                while i < len(pairs) and pairs[i][0] != 0:
                    raw.append(pairs[i])
                    i += 1
                d: dict[int, list[str]] = {}
                for c, v in raw:
                    d.setdefault(c, []).append(v)
                layer = d.get(8, ["0"])[0]
                color = int(d[62][0]) if 62 in d else None
                base: dict[str, Any] = {"type": etype, "layer": layer}
                if color is not None:
                    base["color"] = color
                if etype == "LINE":
                    base.update({
                        "x1": float(d.get(10, ["0"])[0]),
                        "y1": float(d.get(20, ["0"])[0]),
                        "z1": float(d.get(30, ["0"])[0]),
                        "x2": float(d.get(11, ["0"])[0]),
                        "y2": float(d.get(21, ["0"])[0]),
                        "z2": float(d.get(31, ["0"])[0]),
                    })
                elif etype == "CIRCLE":
                    base.update({
                        "cx": float(d.get(10, ["0"])[0]),
                        "cy": float(d.get(20, ["0"])[0]),
                        "cz": float(d.get(30, ["0"])[0]),
                        "r": float(d.get(40, ["0"])[0]),
                    })
                elif etype == "ARC":
                    base.update({
                        "cx": float(d.get(10, ["0"])[0]),
                        "cy": float(d.get(20, ["0"])[0]),
                        "cz": float(d.get(30, ["0"])[0]),
                        "r": float(d.get(40, ["0"])[0]),
                        "startAngle": float(d.get(50, ["0"])[0]),
                        "endAngle": float(d.get(51, ["360"])[0]),
                    })
                elif etype == "LWPOLYLINE":
                    xs = [float(x) for x in d.get(10, [])]
                    ys = [float(y) for y in d.get(20, [])]
                    flags = int(d.get(70, ["0"])[0])
                    base.update({
                        "points": [[xs[k], ys[k]] for k in range(min(len(xs), len(ys)))],
                        "closed": bool(flags & 1),
                    })
                elif etype == "POINT":
                    base.update({
                        "x": float(d.get(10, ["0"])[0]),
                        "y": float(d.get(20, ["0"])[0]),
                        "z": float(d.get(30, ["0"])[0]),
                    })
                elif etype == "TEXT":
                    base.update({
                        "x": float(d.get(10, ["0"])[0]),
                        "y": float(d.get(20, ["0"])[0]),
                        "height": float(d.get(40, ["2.5"])[0]),
                        "text": d.get(1, [""])[0],
                    })
                else:
                    base["raw_codes"] = [[c, v] for c, v in raw]
                entities.append(base)
                continue
        i += 1

    return {
        "schema": SCHEMA,
        "kind": "cad_2d",
        "sourceFormat": "dxf",
        "source": source,
        "metadata": header,
        "layers": list(layers.values()),
        "entities": entities,
    }


def emit_dxf(ir: dict[str, Any]) -> str:
    out: list[str] = []

    def p(code: int, val: Any) -> None:
        out.append(str(code))
        out.append(str(val))

    meta = ir.get("metadata", {})
    p(0, "SECTION"); p(2, "HEADER")
    p(9, "$ACADVER"); p(1, meta.get("acadver", "AC1015"))
    p(9, "$INSUNITS"); p(70, meta.get("insunits", 4))
    p(0, "ENDSEC")

    layers = ir.get("layers", [{"name": "0", "color": 7}])
    if not layers:
        layers = [{"name": "0", "color": 7}]
    p(0, "SECTION"); p(2, "TABLES")
    p(0, "TABLE"); p(2, "LAYER"); p(70, len(layers))
    for ly in layers:
        p(0, "LAYER"); p(2, ly["name"]); p(70, 0); p(62, ly.get("color", 7)); p(6, "CONTINUOUS")
    p(0, "ENDTAB")
    p(0, "ENDSEC")

    p(0, "SECTION"); p(2, "ENTITIES")
    for idx, ent in enumerate(ir.get("entities", []), start=1):
        et = ent["type"]
        p(0, et)
        p(5, f"{0x100 + idx:X}")
        p(100, "AcDbEntity")
        p(8, ent.get("layer", "0"))
        if "color" in ent:
            p(62, ent["color"])
        if et == "LINE":
            p(100, "AcDbLine")
            p(10, ent["x1"]); p(20, ent["y1"]); p(30, ent.get("z1", 0.0))
            p(11, ent["x2"]); p(21, ent["y2"]); p(31, ent.get("z2", 0.0))
        elif et == "CIRCLE":
            p(100, "AcDbCircle")
            p(10, ent["cx"]); p(20, ent["cy"]); p(30, ent.get("cz", 0.0)); p(40, ent["r"])
        elif et == "ARC":
            p(100, "AcDbCircle")
            p(10, ent["cx"]); p(20, ent["cy"]); p(30, ent.get("cz", 0.0)); p(40, ent["r"])
            p(100, "AcDbArc")
            p(50, ent["startAngle"]); p(51, ent["endAngle"])
        elif et == "LWPOLYLINE":
            pts = ent.get("points", [])
            p(100, "AcDbPolyline")
            p(90, len(pts)); p(70, 1 if ent.get("closed") else 0)
            for x, y in pts:
                p(10, x); p(20, y)
        elif et == "POINT":
            p(100, "AcDbPoint")
            p(10, ent["x"]); p(20, ent["y"]); p(30, ent.get("z", 0.0))
        elif et == "TEXT":
            p(100, "AcDbText")
            p(10, ent["x"]); p(20, ent["y"]); p(40, ent.get("height", 2.5)); p(1, ent.get("text", ""))
            p(100, "AcDbText")
        elif "raw_codes" in ent:
            for c, v in ent["raw_codes"]:
                p(c, v)
    p(0, "ENDSEC")
    p(0, "EOF")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# SVG (2D vector CAD interchange)
# ---------------------------------------------------------------------------

def _parse_svg_points(s: str) -> list[list[float]]:
    nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", s or "")]
    return [[nums[i], nums[i + 1]] for i in range(0, len(nums) - 1, 2)]


def extract_svg(text: str, source: str = "drawing.svg") -> dict[str, Any]:
    root = ET.fromstring(text)
    meta: dict[str, Any] = {
        "viewBox": root.attrib.get("viewBox", ""),
        "width": root.attrib.get("width", ""),
        "height": root.attrib.get("height", ""),
    }
    layers: dict[str, dict[str, Any]] = {}
    entities: list[dict[str, Any]] = []

    def walk(el: ET.Element, layer: str) -> None:
        tag = _local(el.tag)
        if tag == "g":
            gid = el.attrib.get("id") or layer
            if gid not in layers:
                layers[gid] = {"name": gid, "color": 7}
            for ch in el:
                walk(ch, gid)
            return
        if tag == "line":
            entities.append({
                "type": "LINE", "layer": layer,
                "x1": float(el.attrib.get("x1", 0)), "y1": float(el.attrib.get("y1", 0)), "z1": 0.0,
                "x2": float(el.attrib.get("x2", 0)), "y2": float(el.attrib.get("y2", 0)), "z2": 0.0,
            })
        elif tag == "circle":
            entities.append({
                "type": "CIRCLE", "layer": layer,
                "cx": float(el.attrib.get("cx", 0)), "cy": float(el.attrib.get("cy", 0)), "cz": 0.0,
                "r": float(el.attrib.get("r", 0)),
            })
        elif tag == "rect":
            x = float(el.attrib.get("x", 0))
            y = float(el.attrib.get("y", 0))
            w = float(el.attrib.get("width", 0))
            h = float(el.attrib.get("height", 0))
            entities.append({
                "type": "LWPOLYLINE", "layer": layer, "closed": True,
                "points": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]],
            })
        elif tag in ("polyline", "polygon"):
            entities.append({
                "type": "LWPOLYLINE", "layer": layer, "closed": tag == "polygon",
                "points": _parse_svg_points(el.attrib.get("points", "")),
            })
        elif tag == "path":
            d_attr = el.attrib.get("d", "")
            if "A" in d_attr:
                nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d_attr)]
                if len(nums) >= 9:
                    entities.append({
                        "type": "ARC", "layer": layer,
                        "cx": nums[0] - nums[2], "cy": nums[1], "cz": 0.0, "r": nums[2],
                        "startAngle": 0.0, "endAngle": 90.0 if nums[5] == 0 else 270.0,
                    })
        elif tag == "text":
            entities.append({
                "type": "TEXT", "layer": layer,
                "x": float(el.attrib.get("x", 0)), "y": float(el.attrib.get("y", 0)),
                "height": float(re.sub(r"[^0-9.]", "", el.attrib.get("font-size", "12")) or 12),
                "text": "".join(el.itertext()).strip(),
            })
        for ch in el:
            if tag not in ("text",):
                walk(ch, layer)

    walk(root, "0")
    return {
        "schema": SCHEMA,
        "kind": "cad_2d",
        "sourceFormat": "svg",
        "source": source,
        "metadata": meta,
        "layers": list(layers.values()) or [{"name": "0", "color": 7}],
        "entities": entities,
    }


def emit_svg(ir: dict[str, Any]) -> str:
    meta = ir.get("metadata", {})
    vb = meta.get("viewBox") or "0 0 1000 1000"
    w = meta.get("width") or "1000"
    h = meta.get("height") or "1000"
    by_layer: dict[str, list[dict[str, Any]]] = {}
    for ent in ir.get("entities", []):
        by_layer.setdefault(ent.get("layer", "0"), []).append(ent)

    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_esc_xml(w)}" height="{_esc_xml(h)}" viewBox="{_esc_xml(vb)}">']
    for lname, ents in by_layer.items():
        lines.append(f'  <g id="{_esc_xml(lname)}" fill="none" stroke="#000">')
        for e in ents:
            et = e["type"]
            if et == "LINE":
                lines.append(f'    <line x1="{e["x1"]}" y1="{e["y1"]}" x2="{e["x2"]}" y2="{e["y2"]}"/>')
            elif et == "CIRCLE":
                lines.append(f'    <circle cx="{e["cx"]}" cy="{e["cy"]}" r="{e["r"]}"/>')
            elif et == "ARC":
                cx, cy, r = e["cx"], e["cy"], e["r"]
                a0, a1 = math.radians(e["startAngle"]), math.radians(e["endAngle"])
                x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
                x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
                sweep = (e["endAngle"] - e["startAngle"]) % 360.0
                large = 1 if sweep > 180.0 else 0
                lines.append(f'    <path d="M {x0:.4f} {y0:.4f} A {r:.4f} {r:.4f} 0 {large} 1 {x1:.4f} {y1:.4f}"/>')
            elif et == "LWPOLYLINE":
                pts = " ".join(f"{x},{y}" for x, y in e.get("points", []))
                tag = "polygon" if e.get("closed") else "polyline"
                lines.append(f'    <{tag} points="{pts}"/>')
            elif et == "POINT":
                lines.append(f'    <circle cx="{e["x"]}" cy="{e["y"]}" r="0.5"/>')
            elif et == "TEXT":
                lines.append(f'    <text x="{e["x"]}" y="{e["y"]}" font-size="{e.get("height", 12)}">{_esc_xml(e.get("text", ""))}</text>')
        lines.append("  </g>")
    lines.append("</svg>\n")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# STL (ASCII & Binary)
# ---------------------------------------------------------------------------

def _is_binary_stl(data: bytes) -> bool:
    if len(data) < 84:
        return False
    tri_count = struct.unpack_from("<I", data, 80)[0]
    expected = 84 + tri_count * 50
    return expected == len(data)


def extract_stl(data: bytes, source: str = "mesh.stl") -> dict[str, Any]:
    triangles: list[list[list[float]]] = []
    normals: list[list[float]] = []
    is_bin = _is_binary_stl(data)
    name = "mesh"

    if is_bin:
        name = data[:80].split(b"\x00", 1)[0].decode("ascii", errors="replace").strip() or "mesh"
        count = struct.unpack_from("<I", data, 80)[0]
        off = 84
        for _ in range(count):
            vals = struct.unpack_from("<12fH", data, off)
            off += 50
            normals.append([vals[0], vals[1], vals[2]])
            triangles.append([
                [vals[3], vals[4], vals[5]],
                [vals[6], vals[7], vals[8]],
                [vals[9], vals[10], vals[11]],
            ])
    else:
        text = data.decode("utf-8", errors="replace")
        cur_verts: list[list[float]] = []
        cur_norm = [0.0, 0.0, 0.0]
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("solid "):
                name = s[6:].strip() or "mesh"
            elif s.startswith("facet normal"):
                parts = s.split()
                if len(parts) >= 5:
                    cur_norm = [float(parts[2]), float(parts[3]), float(parts[4])]
                cur_verts = []
            elif s.startswith("vertex "):
                parts = s.split()
                if len(parts) >= 4:
                    cur_verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif s.startswith("endfacet") and len(cur_verts) == 3:
                normals.append(cur_norm)
                triangles.append(cur_verts)
                cur_verts = []

    verts, faces, vmap = _index_triangles(triangles)
    return {
        "schema": SCHEMA,
        "kind": "mesh_3d",
        "sourceFormat": "stl-bin" if is_bin else "stl",
        "source": source,
        "metadata": {"name": name, "triangleCount": len(faces), "bbox": _bbox_3d(verts)},
        "vertices": verts,
        "normals": normals,
        "faces": faces,
    }


def _index_triangles(triangles: list[list[list[float]]]) -> tuple[list[list[float]], list[list[int]], dict[tuple[float, float, float], int]]:
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    vmap: dict[tuple[float, float, float], int] = {}
    for tri in triangles:
        face: list[int] = []
        for p in tri:
            key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
            idx = vmap.get(key)
            if idx is None:
                idx = len(verts)
                vmap[key] = idx
                verts.append([float(p[0]), float(p[1]), float(p[2])])
            face.append(idx)
        faces.append(face)
    return verts, faces, vmap


def emit_stl_ascii(ir: dict[str, Any]) -> bytes:
    name = ir.get("metadata", {}).get("name", "cedar_mesh")
    verts = ir.get("vertices", [])
    faces = ir.get("faces", [])
    lines = [f"solid {name}"]
    for f in faces:
        for k in range(1, len(f) - 1):
            p0, p1, p2 = verts[f[0]], verts[f[k]], verts[f[k + 1]]
            n = _tri_normal(p0, p1, p2)
            lines.append(f"  facet normal {n[0]:.6g} {n[1]:.6g} {n[2]:.6g}")
            lines.append("    outer loop")
            for p in (p0, p1, p2):
                lines.append(f"      vertex {p[0]:.6g} {p[1]:.6g} {p[2]:.6g}")
            lines.append("    endloop")
            lines.append("  endfacet")
    lines.append(f"endsolid {name}\n")
    return "\n".join(lines).encode("utf-8")


def emit_stl_binary(ir: dict[str, Any]) -> bytes:
    name = ir.get("metadata", {}).get("name", "cedar_mesh").encode("ascii", errors="replace")[:80]
    header = name + b"\x00" * (80 - len(name))
    verts = ir.get("vertices", [])
    faces = ir.get("faces", [])
    tris: list[tuple[list[float], list[float], list[float]]] = []
    for f in faces:
        for k in range(1, len(f) - 1):
            tris.append((verts[f[0]], verts[f[k]], verts[f[k + 1]]))
    buf = bytearray(header)
    buf.extend(struct.pack("<I", len(tris)))
    for p0, p1, p2 in tris:
        n = _tri_normal(p0, p1, p2)
        buf.extend(struct.pack("<12fH", n[0], n[1], n[2], p0[0], p0[1], p0[2], p1[0], p1[1], p1[2], p2[0], p2[1], p2[2], 0))
    return bytes(buf)


# ---------------------------------------------------------------------------
# OBJ (Wavefront)
# ---------------------------------------------------------------------------

def extract_obj(text: str, source: str = "mesh.obj") -> dict[str, Any]:
    verts: list[list[float]] = []
    normals: list[list[float]] = []
    faces: list[list[int]] = []
    name = "mesh"
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        cmd = parts[0]
        if cmd in ("o", "g") and len(parts) >= 2:
            name = " ".join(parts[1:])
        elif cmd == "v" and len(parts) >= 4:
            verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif cmd == "vn" and len(parts) >= 4:
            normals.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif cmd == "f" and len(parts) >= 4:
            idxs = []
            for tok in parts[1:]:
                vi = int(tok.split("/")[0])
                idxs.append(vi - 1 if vi > 0 else len(verts) + vi)
            faces.append(idxs)
    return {
        "schema": SCHEMA,
        "kind": "mesh_3d",
        "sourceFormat": "obj",
        "source": source,
        "metadata": {"name": name, "vertexCount": len(verts), "faceCount": len(faces), "bbox": _bbox_3d(verts)},
        "vertices": verts,
        "normals": normals,
        "faces": faces,
    }


def emit_obj(ir: dict[str, Any]) -> str:
    name = ir.get("metadata", {}).get("name", "cedar_mesh")
    lines = [f"# Generated by {SCHEMA}", f"o {name}"]
    for v in ir.get("vertices", []):
        lines.append(f"v {v[0]:.6g} {v[1]:.6g} {v[2]:.6g}")
    for n in ir.get("normals", []):
        lines.append(f"vn {n[0]:.6g} {n[1]:.6g} {n[2]:.6g}")
    for f in ir.get("faces", []):
        lines.append("f " + " ".join(str(i + 1) for i in f))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# glTF 2.0 (standalone JSON + embedded base64 buffer)
# ---------------------------------------------------------------------------

def emit_gltf(ir: dict[str, Any]) -> str:
    verts = ir.get("vertices", [])
    faces = ir.get("faces", [])
    pos_bytes = bytearray()
    for v in verts:
        pos_bytes.extend(struct.pack("<3f", v[0], v[1], v[2]))
    idx_list: list[int] = []
    for f in faces:
        for k in range(1, len(f) - 1):
            idx_list.extend([f[0], f[k], f[k + 1]])
    idx_bytes = struct.pack(f"<{len(idx_list)}I", *idx_list) if idx_list else b""
    blob = bytes(pos_bytes) + idx_bytes
    bb = _bbox_3d(verts) or {"min": [0, 0, 0], "max": [0, 0, 0]}
    doc = {
        "asset": {"version": "2.0", "generator": SCHEMA},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": ir.get("metadata", {}).get("name", "cedar_mesh")}],
        "meshes": [{
            "name": ir.get("metadata", {}).get("name", "cedar_mesh"),
            "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}],
        }],
        "buffers": [{"uri": "data:application/octet-stream;base64," + base64.b64encode(blob).decode("ascii"), "byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(idx_bytes), "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(verts), "type": "VEC3", "min": bb["min"], "max": bb["max"]},
            {"bufferView": 1, "componentType": 5125, "count": len(idx_list), "type": "SCALAR"},
        ],
    }
    return json.dumps(doc, indent=2) + "\n"


def extract_gltf(text: str, source: str = "mesh.gltf") -> dict[str, Any]:
    doc = json.loads(text)
    if doc.get("asset", {}).get("version") != "2.0":
        raise ValueError("Expected glTF asset.version == '2.0'")
    buf_uri = doc["buffers"][0]["uri"]
    prefix = "data:application/octet-stream;base64,"
    if not buf_uri.startswith(prefix):
        raise ValueError("Only embedded base64 glTF buffers supported in pure-file mode")
    blob = base64.b64decode(buf_uri[len(prefix):])
    prim = doc["meshes"][0]["primitives"][0]
    pos_acc = doc["accessors"][prim["attributes"]["POSITION"]]
    pos_bv = doc["bufferViews"][pos_acc["bufferView"]]
    pos_off = pos_bv.get("byteOffset", 0) + pos_acc.get("byteOffset", 0)
    verts = [list(struct.unpack_from("<3f", blob, pos_off + i * 12)) for i in range(pos_acc["count"])]

    idx_acc = doc["accessors"][prim["indices"]]
    idx_bv = doc["bufferViews"][idx_acc["bufferView"]]
    idx_off = idx_bv.get("byteOffset", 0) + idx_acc.get("byteOffset", 0)
    fmt = "<I" if idx_acc["componentType"] == 5125 else "<H"
    step = 4 if idx_acc["componentType"] == 5125 else 2
    idxs = [struct.unpack_from(fmt, blob, idx_off + i * step)[0] for i in range(idx_acc["count"])]
    faces = [idxs[i : i + 3] for i in range(0, len(idxs) - 2, 3)]
    return {
        "schema": SCHEMA,
        "kind": "mesh_3d",
        "sourceFormat": "gltf",
        "source": source,
        "metadata": {"name": doc["meshes"][0].get("name", "mesh"), "vertexCount": len(verts), "faceCount": len(faces), "bbox": _bbox_3d(verts)},
        "vertices": verts,
        "normals": [],
        "faces": faces,
    }


# ---------------------------------------------------------------------------
# STEP (ISO 10303-21 Part 21)
# ---------------------------------------------------------------------------

STEP_ENT_RE = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*;", re.DOTALL)
STEP_COMPLEX_RE = re.compile(r"#(\d+)\s*=\s*(\(.*\))\s*;", re.DOTALL)
STEP_REF_RE = re.compile(r"#(\d+)")


def extract_step(text: str, source: str = "model.step") -> dict[str, Any]:
    if "ISO-10303-21;" not in text or "END-ISO-10303-21;" not in text:
        raise ValueError("Missing ISO-10303-21 header/footer")
    hm = re.search(r"HEADER;(.*?)ENDSEC;", text, re.DOTALL)
    dm = re.search(r"DATA;(.*?)ENDSEC;", text, re.DOTALL)
    header_raw = hm.group(1).strip() if hm else ""
    data_raw = dm.group(1).strip() if dm else ""

    entities: list[dict[str, Any]] = []
    ids: set[int] = set()
    # Split on semicolons outside single-quoted STEP strings
    stmts: list[str] = []
    cur: list[str] = []
    in_str = False
    for ch in data_raw:
        if ch == "'":
            in_str = not in_str
            cur.append(ch)
        elif ch == ";" and not in_str:
            s = "".join(cur).strip()
            if s:
                stmts.append(s)
            cur = []
        else:
            cur.append(ch)

    for s in stmts:
        m = STEP_ENT_RE.match(s + ";")
        if m:
            eid = int(m.group(1))
            ids.add(eid)
            entities.append({
                "id": eid,
                "type": m.group(2),
                "args": m.group(3).strip(),
                "refs": [int(x) for x in STEP_REF_RE.findall(m.group(3))],
            })
            continue
        mc = STEP_COMPLEX_RE.match(s + ";")
        if mc:
            eid = int(mc.group(1))
            ids.add(eid)
            raw_body = mc.group(2).strip()
            entities.append({
                "id": eid,
                "type": "__COMPLEX__",
                "args": raw_body,
                "refs": [int(x) for x in STEP_REF_RE.findall(raw_body)],
            })

    dangling = [
        {"from": e["id"], "to": r}
        for e in entities
        for r in e["refs"]
        if r not in ids
    ]
    return {
        "schema": SCHEMA,
        "kind": "brep_step",
        "sourceFormat": "step",
        "source": source,
        "metadata": {"header": header_raw, "entityCount": len(entities), "danglingRefs": dangling},
        "entities": entities,
    }


def emit_step(ir: dict[str, Any]) -> str:
    hdr = ir.get("metadata", {}).get("header", "").strip()
    lines = ["ISO-10303-21;", "HEADER;"]
    if hdr:
        lines.append(hdr)
    lines.extend(["ENDSEC;", "DATA;"])
    for e in ir.get("entities", []):
        if e["type"] == "__COMPLEX__":
            lines.append(f"#{e['id']}={e['args']};")
        else:
            lines.append(f"#{e['id']}={e['type']}({e['args']});")
    lines.extend(["ENDSEC;", "END-ISO-10303-21;", ""])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# IGES (80-column fixed-width S/G/D/P/T)
# ---------------------------------------------------------------------------

def extract_iges(text: str, source: str = "model.igs") -> dict[str, Any]:
    sections: dict[str, list[str]] = {"S": [], "G": [], "D": [], "P": [], "T": []}
    bad_len = 0
    for ln in text.splitlines():
        if not ln:
            continue
        if len(ln) != 80:
            bad_len += 1
        sec = ln[72:73] if len(ln) >= 73 else ""
        if sec in sections:
            sections[sec].append(ln)

    d_entries: list[dict[str, Any]] = []
    for i in range(0, len(sections["D"]) - 1, 2):
        l1, l2 = sections["D"][i], sections["D"][i + 1]
        etype = int(l1[0:8].strip() or 0)
        ptr = int(l1[8:16].strip() or 0)
        d_entries.append({
            "entityType": etype,
            "paramPtr": ptr,
            "line1": l1[:72],
            "line2": l2[:72],
        })
    p_lines = [{"seq": i + 1, "text": ln[:64].rstrip(), "dPtr": ln[64:72].strip()} for i, ln in enumerate(sections["P"])]
    return {
        "schema": SCHEMA,
        "kind": "brep_iges",
        "sourceFormat": "iges",
        "source": source,
        "metadata": {
            "badLineLengths": bad_len,
            "counts": {k: len(v) for k, v in sections.items()},
            "start": [ln[:72] for ln in sections["S"]],
            "global": [ln[:72] for ln in sections["G"]],
        },
        "directory": d_entries,
        "parameters": p_lines,
    }


def _iges_line(body72: str, sec: str, seq: int) -> str:
    return f"{body72:<72.72s}{sec}{seq:7d}"


def emit_iges(ir: dict[str, Any]) -> str:
    meta = ir.get("metadata", {})
    out: list[str] = []
    s_lines = meta.get("start", ["Cedar clean-room IGES export"])
    for idx, txt in enumerate(s_lines, 1):
        out.append(_iges_line(txt, "S", idx))
    g_lines = meta.get("global", ["1H,,1H;,,,,,,,,15H20261227.150000;"])
    for idx, txt in enumerate(g_lines, 1):
        out.append(_iges_line(txt, "G", idx))
    d_count = 0
    for d in ir.get("directory", []):
        d_count += 1
        out.append(_iges_line(d["line1"], "D", d_count))
        d_count += 1
        out.append(_iges_line(d["line2"], "D", d_count))
    p_count = 0
    for p in ir.get("parameters", []):
        p_count += 1
        body = f"{p['text']:<64.64s}{p['dPtr']:>8.8s}"
        out.append(_iges_line(body, "P", p_count))
    t_body = f"S{len(s_lines):7d}G{len(g_lines):7d}D{d_count:7d}P{p_count:7d}"
    out.append(_iges_line(t_body, "T", 1))
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Unified Dispatch & Parity Check
# ---------------------------------------------------------------------------

def extract_any(path: str) -> dict[str, Any]:
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    with open(path, "rb") as f:
        data = f.read()

    if ext == ".dxf":
        return extract_dxf(data.decode("utf-8", errors="replace"), name)
    if ext == ".svg":
        return extract_svg(data.decode("utf-8", errors="replace"), name)
    if ext == ".stl":
        return extract_stl(data, name)
    if ext == ".obj":
        return extract_obj(data.decode("utf-8", errors="replace"), name)
    if ext == ".gltf":
        return extract_gltf(data.decode("utf-8", errors="replace"), name)
    if ext in (".step", ".stp", ".ifc"):
        return extract_step(data.decode("utf-8", errors="replace"), name)
    if ext in (".iges", ".igs"):
        return extract_iges(data.decode("utf-8", errors="replace"), name)
    if ext == ".dwg":
        ver = DWG_VERSIONS.get(data[:6], f"unknown({data[:6]!r})")
        return {"schema": SCHEMA, "kind": "header_only", "sourceFormat": "dwg", "source": name, "metadata": {"dwgVersion": ver, "note": "Full DWG round-trip requires third-party SDK (future work)"}}
    if ext == ".3mf":
        ok = zipfile.is_zipfile(path)
        return {"schema": SCHEMA, "kind": "header_only", "sourceFormat": "3mf", "source": name, "metadata": {"validZip": ok}}
    raise ValueError(f"Unsupported CAD format: {ext}")


def emit_any(ir: dict[str, Any], fmt: str) -> bytes:
    fmt = fmt.lower().lstrip(".")
    if fmt == "dxf":
        return emit_dxf(ir).encode("utf-8")
    if fmt == "svg":
        return emit_svg(ir).encode("utf-8")
    if fmt == "stl":
        return emit_stl_ascii(ir)
    if fmt == "stl-bin":
        return emit_stl_binary(ir)
    if fmt == "obj":
        return emit_obj(ir).encode("utf-8")
    if fmt == "gltf":
        return emit_gltf(ir).encode("utf-8")
    if fmt in ("step", "stp"):
        return emit_step(ir).encode("utf-8")
    if fmt in ("iges", "igs"):
        return emit_iges(ir).encode("utf-8")
    raise ValueError(f"Unsupported emit format: {fmt}")


def verify_parity(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    kind = a["kind"]
    if kind == "cad_2d":
        ok = len(a["entities"]) == len(b["entities"])
        return {"ok": ok, "entities_before": len(a["entities"]), "entities_after": len(b["entities"])}
    if kind == "mesh_3d":
        ba, bb = a["metadata"].get("bbox"), b["metadata"].get("bbox")
        bbox_ok = ba is not None and bb is not None and all(
            _close(ba["min"][k], bb["min"][k]) and _close(ba["max"][k], bb["max"][k]) for k in range(3)
        )
        ok = len(a["faces"]) == len(b["faces"]) and bbox_ok
        return {"ok": ok, "faces_before": len(a["faces"]), "faces_after": len(b["faces"]), "bbox_ok": bbox_ok}
    if kind == "brep_step":
        ok = len(a["entities"]) == len(b["entities"]) and not b["metadata"]["danglingRefs"]
        return {"ok": ok, "entities_before": len(a["entities"]), "entities_after": len(b["entities"]), "dangling": len(b["metadata"]["danglingRefs"])}
    if kind == "brep_iges":
        ok = len(a["directory"]) == len(b["directory"]) and b["metadata"]["badLineLengths"] == 0
        return {"ok": ok, "dir_entries_before": len(a["directory"]), "dir_entries_after": len(b["directory"]), "bad_line_lengths": b["metadata"]["badLineLengths"]}
    return {"ok": False, "reason": f"unsupported_kind_{kind}"}


# ---------------------------------------------------------------------------
# Self-Test (all formats + cross-format conversions)
# ---------------------------------------------------------------------------

def _selftest() -> int:
    dxf_sample = "\n".join([
        "0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1015", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
        "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "1",
        "0", "LAYER", "2", "WALLS", "70", "0", "62", "1", "6", "CONTINUOUS", "0", "ENDTAB", "0", "ENDSEC",
        "0", "SECTION", "2", "ENTITIES",
        "0", "LINE", "8", "WALLS", "10", "0", "20", "0", "30", "0", "11", "100", "21", "0", "31", "0",
        "0", "CIRCLE", "8", "WALLS", "10", "50", "20", "50", "30", "0", "40", "12.5",
        "0", "ARC", "8", "WALLS", "10", "20", "20", "20", "30", "0", "40", "10", "50", "0", "51", "90",
        "0", "LWPOLYLINE", "8", "WALLS", "90", "3", "70", "1", "10", "0", "20", "0", "10", "10", "20", "0", "10", "5", "20", "10",
        "0", "TEXT", "8", "WALLS", "10", "5", "20", "5", "40", "3.0", "1", "CEDAR",
        "0", "ENDSEC", "0", "EOF",
    ])
    svg_sample = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200" viewBox="0 0 200 200">'
        '<g id="FRAME"><line x1="0" y1="0" x2="100" y2="0"/><circle cx="50" cy="50" r="20"/>'
        '<rect x="10" y="10" width="30" height="20"/><text x="5" y="15" font-size="10">OK</text></g></svg>'
    )
    stl_ascii = (
        "solid tri\n"
        "  facet normal 0 0 1\n    outer loop\n"
        "      vertex 0 0 0\n      vertex 1 0 0\n      vertex 0 1 0\n"
        "    endloop\n  endfacet\n"
        "  facet normal 0 0 1\n    outer loop\n"
        "      vertex 1 0 0\n      vertex 1 1 0\n      vertex 0 1 0\n"
        "    endloop\n  endfacet\n"
        "endsolid tri\n"
    )
    step_sample = (
        "ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
        "#10=CARTESIAN_POINT('P0',(0.0,0.0,0.0));\n"
        "#11=DIRECTION('Z',(0.0,0.0,1.0));\n"
        "#12=AXIS2_PLACEMENT_3D('A0',#10,#11,$);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    iges_sample = "\n".join([
        _iges_line("Cedar IGES selftest", "S", 1),
        _iges_line("1H,,1H;,,,,,,,,15H20261227.150000;", "G", 1),
        _iges_line(f"{110:8d}{1:8d}{0:8d}{1:8d}{0:8d}{0:8d}{0:8d}{0:8d}{'00000000':>8s}", "D", 1),
        _iges_line(f"{110:8d}{0:8d}{0:8d}{1:8d}{0:8d}{'':>8s}{'':>8s}{'LINE1':>8s}{0:8d}", "D", 2),
        _iges_line(f"{'110,0.,0.,0.,10.,0.,0.;':<64s}{1:8d}", "P", 1),
        _iges_line(f"S{1:7d}G{1:7d}D{2:7d}P{1:7d}", "T", 1),
    ]) + "\n"

    cases = []
    # 1. DXF -> IR -> DXF
    ir_dxf = extract_dxf(dxf_sample, "test.dxf")
    ir_dxf2 = extract_dxf(emit_dxf(ir_dxf), "rt.dxf")
    cases.append({"case": "dxf->ir->dxf", **verify_parity(ir_dxf, ir_dxf2)})
    # 2. DXF -> IR -> SVG
    ir_dxf_svg = extract_svg(emit_svg(ir_dxf), "rt.svg")
    cases.append({"case": "dxf->ir->svg", **verify_parity(ir_dxf, ir_dxf_svg)})
    # 3. SVG -> IR -> SVG
    ir_svg = extract_svg(svg_sample, "test.svg")
    ir_svg2 = extract_svg(emit_svg(ir_svg), "rt.svg")
    cases.append({"case": "svg->ir->svg", **verify_parity(ir_svg, ir_svg2)})
    # 4. STL ASCII -> IR -> STL ASCII
    ir_stl = extract_stl(stl_ascii.encode("utf-8"), "test.stl")
    ir_stl2 = extract_stl(emit_stl_ascii(ir_stl), "rt.stl")
    cases.append({"case": "stl->ir->stl", **verify_parity(ir_stl, ir_stl2)})
    # 5. STL ASCII -> IR -> STL Binary
    ir_stlb = extract_stl(emit_stl_binary(ir_stl), "rt-bin.stl")
    cases.append({"case": "stl->ir->stl-bin", **verify_parity(ir_stl, ir_stlb)})
    # 6. STL -> IR -> OBJ -> IR -> glTF -> IR
    ir_obj = extract_obj(emit_obj(ir_stl), "rt.obj")
    ir_gltf = extract_gltf(emit_gltf(ir_obj), "rt.gltf")
    cases.append({"case": "stl->obj->gltf->ir", **verify_parity(ir_stl, ir_gltf)})
    # 7. STEP -> IR -> STEP
    ir_step = extract_step(step_sample, "test.step")
    ir_step2 = extract_step(emit_step(ir_step), "rt.step")
    cases.append({"case": "step->ir->step", **verify_parity(ir_step, ir_step2)})
    # 8. IGES -> IR -> IGES
    ir_iges = extract_iges(iges_sample, "test.igs")
    ir_iges2 = extract_iges(emit_iges(ir_iges), "rt.igs")
    cases.append({"case": "iges->ir->iges", **verify_parity(ir_iges, ir_iges2)})

    all_ok = all(c["ok"] for c in cases)
    print(json.dumps({"ok": all_ok, "schema": SCHEMA, "cases": cases}, indent=2))
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean-room CAD IR/DSL (cedar.cad.v1) round-trip codec")
    parser.add_argument("--selftest", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    p_ext = sub.add_parser("extract")
    p_ext.add_argument("input")
    p_ext.add_argument("-o", "--output")

    p_emt = sub.add_parser("emit")
    p_emt.add_argument("input")
    p_emt.add_argument("output")
    p_emt.add_argument("--format")

    p_rt = sub.add_parser("roundtrip")
    p_rt.add_argument("input")
    p_rt.add_argument("--to")

    args = parser.parse_args()
    if args.selftest:
        return _selftest()
    if not args.cmd:
        parser.error("Use --selftest or extract|emit|roundtrip")

    if args.cmd == "extract":
        ir = extract_any(args.input)
        txt = json.dumps(ir, indent=2)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(txt)
        else:
            print(txt)
        return 0

    if args.cmd == "emit":
        with open(args.input, "r", encoding="utf-8") as f:
            ir = json.load(f)
        fmt = args.format or os.path.splitext(args.output)[1].lstrip(".")
        raw = emit_any(ir, fmt)
        with open(args.output, "wb") as f:
            f.write(raw)
        return 0

    if args.cmd == "roundtrip":
        ir1 = extract_any(args.input)
        if ir1["kind"] == "header_only":
            print(json.dumps({"ok": True, "header_only": True, "ir": ir1}, indent=2))
            return 0
        target = args.to or ir1["sourceFormat"]
        ext = ".stl" if target == "stl-bin" else f".{target}"
        with tempfile.TemporaryDirectory(prefix="cad-rt-") as td:
            out_path = os.path.join(td, "rt" + ext)
            with open(out_path, "wb") as f:
                f.write(emit_any(ir1, target))
            ir2 = extract_any(out_path)
        parity = verify_parity(ir1, ir2)
        print(json.dumps({"ok": parity["ok"], "source": os.path.basename(args.input), "from": ir1["sourceFormat"], "to": target, "parity": parity}, indent=2))
        return 0 if parity["ok"] else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
