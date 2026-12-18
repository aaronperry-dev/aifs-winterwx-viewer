"""Offline browser regression using fixed real legacy and v7 AIFS fixtures.

Install playwright, then playwright install chromium. To use a local Chromium
binary set AIFS_CHROMIUM_EXECUTABLE. Never reads or writes live docs/data.
"""
import functools
import http.server
import os
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, fixture, **kwargs):
        self.fixture = fixture
        super().__init__(*args, **kwargs)

    def translate_path(self, path):
        translated = Path(super().translate_path(path))
        rel = translated.relative_to(ROOT / 'docs')
        if rel.parts and rel.parts[0] == 'data':
            return str(self.fixture / rel)
        return str(translated)

    def log_message(self, *args):
        pass


def run_fixture(browser, fixture, modern):
    # Serve fixtures via real HTTP (also works when browser worker fetches data).
    handler = functools.partial(Handler, directory=str(ROOT / 'docs'), fixture=fixture)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={'width': 1332, 'height': 790}, accept_downloads=True)
    errors, failed = [], []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.on('requestfailed', lambda req: failed.append(f'{req.url}: {req.failure}'))
    page.on('response', lambda res: failed.append(f'HTTP {res.status}: {res.url}') if res.status >= 400 else None)
    ready = "!document.querySelector('#btn-png').disabled"
    try:
        page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='domcontentloaded')
        count = 1 if modern else 2
        page.wait_for_function(f"document.querySelector('#cycle-select').options.length === {count} && {ready}")
        page.locator('#btn-view-ne').click()
        if modern:
            page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Modified Bourgouin') && " + ready)
            assert page.locator('#pill-tw2m').is_enabled()
            assert page.locator('#pill-twaloft').is_enabled()
        else:
            page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Ending Type') && " + ready)
            page.locator('#product-select').select_option('snow')
            page.locator('#window-select').select_option('total')
            page.wait_for_function("document.querySelector('#legend-title').innerText.includes('Cumulative') && " + ready)
            page.locator('#btn-prev').click()
            page.wait_for_function("document.querySelector('#time-readout').innerText.includes('Hour 6') && " + ready)
            page.locator('#btn-next').click()
            page.wait_for_function("document.querySelector('#time-readout').innerText.includes('Hour 12') && " + ready)
            page.locator('#product-select').select_option('precip')
            page.locator('#window-select').select_option('6')
            page.locator('#product-select').select_option('snow')
            page.locator('#window-select').select_option('total')
            page.wait_for_function("document.querySelector('#legend-title').innerText.includes('Cumulative') && " + ready)
            page.locator('#product-select').select_option('ptype')
            page.wait_for_function("document.querySelector('#legend-title').innerText.includes('Ending Type') && " + ready)
            page.locator('#cycle-select').select_option(index=1)
            page.wait_for_function("document.querySelector('#legend-title').innerText.includes('Ending Type') && " + ready)
            with page.expect_download() as download:
                page.locator('#btn-png').click()
            assert download.value.suggested_filename.endswith('.png')
        # Failed optional browser-generated favicon requests are harmless, but
        # no frame, worker or boundary asset may fail.
        relevant = [msg for msg in failed if '/favicon.ico' not in msg]
        assert not errors, errors
        assert not relevant, relevant
    except Exception:
        for id_ in ('legend-title', 'legend-subtitle', 'status-banner', 'time-readout'):
            element = page.locator('#' + id_)
            if element.count():
                print(f'{id_}: {element.inner_text()}')
        print(f'Page errors: {errors}\nFailed HTTP requests: {failed}')
        raise
    finally:
        page.close()
        server.shutdown()
        server.server_close()


def main():
    with sync_playwright() as p:
        opts = {'headless': True, 'args': ['--no-sandbox', '--disable-dev-shm-usage']}
        if os.environ.get('AIFS_CHROMIUM_EXECUTABLE'):
            opts['executable_path'] = os.environ['AIFS_CHROMIUM_EXECUTABLE']
            opts['args'] += ['--disable-gpu', '--use-gl=angle', '--use-angle=swiftshader', '--disable-software-rasterizer', '--no-zygote']
        browser = p.chromium.launch(**opts)
        try:
            run_fixture(browser, ROOT / 'tests/fixtures/legacy', modern=False)
            run_fixture(browser, ROOT / 'tests/fixtures', modern=True)
        finally:
            browser.close()
    print('Browser tests: fixed legacy and schema-7 fixtures, forecast navigation, product/window race, PNG and wet-bulb overlays passed')


if __name__ == '__main__':
    main()
