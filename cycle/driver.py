"""Offline basket review with native browser input."""
from hashlib import sha256
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

source = Path(__file__).with_name("sample.html").resolve()
errors, rows = [], []
with sync_playwright() as runtime:
    browser = runtime.chromium.launch(channel="chrome", headless=True)
    version = browser.version
    saved = None
    for actions, field in [
        ("preview discard preview apply save", None),
        ("reopen preview", "restore"), ("apply", None), ("reopen", "bad")
    ]:
        page = browser.new_page(offline=True)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(source.as_uri())
        def read():
            return [page.locator("#" + key).text_content() for key in ("state", "count")]
        box = page.locator("#snapshot")
        if read() != ["empty", "0"] or box.input_value():
            raise ValueError("dirty start")
        if field:
            box.fill(saved if field == "restore" else field)
        for action in actions.split():
            page.locator("#" + action).click()
            rows.append(read())
        if not saved:
            saved = box.input_value()
            if not saved:
                raise ValueError("missing snapshot")
        page.close()
    browser.close()
expected = [["preview","0"], ["discard","0"], ["preview","0"], ["apply","1"],
            ["save","1"], ["reopen","1"], ["replayRejected","1"], ["blocked","0"], ["blocked","0"]]
if rows != expected or errors:
    raise ValueError((rows, errors))
print(json.dumps(dict(mode="offline-chrome", chrome=version, states=rows[:7],
                      negatives=rows[7:], sha256=sha256(source.read_bytes()).hexdigest(), status="passed")))
