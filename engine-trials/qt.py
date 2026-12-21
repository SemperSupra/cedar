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
    source = Path(__file__).resolve().parents[1] / "browser-smoke" / "fixture.html"
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != "29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34":
        sys.exit("Fixture bytes changed")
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

    def loaded(ok):
        if not ok:
            finish("load-failed")
        elif not result:
            page.runJavaScript(
                "document.getElementById('result').textContent",
                lambda value: finish("passed" if value == "counter-pass" else "wrong-result"),
            )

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
                          sha256=digest, destroyed=destroyed, status="passed")))


if __name__ == "__main__":
    main()
