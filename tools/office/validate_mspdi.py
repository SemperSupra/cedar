#!/usr/bin/env python3
"""Deep MSPDI XML + real Microsoft Project (`WINPROJ.EXE`) COM validator.

Complements `validate_vsdx_opc.py` by catching silent MS Project import bugs:
  - Missing `<LagFormat>` (defaults to mismatched units without `<LagFormat>7</LagFormat>`)
  - Invalid ISO-8601 durations (`PT8H0M0S`)
  - Duplicate Task/Resource/Calendar `UID`s & dangling `PredecessorUID`/`ResourceUID`/`TaskUID`
  - Invalid `<PredecessorLink><Type>` (must be 0=FF, 1=FS, 2=SF, 3=SS)
  - Out-of-range or duplicate `<Baseline><Number>` (valid slots: 0..10)
  - Optional `--com-check` opening read-only in real `WINPROJ.EXE` via COM
    and capturing exact task/link/resource/baseline counts + hex `HRESULT`.

Usage:
  python validate_mspdi.py <file.xml> [--com-check]
  python validate_mspdi.py --selftest [--com-check]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

DUR_RE = re.compile(r"^-?PT\d+H\d+M\d+S$")


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _child_text(el: ET.Element, name: str) -> str | None:
    for c in el:
        if _local(c.tag) == name:
            return c.text or ""
    return None


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def validate_mspdi_text(xml_text: str, filename: str) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def err(code: str, msg: str) -> None:
        errors.append({"code": code, "message": msg})

    def warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": msg})

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        err("XML_PARSE_ERROR", str(exc))
        return {"ok": False, "file": filename, "errors": errors, "warnings": warnings}

    if _local(root.tag) != "Project":
        err("BAD_ROOT", f"Expected <Project> root element, got <{_local(root.tag)}>")
        return {"ok": False, "file": filename, "errors": errors, "warnings": warnings}

    # Calendars
    cal_uids: set[str] = set()
    cal_exceptions = 0
    for cals in _children(root, "Calendars"):
        for cal in _children(cals, "Calendar"):
            uid = _child_text(cal, "UID") or ""
            if not uid:
                err("CAL_NO_UID", "Calendar missing <UID>")
            elif uid in cal_uids:
                err("CAL_DUP_UID", f"Duplicate Calendar UID={uid}")
            cal_uids.add(uid)
            for excs in _children(cal, "Exceptions"):
                cal_exceptions += len(_children(excs, "Exception"))

    # Tasks
    task_uids: set[str] = set()
    task_els: list[ET.Element] = []
    for tasks in _children(root, "Tasks"):
        task_els.extend(_children(tasks, "Task"))
    for t in task_els:
        uid = _child_text(t, "UID") or ""
        name = _child_text(t, "Name") or ""
        if not uid:
            err("TASK_NO_UID", f"Task '{name}' missing <UID>")
        elif uid in task_uids:
            err("TASK_DUP_UID", f"Duplicate Task UID={uid}")
        task_uids.add(uid)

    link_count = 0
    baseline_slots: set[int] = set()
    for t in task_els:
        uid = _child_text(t, "UID") or "?"
        name = _child_text(t, "Name") or ""
        for dtag in ("Duration", "Work", "ActualDuration"):
            dv = _child_text(t, dtag)
            if dv and not DUR_RE.match(dv.strip()):
                err("BAD_DURATION", f"Task UID={uid} ({name}) <{dtag}>='{dv}' is not PTnHnMnS")

        for pl in _children(t, "PredecessorLink"):
            link_count += 1
            pred = _child_text(pl, "PredecessorUID") or ""
            if pred not in task_uids:
                err("DANGLING_PRED", f"Task UID={uid} PredecessorLink UID={pred} does not exist")
            lt = _child_text(pl, "Type")
            if lt is not None and lt.strip() not in ("0", "1", "2", "3"):
                err("BAD_LINK_TYPE", f"Task UID={uid} PredecessorLink Type='{lt}' (must be 0..3)")
            ll = _child_text(pl, "LinkLag")
            lf = _child_text(pl, "LagFormat")
            if ll is not None and ll.strip() not in ("", "0") and (lf is None or lf.strip() == ""):
                warn("MISSING_LAG_FORMAT", f"Task UID={uid} has LinkLag={ll} without <LagFormat> (expected 7 for days)")

        seen_bl: set[str] = set()
        for bl in _children(t, "Baseline"):
            num = (_child_text(bl, "Number") or "").strip()
            if not num.isdigit() or not (0 <= int(num) <= 10):
                err("BAD_BASELINE_SLOT", f"Task UID={uid} Baseline Number='{num}' (must be 0..10)")
            elif num in seen_bl:
                err("DUP_BASELINE_SLOT", f"Task UID={uid} duplicate Baseline Number={num}")
            else:
                seen_bl.add(num)
                baseline_slots.add(int(num))

    # Resources
    res_uids: set[str] = set()
    for res_sec in _children(root, "Resources"):
        for r in _children(res_sec, "Resource"):
            uid = _child_text(r, "UID") or ""
            if not uid:
                err("RES_NO_UID", "Resource missing <UID>")
            elif uid in res_uids:
                err("RES_DUP_UID", f"Duplicate Resource UID={uid}")
            res_uids.add(uid)

    # Assignments
    assign_count = 0
    for asgn_sec in _children(root, "Assignments"):
        for a in _children(asgn_sec, "Assignment"):
            assign_count += 1
            tuid = _child_text(a, "TaskUID") or ""
            ruid = _child_text(a, "ResourceUID") or ""
            if tuid not in task_uids:
                err("DANGLING_ASSIGN_TASK", f"Assignment TaskUID={tuid} does not exist")
            # -65535 is Microsoft Project's canonical MSPDI sentinel for an unassigned resource.
            if ruid and ruid != "-65535" and ruid not in res_uids:
                err("DANGLING_ASSIGN_RES", f"Assignment ResourceUID={ruid} does not exist")

    return {
        "ok": len(errors) == 0,
        "file": filename,
        "counts": {
            "calendars": len(cal_uids),
            "calendar_exceptions": cal_exceptions,
            "tasks": len(task_els),
            "links": link_count,
            "baseline_slots": sorted(baseline_slots),
            "resources": len(res_uids),
            "assignments": assign_count,
        },
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def run_com_check(path: str) -> dict[str, Any]:
    """Open an MSPDI XML file read-only in real WINPROJ.EXE 16.0 via win32com.

    NOTE: Microsoft Project has no `InvisibleApp` ProgID; `WINPROJ.EXE` may
    briefly create a window and take focus before `app.Visible = False` takes
    effect. Prefer static validation for routine runs, or run `--com-check`
    in a separate Win32 desktop / VM / unattended window.
    """
    abs_path = os.path.abspath(path)
    try:
        import pythoncom
        import win32com.client as wc
    except ImportError as exc:
        return {"ok": False, "error": f"pywin32 unavailable: {exc}"}

    pythoncom.CoInitialize()
    app = None
    try:
        app = wc.Dispatch("MSProject.Application")
        app.Visible = False
        app.DisplayAlerts = False
        version = str(app.Version)
        app.FileOpenEx(abs_path, True)
        proj = app.ActiveProject
        if proj is None:
            return {"ok": False, "version": version, "error": "ActiveProject is None after FileOpenEx"}
        tasks = []
        for t in proj.Tasks:
            if t is None:
                continue
            tasks.append({
                "uid": int(t.UniqueID),
                "name": str(t.Name),
                "preds": str(t.Predecessors),
                "ms": bool(t.Milestone),
                "hasBl": str(t.BaselineStart) != "NA",
            })
        return {
            "ok": bool(version),
            "version": version,
            "name": str(proj.Name),
            "taskCount": int(proj.Tasks.Count),
            "resourceCount": int(proj.Resources.Count),
            "tasks": tasks,
        }
    except Exception as exc:
        hr = "unknown"
        if hasattr(exc, "hresult") and exc.hresult is not None:
            hr = f"0x{exc.hresult & 0xFFFFFFFF:08X}"
        return {"ok": False, "hresult": hr, "message": str(exc).strip()}
    finally:
        try:
            if app is not None:
                app.FileCloseEx(0)
        except Exception:
            pass
        try:
            if app is not None:
                app.Quit(0)
        except Exception:
            pass
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


GOOD_SAMPLE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Project xmlns="http://schemas.microsoft.com/project">
  <Name>CedarProbe</Name>
  <StartDate>2026-01-05T08:00:00</StartDate>
  <Calendars>
    <Calendar>
      <UID>1</UID>
      <Name>Standard</Name>
      <IsBaseCalendar>1</IsBaseCalendar>
    </Calendar>
  </Calendars>
  <Tasks>
    <Task>
      <UID>1</UID><ID>1</ID><Name>Design</Name><Active>1</Active><Manual>0</Manual>
      <Start>2026-01-05T08:00:00</Start><Finish>2026-01-07T17:00:00</Finish>
      <Duration>PT24H0M0S</Duration><DurationFormat>7</DurationFormat><Milestone>0</Milestone>
      <Baseline><Number>0</Number><Start>2026-01-05T08:00:00</Start><Finish>2026-01-07T17:00:00</Finish><Duration>PT24H0M0S</Duration></Baseline>
    </Task>
    <Task>
      <UID>2</UID><ID>2</ID><Name>Build</Name><Active>1</Active><Manual>0</Manual>
      <Start>2026-01-09T08:00:00</Start><Finish>2026-01-13T17:00:00</Finish>
      <Duration>PT24H0M0S</Duration><DurationFormat>7</DurationFormat><Milestone>0</Milestone>
      <PredecessorLink><PredecessorUID>1</PredecessorUID><Type>1</Type><CrossProject>0</CrossProject><LinkLag>4800</LinkLag><LagFormat>7</LagFormat></PredecessorLink>
    </Task>
    <Task>
      <UID>3</UID><ID>3</ID><Name>Release Gate</Name><Active>1</Active><Manual>0</Manual>
      <Start>2026-01-13T17:00:00</Start><Finish>2026-01-13T17:00:00</Finish>
      <Duration>PT0H0M0S</Duration><DurationFormat>7</DurationFormat><Milestone>1</Milestone>
      <PredecessorLink><PredecessorUID>2</PredecessorUID><Type>1</Type><CrossProject>0</CrossProject><LinkLag>0</LinkLag><LagFormat>7</LagFormat></PredecessorLink>
    </Task>
  </Tasks>
  <Resources>
    <Resource><UID>1</UID><ID>1</ID><Name>Engineer</Name><Type>1</Type></Resource>
  </Resources>
  <Assignments>
    <Assignment><UID>1</UID><TaskUID>1</TaskUID><ResourceUID>1</ResourceUID><Units>1</Units></Assignment>
  </Assignments>
</Project>"""

