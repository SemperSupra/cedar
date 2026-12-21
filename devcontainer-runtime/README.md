# Generic Python devcontainer

A sanitized development image derived from Microsoft's official Python 3.12 Debian Bookworm devcontainer. No custom remote-access configuration, application secrets, private source, or startup hooks. The workflow resolves the upstream tag to a digest and records the exact source revision and base. Rebuilds can select a newer upstream digest; a qualified consumer must use the exact resulting image digest, not a mutable tag.

The workflow verifies Python/venv, pip, git, C compiler and make as a nonroot user with no network. It publishes only after this smoke passes, then logs out and independently performs an anonymous digest pull and repeats the test. A failed gate does not qualify the candidate.

Use the generated devcontainer.json evidence in a synthetic repository's .devcontainer directory. The standard Codespaces lifecycle is a distinct qualification gate. Measure creation request to workspace ready, checkout, acquisition/build and readiness phases when visible, and cleanup. Capture cold new workspace and warm resume separately, use the same synthetic workspace and machine size, and record quota use. Compare against a matched feature-based Python devcontainer; prior seven-minute Python-plus-other-features observation is context only, not a matched baseline. No credentials in image or logs.
