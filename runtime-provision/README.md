# Standalone and hydration runtime provisioning

This is a generic, application-owned offline counter fixture on Linux x86-64, CPython 3.12. It uses the existing Cedar `engine-trials/qt.py` and `browser-smoke/fixture.html`. Keep private repositories, user profiles and test evidence outside the package. The Qt wheel dependencies are pinned by SHA-256; host EGL, GL, XCB, audio and NSS libraries and functioning Chromium sandbox remain external prerequisites. No browser security settings need changing. Qt payloads are import-only; generated console entry points are omitted, and the same CPU architecture, Python implementation/major-minor and matching libc family (glibc target version at least the builder version) are required. No claim of a fully relocatable OS or arbitrary pip package hydration.

## Standalone from pinned wheel closure

From repository root, with an authorized source for packages and an isolated scratch directory:

```sh
python3.12 -m pip download --only-binary=:all: --require-hashes -r runtime-provision/qt-linux-x64.lock -d "$WORK/wheels"
python3.12 -m venv "$WORK/standalone"
PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 "$WORK/standalone/bin/python" -m pip install --no-index --find-links "$WORK/wheels" --require-hashes --only-binary=:all: --no-compile -r runtime-provision/qt-linux-x64.lock
"$WORK/standalone/bin/python" -m pip check
PYTHONDONTWRITEBYTECODE=1 timeout -k 5s 35s "$WORK/standalone/bin/python" engine-trials/qt.py
```

## Build and retain a hydration archive

On a compatible authorized build host, install the exact wheel closure to a fresh target via `pip install --target "$WORK/payload" --no-index --find-links "$WORK/wheels" --require-hashes --only-binary=:all: --no-compile -r runtime-provision/qt-linux-x64.lock`. Move the generated `$WORK/payload/bin` directory out of the import-only payload. Create `$WORK/payload/PySide6/Qt/resources/locales`, which Qt creates on first run if absent. Retain all vendor dist-info and third-party notices. Run `python runtime-provision/runtime.py pack "$WORK/payload" "$WORK/qt-runtime.tar.gz"`; publish the receipt digest alongside the archive. The archive is not a trusted signature. Use an independently verified digest from the owning build/release record. Supply compatible system libraries separately. A payload built with newer glibc than the target or on a different libc requires a separate compatible artifact and qualification. Passing the preflight is not proof of OS-library compatibility; run the fixture on the target.

## Hydration without package installation

```sh
python3.12 runtime-provision/runtime.py hydrate "$ARCHIVE" "$SHA256" "$WORK/hydrated"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$WORK/hydrated" timeout -k 5s 35s python3.12 -S engine-trials/qt.py
python3.12 runtime-provision/runtime.py dehydrate "$ARCHIVE" "$SHA256" "$WORK/hydrated"
```

Repeat at a second fresh path. Hydration uses only Python stdlib file extraction, requires no pip, and refuses incompatible or altered archives. Dehydration revalidates the original archive and ownership manifest and removes only a matching payload tree, refusing unexpected modifications. Keep the immutable archive and evidence outside the extracted tree. `-S` prevents ambient site imports; controlled PYTHONPATH points directly at the hydrated package tree. Clear any inherited Qt plugin overrides when required for a clean host and keep sandbox settings intact.

The runtime and archive contain only public redistributable packages and the public test fixture is separate. Retain upstream package metadata, Qt and Chromium notices, license terms and corresponding-source access as required for redistribution. [Qt licensing overview](https://www.qt.io/licensing/), [PySide6 project](https://pypi.org/project/PySide6/6.9.3/), [Qt source](https://code.qt.io/cgit/qt/), [Qt for Python source](https://code.qt.io/cgit/pyside/pyside-setup.git/). These links do not establish complete redistribution compliance; review the actual licenses and source obligations before production distribution.

## Verification

`python3.12 -m unittest discover -s runtime-provision -q` exercises normal lifecycle and refusal for wrong digest, missing/corrupt file, unsafe member, incompatible host, mode drift, unknown directory and existing destination. No device input, operating-system container isolation, or product acceptance follows from this fixture.
