#!/usr/bin/env python3
"""Clean-room `cedar.figure.v1` direct native-object emitter (no SVG bottleneck).

Implements the architecture mandated in `SemperSupra/figure-studio-private#56`:
compiles typed semantic IR/DSL (`nodes`, `edges`, `layers`, `properties`, `theme`)
**directly** into native target objects/types — SVG is a sibling output only.

Emitters (pure stdlib Python, zero third-party packages, zero GUI):
  - `vsdx` : Native Visio OPC package (`Shape`, `Geometry`, `Property`, `Connect`,
             `PageSheet`, `docProps/{core,app}.xml`, `windows.xml`)
  - `pptx` : Native PowerPoint OOXML package (`p:sp`, `p:cxnSp`, `p:txBody`,
             `a:xfrm`, `a:theme` from `cedar.theme.v1`, `slideLayouts`, `slideMasters`)
  - `dxf`  : Native AutoCAD R2000+ DXF entities (via `roundtrip_cad_ir.emit_dxf`)
  - `svg`  : Sibling vector output directly from IR (never an intermediate)

Usage:
  python emit_figure_native.py --selftest [--com-check]
  python emit_figure_native.py <figure.json> <out.{vsdx|pptx|dxf|svg}>
"""

from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import sys
import tempfile
import zipfile
from typing import Any

from roundtrip_cad_ir import emit_dxf, extract_dxf
from validate_ooxml_opc import validate_ooxml_bytes
from validate_vsdx_opc import run_com_check as visio_com_check, validate_package_bytes as validate_vsdx_bytes

SCHEMA = "cedar.figure.v1"
EMU_PER_IN = 914400
PT_TO_EMU = 12700