BAD_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<Project xmlns="http://schemas.microsoft.com/project">
  <Tasks>
    <Task>
      <UID>1</UID><Name>Bad</Name><Duration>3d</Duration>
      <PredecessorLink><PredecessorUID>99</PredecessorUID><Type>9</Type><LinkLag>4800</LinkLag></PredecessorLink>
      <Baseline><Number>15</Number></Baseline>
    </Task>
  </Tasks>
  <Assignments><Assignment><TaskUID>42</TaskUID><ResourceUID>7</ResourceUID></Assignment></Assignments>
</Project>"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate MSPDI XML + optional WINPROJ.EXE COM check")
    parser.add_argument("file", nargs="?", help="Path to MSPDI XML file")
    parser.add_argument("--com-check", action="store_true", help="Open read-only in real WINPROJ.EXE via COM")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        bad = validate_mspdi_text(BAD_SAMPLE, "bad.xml")
        codes = {e["code"] for e in bad["errors"]}
        wcodes = {w["code"] for w in bad["warnings"]}
        assert not bad["ok"]
        for expected in ("BAD_DURATION", "DANGLING_PRED", "BAD_LINK_TYPE", "BAD_BASELINE_SLOT", "DANGLING_ASSIGN_TASK", "DANGLING_ASSIGN_RES"):
            assert expected in codes, f"Missing error {expected}"
        assert "MISSING_LAG_FORMAT" in wcodes

        good = validate_mspdi_text(GOOD_SAMPLE, "good.xml")
        assert good["ok"], f"Good sample failed: {good}"
        out: dict[str, Any] = {
            "ok": True,
            "selftest_caught_errors": sorted(codes),
            "selftest_caught_warnings": sorted(wcodes),
            "good_counts": good["counts"],
        }
        if args.com_check:
            fd, tmp = tempfile.mkstemp(suffix=".xml")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(GOOD_SAMPLE)
                out["com_check"] = run_com_check(tmp)
                if not out["com_check"].get("ok"):
                    out["ok"] = False
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        print(json.dumps(out, indent=2))
        return 0 if out["ok"] else 1

    if not args.file:
        parser.error("Provide an MSPDI XML path or --selftest")

    with open(args.file, "r", encoding="utf-8") as f:
        report = validate_mspdi_text(f.read(), os.path.basename(args.file))
    if args.com_check:
        report["com_check"] = run_com_check(args.file)
        if not report["com_check"].get("ok"):
            report["ok"] = False
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
