"""Offline DOM smoke test for Python 3.12 and PySide6 6.9.3."""
import hashlib
import json
import os
from pathlib import Path
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
os.environ["QT_OPENGL"] = "software"
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --disable-background-networking"
if os.getenv("QTWEBENGINE_DISABLE_SANDBOX"):
    sys.exit("A sandboxed runner is required")

import PySide6
from PySide6.QtCore import QTimer, Qt, qVersion
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineUrlRequestInterceptor,
)


class LocalOnly(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() not in ("data", "about"):
            info.block(True)


def main():
    raw = Path(__file__).with_name("sample.html").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    profile = QWebEngineProfile(app)
    guard = LocalOnly(profile)
    profile.setUrlRequestInterceptor(guard)
    page = QWebEnginePage(profile)
    result = []
    destroyed = []

    def finish(status):
        if not result:
            result.append(status)
            page.deleteLater()

    cases = [
        (["preview", "discard", "preview", "apply", "save"],
         [["preview", "0"], ["discard", "0"], ["preview", "0"], ["apply", "1"], ["save", "1"]]),
        (["reopen", "preview"], [["reopen", "1"], ["replayRejected", "1"]]),
        (["apply"], [["blocked", "0"]]),
        (["reopen"], [["blocked", "0"]]),
    ]
    observed = []
    saved = None

    def checked(value):
        nonlocal saved
        if result:
            return
        try:
            rows, snapshot = json.loads(value)
        except (ValueError, TypeError):
            return finish("invalid-output")
        if rows != [["empty", "0", ""]] + cases[len(observed)][1]:
            return finish(f"unexpected states in case {len(observed)}")
        if not observed:
            if not isinstance(snapshot, str) or not snapshot:
                return finish("missing-snapshot")
            saved = snapshot
        observed.append(rows[1:])
        if len(observed) == len(cases):
            finish("passed")
        else:
            QTimer.singleShot(0, load_fresh)

    def load_fresh():
        if not result:
            page.setHtml(raw.decode("utf-8"))

    def loaded(ok):
        if not ok:
            return finish("load-failed")
        if result:
            return
        index = len(observed)
        field = [None, saved, None, "bad"][index]
        script = """
        ((actions, field) => {
            const get = id => document.getElementById(id);
            const read = () => [get('state').textContent, get('count').textContent];
            const input = get('snapshot');
            const rows = [[...read(), input.value]];
            if (field !== null) input.value = field;
            for (const action of actions) {
                get(action).click();
                rows.push(read());
            }
            return JSON.stringify([rows, input.value]);
        })
        """
        page.runJavaScript(script + f"({json.dumps(cases[index][0])}, {json.dumps(field)})", checked)

    def page_gone():
        destroyed.append("page")
        # Allow the page destructor to return before releasing the profile.
        QTimer.singleShot(0, profile.deleteLater)

    def profile_gone():
        destroyed.append("profile")
        QTimer.singleShot(0, app.quit)

    page.destroyed.connect(page_gone)
    profile.destroyed.connect(profile_gone)
    page.loadFinished.connect(loaded)
    page.renderProcessTerminated.connect(lambda *_: finish("renderer-exited"))
    QTimer.singleShot(20000, lambda: finish("timeout"))
    QTimer.singleShot(25000, lambda: app.exit(2))
    page.setHtml(raw.decode("utf-8"))
    code = app.exec()
    if code or result != ["passed"] or destroyed != ["page", "profile"]:
        sys.exit(f"Qt trial failed: {code}, {result}, {destroyed}")
    print(json.dumps(dict(mode="offline-qt", pyside=PySide6.__version__, qt=qVersion(),
                          states=observed[0] + observed[1], negatives=observed[2:],
                          sha256=digest, destroyed=destroyed, status="passed")))


if __name__ == "__main__":
    main()