def _esc(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _hex6(c: str, default: str = "156082") -> str:
    s = (c or "").strip().lstrip("#")
    return s.upper() if len(s) == 6 else default


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _node_map(ir: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(n["id"]): n for n in ir.get("nodes", [])}


# ---------------------------------------------------------------------------
# Direct Native Visio (.vsdx) Emitter
# ---------------------------------------------------------------------------

def emit_vsdx_bytes(ir: dict[str, Any]) -> bytes:
    hdr = '<?xml version="1.0" encoding="utf-8"?>\n'
    now = _now_iso()
    page = ir.get("page", {})
    pw = float(page.get("widthIn", 11.0))
    ph = float(page.get("heightIn", 8.5))
    title = ir.get("title", "Cedar Figure")
    nodes = ir.get("nodes", [])
    edges = ir.get("edges", [])
    nmap = _node_map(ir)

    shapes_xml: list[str] = []
    id_by_node: dict[str, int] = {}
    next_id = 1
    for n in nodes:
        sid = next_id
        next_id += 1
        id_by_node[str(n["id"])] = sid
        x = float(n.get("x", 1.0))
        y = float(n.get("y", 1.0))
        w = float(n.get("w", 2.0))
        h = float(n.get("h", 0.9))
        pin_x = x + w / 2.0
        pin_y = ph - (y + h / 2.0)  # Visio Y axis is bottom-up
        fill = "#" + _hex6(n.get("fill", "#E8F1F5"), "E8F1F5")
        stroke = "#" + _hex6(n.get("stroke", "#156082"), "156082")
        label = _esc(n.get("label", n["id"]))
        props = n.get("properties", {})
        prop_sec = ""
        if props:
            rows = []
            for k, v in props.items():
                rows.append(
                    f'<Row N="{_esc(k)}"><Cell N="Label" V="{_esc(k)}"/><Cell N="Value" V="{_esc(str(v))}" U="STR"/><Cell N="Type" V="0"/></Row>'
                )
            prop_sec = f'<Section N="Property">{"".join(rows)}</Section>'
        shapes_xml.append(
            f'<Shape ID="{sid}" NameU="{_esc(n["id"])}" Name="{label}" Type="Shape">'
            f'<Cell N="PinX" V="{pin_x:.4f}"/><Cell N="PinY" V="{pin_y:.4f}"/>'
            f'<Cell N="Width" V="{w:.4f}"/><Cell N="Height" V="{h:.4f}"/>'
            f'<Cell N="LocPinX" V="{w/2:.4f}"/><Cell N="LocPinY" V="{h/2:.4f}"/>'
            f'<Cell N="FillForegnd" V="{fill}"/><Cell N="LineColor" V="{stroke}"/>'
            f'<Section N="Geometry" IX="0">'
            f'<Row T="MoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
            f'<Row T="LineTo" IX="2"><Cell N="X" V="{w:.4f}"/><Cell N="Y" V="0"/></Row>'
            f'<Row T="LineTo" IX="3"><Cell N="X" V="{w:.4f}"/><Cell N="Y" V="{h:.4f}"/></Row>'
            f'<Row T="LineTo" IX="4"><Cell N="X" V="0"/><Cell N="Y" V="{h:.4f}"/></Row>'
            f'<Row T="LineTo" IX="5"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
            f'</Section>{prop_sec}<Text>{label}</Text></Shape>'
        )

    connects_xml: list[str] = []
    for e in edges:
        src = nmap.get(str(e["from"]))
        dst = nmap.get(str(e["to"]))
        if not src or not dst:
            continue
        cid = next_id
        next_id += 1
        bx = float(src["x"]) + float(src.get("w", 2.0)) / 2.0
        by = ph - (float(src["y"]) + float(src.get("h", 0.9)) / 2.0)
        ex = float(dst["x"]) + float(dst.get("w", 2.0)) / 2.0
        ey = ph - (float(dst["y"]) + float(dst.get("h", 0.9)) / 2.0)
        elabel = _esc(e.get("label", ""))
        shapes_xml.append(
            f'<Shape ID="{cid}" NameU="{_esc(e.get("id", f"edge-{cid}"))}" Type="Shape">'
            f'<Cell N="ObjType" V="2"/><Cell N="EndArrow" V="4"/>'
            f'<Cell N="BeginX" V="{bx:.4f}"/><Cell N="BeginY" V="{by:.4f}"/>'
            f'<Cell N="EndX" V="{ex:.4f}"/><Cell N="EndY" V="{ey:.4f}"/>'
            f'<Cell N="LineColor" V="#{_hex6(e.get("stroke", "#44546A"), "44546A")}"/>'
            f'<Section N="Geometry" IX="0">'
            f'<Row T="MoveTo" IX="1"><Cell N="X" V="0"/><Cell N="Y" V="0"/></Row>'
            f'<Row T="LineTo" IX="2"><Cell N="X" V="{ex - bx:.4f}"/><Cell N="Y" V="{ey - by:.4f}"/></Row>'
            f'</Section>'
            + (f'<Text>{elabel}</Text>' if elabel else '')
            + '</Shape>'
        )
        sid_from = id_by_node[str(e["from"])]
        sid_to = id_by_node[str(e["to"])]
        connects_xml.append(f'<Connect FromSheet="{cid}" FromCell="BeginX" FromPart="9" ToSheet="{sid_from}" ToCell="PinX" ToPart="3"/>')
        connects_xml.append(f'<Connect FromSheet="{cid}" FromCell="EndX" FromPart="12" ToSheet="{sid_to}" ToCell="PinX" ToPart="3"/>')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("[Content_Types].xml", hdr + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                    '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
                    '<Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/>'
                    '<Override PartName="/visio/windows.xml" ContentType="application/vnd.ms-visio.windows+xml"/>'
                    '<Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/>'
                    '<Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/>'
                    '</Types>')
        zf.writestr("_rels/.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/>'
                    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                    '</Relationships>')
        zf.writestr("docProps/core.xml", hdr + f'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>{_esc(title)}</dc:title><dc:creator>{SCHEMA}</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        zf.writestr("docProps/app.xml", hdr + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Microsoft Visio</Application><AppVersion>16.0000</AppVersion></Properties>')
        zf.writestr("visio/document.xml", hdr + '<VisioDocument xmlns="http://schemas.microsoft.com/office/visio/2012/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve"><DocumentSettings TopPage="0"><GlueSettings>9</GlueSettings><SnapSettings>65847</SnapSettings></DocumentSettings></VisioDocument>')
        zf.writestr("visio/_rels/document.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/pages" Target="pages/pages.xml"/>'
                    '<Relationship Id="rId2" Type="http://schemas.microsoft.com/visio/2010/relationships/windows" Target="windows.xml"/>'
                    '</Relationships>')
        zf.writestr("visio/windows.xml", hdr + '<Windows ClientWidth="1280" ClientHeight="720" xmlns="http://schemas.microsoft.com/office/visio/2012/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve"><Window ID="0" WindowType="Drawing" WindowState="1073742848" WindowLeft="0" WindowTop="0" WindowWidth="1280" WindowHeight="720" Page="0"/></Windows>')
        zf.writestr("visio/pages/pages.xml", hdr + f'<Pages xmlns="http://schemas.microsoft.com/office/visio/2012/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve"><Page ID="0" NameU="Page-1" Name="Page-1"><PageSheet><Cell N="PageWidth" V="{pw:.4f}"/><Cell N="PageHeight" V="{ph:.4f}"/></PageSheet><Rel r:id="rId1"/></Page></Pages>')
        zf.writestr("visio/pages/_rels/pages.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/page" Target="page1.xml"/></Relationships>')
        zf.writestr("visio/pages/page1.xml", hdr + '<PageContents xmlns="http://schemas.microsoft.com/office/visio/2012/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xml:space="preserve">'
                    f'<Shapes>{"".join(shapes_xml)}</Shapes>'
                    + (f'<Connects>{"".join(connects_xml)}</Connects>' if connects_xml else '')
                    + '</PageContents>')
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Direct Native PowerPoint (.pptx) Emitter
# ---------------------------------------------------------------------------

def emit_pptx_bytes(ir: dict[str, Any]) -> bytes:
    hdr = '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n'
    now = _now_iso()
    page = ir.get("page", {})
    sw = int(float(page.get("widthIn", 13.333)) * EMU_PER_IN)
    sh = int(float(page.get("heightIn", 7.5)) * EMU_PER_IN)
    title = ir.get("title", "Cedar Figure")
    theme = ir.get("theme", {})
    accent1 = _hex6(theme.get("accent1", "#156082"), "156082")
    major_font = _esc(theme.get("major_font", "Calibri Light"))
    minor_font = _esc(theme.get("minor_font", "Calibri"))
    nmap = _node_map(ir)

    sp_tree: list[str] = [
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>',
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>',
    ]
    sid = 2
    for n in ir.get("nodes", []):
        x = int(float(n.get("x", 1.0)) * EMU_PER_IN)
        y = int(float(n.get("y", 1.0)) * EMU_PER_IN)
        cx = int(float(n.get("w", 2.0)) * EMU_PER_IN)
        cy = int(float(n.get("h", 0.9)) * EMU_PER_IN)
        fill = _hex6(n.get("fill", "#E8F1F5"), "E8F1F5")
        stroke = _hex6(n.get("stroke", "#" + accent1), accent1)
        label = _esc(n.get("label", n["id"]))
        sp_tree.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{_esc(n["id"])}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="roundRect"><a:avLst/></a:prstGeom>'
            f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill>'
            f'<a:ln w="{int(1.25 * PT_TO_EMU)}"><a:solidFill><a:srgbClr val="{stroke}"/></a:solidFill></a:ln>'
            f'</p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" anchor="ctr"/><a:lstStyle/>'
            f'<a:p><a:pPr algn="ctr"/><a:r><a:rPr lang="en-US" sz="1400"><a:solidFill><a:srgbClr val="111827"/></a:solidFill></a:rPr><a:t>{label}</a:t></a:r></a:p>'
            f'</p:txBody></p:sp>'
        )
        sid += 1

    for e in ir.get("edges", []):
        src = nmap.get(str(e["from"]))
        dst = nmap.get(str(e["to"]))
        if not src or not dst:
            continue
        x1 = (float(src["x"]) + float(src.get("w", 2.0))) * EMU_PER_IN
        y1 = (float(src["y"]) + float(src.get("h", 0.9)) / 2.0) * EMU_PER_IN
        x2 = float(dst["x"]) * EMU_PER_IN
        y2 = (float(dst["y"]) + float(dst.get("h", 0.9)) / 2.0) * EMU_PER_IN
        off_x, off_y = int(min(x1, x2)), int(min(y1, y2))
        ext_x, ext_y = max(1, int(abs(x2 - x1))), max(1, int(abs(y2 - y1)))
        flip_h = ' flipH="1"' if x2 < x1 else ""
        flip_v = ' flipV="1"' if y2 < y1 else ""
        stroke = _hex6(e.get("stroke", "#44546A"), "44546A")
        sp_tree.append(
            f'<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="{sid}" name="{_esc(e.get("id", f"edge-{sid}"))}"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>'
            f'<p:spPr><a:xfrm{flip_h}{flip_v}><a:off x="{off_x}" y="{off_y}"/><a:ext cx="{ext_x}" cy="{ext_y}"/></a:xfrm>'
            f'<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            f'<a:ln w="{int(1.25 * PT_TO_EMU)}"><a:solidFill><a:srgbClr val="{stroke}"/></a:solidFill><a:tailEnd type="triangle"/></a:ln>'
            f'</p:spPr></p:cxnSp>'
        )
        sid += 1

    theme_xml = hdr + (
        f'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Cedar Theme">'
        f'<a:themeElements>'
        f'<a:clrScheme name="Cedar">'
        f'<a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        f'<a:dk2><a:srgbClr val="0E2841"/></a:dk2><a:lt2><a:srgbClr val="E8E8E8"/></a:lt2>'
        f'<a:accent1><a:srgbClr val="{accent1}"/></a:accent1><a:accent2><a:srgbClr val="E97132"/></a:accent2>'
        f'<a:accent3><a:srgbClr val="196B24"/></a:accent3><a:accent4><a:srgbClr val="0F9ED5"/></a:accent4>'
        f'<a:accent5><a:srgbClr val="A02B93"/></a:accent5><a:accent6><a:srgbClr val="4EA72E"/></a:accent6>'
        f'<a:hlink><a:srgbClr val="467886"/></a:hlink><a:folHlink><a:srgbClr val="96607D"/></a:folHlink>'
        f'</a:clrScheme>'
        f'<a:fontScheme name="Cedar">'
        f'<a:majorFont><a:latin typeface="{major_font}"/></a:majorFont>'
        f'<a:minorFont><a:latin typeface="{minor_font}"/></a:minorFont>'
        f'</a:fontScheme>'
        f'<a:fmtScheme name="Cedar"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        f'<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        f'<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        f'<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
        f'</a:themeElements></a:theme>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("[Content_Types].xml", hdr + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                    '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
                    '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
                    '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                    '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
                    '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
                    '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
                    '</Types>')
        zf.writestr("_rels/.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
                    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                    '</Relationships>')
        zf.writestr("docProps/core.xml", hdr + f'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>{_esc(title)}</dc:title><dc:creator>{SCHEMA}</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        zf.writestr("docProps/app.xml", hdr + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Cedar Figure</Application><Slides>1</Slides></Properties>')
        zf.writestr("ppt/presentation.xml", hdr + f'<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst><p:sldSz cx="{sw}" cy="{sh}"/><p:notesSz cx="{sh}" cy="{sw}"/></p:presentation>')
        zf.writestr("ppt/_rels/presentation.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
                    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
                    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
                    '</Relationships>')
        zf.writestr("ppt/theme/theme1.xml", theme_xml)
        zf.writestr("ppt/slideMasters/slideMaster1.xml", hdr + '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>')
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                    '</Relationships>')
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", hdr + '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank"><p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld></p:sldLayout>')
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>')
        zf.writestr("ppt/slides/slide1.xml", hdr + f'<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree>{"".join(sp_tree)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", hdr + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>')
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Direct Native DXF Emitter (via cedar.cad.v1)
# ---------------------------------------------------------------------------

