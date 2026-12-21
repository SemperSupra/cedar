"""One disposable browser, one fixed offline counter exercise."""
from pathlib import Path
from hashlib import sha256
import json
from playwright.sync_api import sync_playwright

fixture = Path(__file__).resolve().parents[1] / 'browser-smoke' / 'fixture.html'
digest = sha256(fixture.read_bytes()).hexdigest()
if digest != '29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34':
    raise ValueError('fixture drift')
errors = []
with sync_playwright() as pw:
    browser = pw.chromium.launch(channel='chrome', headless=True)
    try:
        version = browser.version
        page = browser.new_page(offline=True)
        page.on('pageerror', lambda e: errors.append(type(e).__name__))
        page.goto(fixture.as_uri(), timeout=10000)
        if errors or page.locator('#result').text_content() != 'counter-pass':
            raise ValueError('invalid result')
    finally:
        browser.close()
print(json.dumps(dict(engine='playwright-chrome', version=version, fixture=digest,
                      errors=len(errors), result='counter-pass')))
