"""Offline validation of measured, synthetic devcontainer startup receipts."""
import argparse
import json
import math
import re
import statistics
from pathlib import Path

VARIANTS = ("feature-python", "prebuilt-python")
LIFECYCLES = ("cold-create", "warm-resume")
FIELDS = ("trial_id", "variant", "lifecycle", "machine", "workspace_revision",
          "profile", "image_digest", "status", "readiness_seconds", "phase_seconds")
PHASES = {"acquisition", "checkout", "build", "initialization", "compute"}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def string(value):
    return isinstance(value, str) and bool(value.strip())

def seconds(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0

def digest(value):
    return isinstance(value, str) and re.fullmatch(r"ghcr\.io/sempersupra/cedar-devcontainer-python@sha256:[0-9a-f]{64}", value)

def evaluate(doc):
    require(isinstance(doc, dict) and doc.get("schema") == 1, "schema 1 required")
    require(doc.get("provider") == "codespaces" and doc.get("synthetic") is True,
            "only synthetic Codespaces evidence is admitted")
    require(digest(doc.get("candidate")), "exact candidate digest required")
    trials = doc.get("trials")
    require(isinstance(trials, list) and trials, "nonempty trials required")
    require(all(isinstance(t, dict) and set(t) == set(FIELDS) for t in trials), "trial fields")
    ids = set()
    groups = {(v, l): [] for v in VARIANTS for l in LIFECYCLES}
    failed = {(v, l): 0 for v in VARIANTS for l in LIFECYCLES}
    contexts = set()
    for trial in trials:
        t = trial
        require(string(t["trial_id"]) and t["trial_id"] not in ids, "unique trial ids")
        ids.add(t["trial_id"])
        require(t["variant"] in VARIANTS and t["lifecycle"] in LIFECYCLES, "invalid trial cell")
        require(string(t["machine"]) and isinstance(t["workspace_revision"], str)
                and re.fullmatch(r"[a-f0-9]{40}", t["workspace_revision"])
                and t["profile"] == "python-only", "unmatched test context")
        contexts.add((t["machine"], t["workspace_revision"], t["profile"]))
        require(t["image_digest"] == (doc["candidate"] if t["variant"] == "prebuilt-python" else None),
                "candidate digest mismatch")
        require(t["status"] in ("pass", "fail"), "invalid observed outcome")
        phase = t["phase_seconds"]
        require(isinstance(phase, dict) and set(phase) <= PHASES and
                all(x is None or seconds(x) for x in phase.values()), "invalid phase duration")
        key = (t["variant"], t["lifecycle"])
        if t["status"] == "pass":
            require(seconds(t["readiness_seconds"]), "successful trial requires measured readiness")
            groups[key].append(t["readiness_seconds"])
        else:
            require(t["readiness_seconds"] is None, "failed trial must not report readiness")
            failed[key] += 1
    require(len(contexts) == 1, "mixed machine, workspace or profile")
    cells = {}
    ready = True
    for v,l in groups:
        a = groups[v,l]
        ready = ready and len(a) >= 3 and not failed[v,l]
        cells[f"{v}/{l}"] = {"passes":len(a), "fails":failed[v,l],
                             "median_seconds":statistics.median(a) if a else None}
    comparisons = {}
    if ready:
        for l in LIFECYCLES:
            a = cells[f"feature-python/{l}"]["median_seconds"]
            b = cells[f"prebuilt-python/{l}"]["median_seconds"]
            comparisons[l] = {"median_seconds_saved":a-b,
                              "speedup":a/b if b > 0 else None}
    return {"status":"matched-evidence" if ready else "insufficient-or-failed",
            "candidate":doc["candidate"], "cells":cells, "comparisons":comparisons}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    try:
        report = evaluate(json.loads(args.receipt.read_text(encoding="utf-8")))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"invalid receipt: {exc}\n")
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["status"] == "matched-evidence" else 1

if __name__ == "__main__":
    raise SystemExit(main())