def emit_dxf_bytes(ir: dict[str, Any]) -> bytes:
    nmap = _node_map(ir)
    entities: list[dict[str, Any]] = []
    layers = [{"name": "NODES", "color": 5}, {"name": "EDGES", "color": 7}, {"name": "LABELS", "color": 1}]
    for n in ir.get("nodes", []):
        x, y = float(n["x"]), float(n["y"])
        w, h = float(n.get("w", 2.0)), float(n.get("h", 0.9))
        entities.append({"type": "LWPOLYLINE", "layer": "NODES", "closed": True, "points": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]})
        entities.append({"type": "TEXT", "layer": "LABELS", "x": x + 0.1, "y": y + h / 2.0, "height": 0.2, "text": str(n.get("label", n["id"]))})
    for e in ir.get("edges", []):
        src, dst = nmap.get(str(e["from"])), nmap.get(str(e["to"]))
        if not src or not dst:
            continue
        entities.append({
            "type": "LINE", "layer": "EDGES",
            "x1": float(src["x"]) + float(src.get("w", 2.0)), "y1": float(src["y"]) + float(src.get("h", 0.9)) / 2.0, "z1": 0.0,
            "x2": float(dst["x"]), "y2": float(dst["y"]) + float(dst.get("h", 0.9)) / 2.0, "z2": 0.0,
        })
    cad_ir = {"schema": "cedar.cad.v1", "kind": "cad_2d", "metadata": {"acadver": "AC1015", "insunits": 1}, "layers": layers, "entities": entities}
    return emit_dxf(cad_ir).encode("utf-8")


