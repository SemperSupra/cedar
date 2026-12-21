"""Run Cedar's original fixed counter fixture using the bundled browser, sandbox enabled."""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

fixture = Path('/opt/cedar/browser-smoke/fixture.html')
expected = '29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34'
assert sha256(fixture.read_bytes()).hexdigest() == expected
assert version('playwright') == '1.62.0'
errors = []
with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, chromium_sandbox=True)
    try:
        browser_version = browser.version
        page = browser.new_page(offline=True)
        page.on('pageerror', lambda error: errors.append(type(error).__name__))
        page.goto(fixture.as_uri(), timeout=10000)
        assert page.locator('#result').text_content() == 'counter-pass'
        assert not errors, errors
    finally:
        browser.close()
print(json.dumps({'engine':'playwright-chromium','playwright':version('playwright'),
                  'version':browser_version,'fixture':expected,'errors':len(errors),
                  'result':'counter-pass','sandbox_requested':True}))
