# Synthetic startup evidence receipt

The offline evaluator does not create, access or operate a Codespace. It validates explicitly measured, sanitized receipts and does not attest that self-reported timings are authentic. Preserve the underlying provider evidence privately in the owning governance record.

Required JSON top-level: schema (1), provider ("codespaces"), synthetic (true), candidate (exact qualified GHCR image digest), trials (array).

Each trial has exactly these keys: trial_id (unique), variant ("feature-python" or "prebuilt-python"), lifecycle ("cold-create" or "warm-resume"), machine (same across trials), workspace_revision (same 40-character commit), profile ("python-only"), image_digest (candidate for prebuilt, null for feature), status ("pass" or "fail"), readiness_seconds (observed duration for pass, null for fail), phase_seconds (optional measured phase map; keys acquisition, checkout, build, initialization, compute; unmeasured values null or omitted). Do not use prior seven-minute mixed-feature timing as the Python-only baseline. Record the measurement boundary consistently from provider creation/resume request to actual readiness. No secrets or private source in public receipts.

Run `python3 devcontainer-runtime/benchmark_receipt.py sanitized-receipt.json`. Exit 0 means enough matched observations for medians (at least three successful observations per cell, no failed trials), not independent proof of authenticity or production acceptance. Exit 1 means incomplete or failed evidence, with counts retained and comparisons suppressed. Exit 2 means invalid schema/context. Unit tests use invented fixture numbers, never actual performance data. Do not incur extra quota solely to fill a cell if the authorized budget is exhausted.