# ---------------------------------------------------------------------------
# Sibling SVG Renderer (direct from IR — never an intermediate)
# ---------------------------------------------------------------------------

def emit_svg_bytes(ir: dict[str, Any]) -> bytes:
    page = ir.get("page", {})
    pw = float(page.get("widthIn", 11.0)) * 96
    ph = float(page.get("heightIn", 8.5)) * 96
    nmap = _node_map(ir)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{pw:.0f}" height="{ph:.0f}" viewBox="0 0 {pw:.0f} {ph:.0f}">']
    for n in ir.get("nodes", []):
        x, y, w, h = float(n["x"]) * 96, float(n["y"]) * 96, float(n.get("w", 2.0)) * 96, float(n.get("h", 0.9)) * 96
        out.append(f'  <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" fill="{_esc(n.get("fill", "#E8F1F5"))}" stroke="{_esc(n.get("stroke", "#156082"))}"/>')
        out.append(f'  <text x="{x + w/2:.1f}" y="{y + h/2 + 4:.1f}" text-anchor="middle" font-family="sans-serif" font-size="14">{_esc(n.get("label", n["id"]))}</text>')
    for e in ir.get("edges", []):
        src, dst = nmap.get(str(e["from"])), nmap.get(str(e["to"]))
        if not src or not dst:
            continue
        x1 = (float(src["x"]) + float(src.get("w", 2.0))) * 96
        y1 = (float(src["y"]) + float(src.get("h", 0.9)) / 2.0) * 96
        x2 = float(dst["x"]) * 96
        y2 = (float(dst["y"]) + float(dst.get("h", 0.9)) / 2.0) * 96
        out.append(f'  <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{_esc(e.get("stroke", "#44546A"))}"/>')
    out.append("</svg>\n")
    return "\n".join(out).encode("utf-8")


SAMPLE_IR: dict[str, Any] = {
    "schema": SCHEMA,
    "title": "Cedar Direct Native Emitter Sample",
    "page": {"widthIn": 11.0, "heightIn": 7.5},
    "theme": {"accent1": "#156082", "major_font": "Aptos Display", "minor_font": "Aptos"},
    "nodes": [
        {"id": "ir", "label": "Typed IR/DSL", "x": 1.0, "y": 2.5, "w": 2.2, "h": 0.9, "fill": "#E8F1F5", "stroke": "#156082", "properties": {"Owner": "Cedar", "Layer": "Core"}},
        {"id": "emit", "label": "Native Emitter", "x": 4.4, "y": 2.5, "w": 2.2, "h": 0.9, "fill": "#FFF3E0", "stroke": "#E97132", "properties": {"SvgBypass": "true"}},
        {"id": "out", "label": "VSDX / PPTX / DXF", "x": 7.8, "y": 2.5, "w": 2.4, "h": 0.9, "fill": "#E8F5E9", "stroke": "#196B24"},
    ],
    "edges": [
        {"id": "e1", "from": "ir", "to": "emit", "label": "direct"},
        {"id": "e2", "from": "emit", "to": "out", "label": "native"},
    ],
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Direct cedar.figure.v1 native object emitter")
    parser.add_argument("input", nargs="?")
    parser.add_argument("output", nargs="?")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--com-check", action="store_true", help="Open emitted .vsdx in headless Visio.InvisibleApp")
    args = parser.parse_args()

    if args.selftest:
        vsdx = emit_vsdx_bytes(SAMPLE_IR)
        pptx = emit_pptx_bytes(SAMPLE_IR)
        dxf = emit_dxf_bytes(SAMPLE_IR)
        svg = emit_svg_bytes(SAMPLE_IR)

        v_rep = validate_vsdx_bytes(vsdx, "figure.vsdx")
        p_rep = validate_ooxml_bytes(pptx, "figure.pptx")
        d_ir = extract_dxf(dxf.decode("utf-8"), "figure.dxf")
        res: dict[str, Any] = {
            "ok": bool(v_rep["ok"] and p_rep["ok"] and len(d_ir["entities"]) == 8 and b"<svg" in svg),
            "schema": SCHEMA,
            "vsdx": {"ok": v_rep["ok"], "errors": v_rep["error_count"], "bytes": len(vsdx)},
            "pptx": {"ok": p_rep["ok"], "errors": p_rep["error_count"], "bytes": len(pptx)},
            "dxf": {"ok": len(d_ir["entities"]) == 8, "entities": len(d_ir["entities"]), "bytes": len(dxf)},
            "svg": {"ok": b"<svg" in svg, "bytes": len(svg)},
        }
        if args.com_check:
            with tempfile.NamedTemporaryFile(suffix=".vsdx", delete=False) as tf:
                tf.write(vsdx)
                tmp = tf.name
            try:
                res["visio_com"] = visio_com_check(tmp)
                if not res["visio_com"].get("ok"):
                    res["ok"] = False
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if not args.input or not args.output:
        parser.error("Provide <input.json> <output.{vsdx|pptx|dxf|svg}> or --selftest")
    with open(args.input, "r", encoding="utf-8") as f:
        ir = json.load(f)
    ext = os.path.splitext(args.output)[1].lower()
    raw = {".vsdx": emit_vsdx_bytes, ".pptx": emit_pptx_bytes, ".dxf": emit_dxf_bytes, ".svg": emit_svg_bytes}[ext](ir)
    with open(args.output, "wb") as f:
        f.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
