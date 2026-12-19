"""Offline browser regression with the real schema-8 and legacy AIFS fixtures.

Install playwright, then `playwright install chromium`. To use a local Chromium binary set
AIFS_CHROMIUM_EXECUTABLE. Serves docs/ with docs/data mapped to a fixture; never touches live data.
"""
import functools
import http.server
import os
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
READY = "!document.querySelector('#btnPng').disabled"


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


def pick(page, sel, value):
    page.evaluate("([s,v])=>{const e=document.querySelector(s);e.value=v;e.dispatchEvent(new Event('change'))}", [sel, value])


def run_fixture(browser, fixture, modern):
    handler = functools.partial(Handler, directory=str(ROOT / 'docs'), fixture=fixture)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={'width': 1332, 'height': 790}, accept_downloads=True)
    errors, failed = [], []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.on('requestfailed', lambda req: failed.append(f'{req.url}: {req.failure}'))
    page.on('response', lambda res: failed.append(f'HTTP {res.status}: {res.url}') if res.status >= 400 else None)
    try:
        page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='domcontentloaded')
        page.wait_for_function(READY)
        page.wait_for_function("window.BM && BM.ready()")          # the shared vector basemap loaded
        assert page.locator('#legend').inner_text().startswith('6-Hour Precip Rate')
        if modern:
            # wet-bulb lines are off by default; pressure (mb) and thickness (dam) lines are on and labeled
            page.wait_for_function("""()=>{const i=document.querySelector('.aifs-iso-canvas'),t=document.querySelector('.aifs-annotation-canvas');
              return +i.dataset.twSurfacePaths===0&&/\\b(9[6-9]\\d|10[0-4]\\d) mb\\b/.test(t.dataset.labelText)
                &&t.dataset.labelText.includes(' dam')&&!/inHg| ft/.test(t.dataset.labelText)}""")
            page.locator('#layers summary').click()
            assert not page.locator('[data-ov="tw"]').is_checked() and not page.locator('[data-ov="warm"]').is_checked()
            page.locator('[data-ov="tw"]').check()
            page.locator('[data-ov="warm"]').check()
            page.wait_for_function("+document.querySelector('.aifs-iso-canvas').dataset.twSurfacePaths>0 && +document.querySelector('.aifs-iso-canvas').dataset.twAloftPaths>0")
            page.locator('[data-ov="tw"]').uncheck()
            page.wait_for_function("+document.querySelector('.aifs-iso-canvas').dataset.twSurfacePaths===0")
            page.keyboard.press('Escape')
            pick(page, '#selRegion', 'northeast')
            page.wait_for_timeout(500)
            box = page.locator('#map').bounding_box()
            page.mouse.move(box['x'] + box['width'] * .5, box['y'] + box['height'] * .45)
            page.mouse.move(box['x'] + box['width'] * .52, box['y'] + box['height'] * .45, steps=4)
            page.mouse.click(box['x'] + box['width'] * .52, box['y'] + box['height'] * .45)
            page.wait_for_function("!document.querySelector('#point').hidden")
            detail = page.locator('#point').inner_text()
            assert '°F' in detail and ' mb' in detail and ' dam' in detail and 'Wet-bulb zero' in detail and '°C' not in detail and 'inHg' not in detail, detail
            pick(page, '#selProduct', 'snow')
            page.wait_for_function("document.querySelector('#legend .t').innerText.includes('Snowfall') && " + READY)
            assert not page.locator('[data-ov="mslp"]').is_checked(), 'totals start without synoptic lines'
            page.mouse.click(box['x'] + box['width'] * .52, box['y'] + box['height'] * .45)
            page.wait_for_function("document.querySelector('#point').innerText.includes('Snow water equivalent')")
            pick(page, '#selProduct', 'ptype')
            page.wait_for_function("document.querySelector('#legend .t').innerText.includes('Ending Type') && " + READY)
            assert page.locator('[data-ov="mslp"]').is_checked()
            page.locator('#btnTheme').click()
            page.wait_for_function("document.body.classList.contains('dark') && BM.opt.theme==='dark'")
            with page.expect_download() as download:
                page.locator('#btnPng').click()
            assert download.value.path().read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.wait_for_timeout(300)
            assert page.evaluate("document.querySelector('#map').clientHeight > 380"), 'map stays usable on a phone'
        else:
            assert 'Older algorithm' in page.locator('#status').inner_text()
            page.locator('#layers summary').click()
            page.locator('[data-ov="tw"]').check()
            page.wait_for_function("document.querySelector('#legend').innerText.includes('no wet-bulb fields')")
            page.keyboard.press('Escape')
            pick(page, '#selProduct', 'snow')
            pick(page, '#selWindow', 'total')
            page.wait_for_function("document.querySelector('#legend .t').innerText.includes('Run Total') && " + READY)
            page.locator('#btnPrev').click()
            page.wait_for_function("document.querySelector('#timeLabel').innerText.startsWith('F006') && " + READY)
            page.locator('#btnNext').click()
            page.wait_for_function("document.querySelector('#timeLabel').innerText.startsWith('F012') && " + READY)
            pick(page, '#selProduct', 'precip')
            pick(page, '#selWindow', '6')
            page.wait_for_function("document.querySelector('#legend .t').innerText.includes('6-Hour Total Precipitation') && " + READY)
            with page.expect_download() as download:
                page.locator('#btnPng').click()
            assert download.value.suggested_filename.endswith('.png')
        relevant = [msg for msg in failed if '/favicon.ico' not in msg]
        assert not errors, errors
        assert not relevant, relevant
    except Exception:
        for sel in ('#legend', '#status', '#banner', '#timeLabel'):
            print(f'{sel}: {page.locator(sel).inner_text()[:200]}')
        print('Page errors:', errors)
        print('Failed HTTP requests:', failed)
        raise
    finally:
        page.close()
        server.shutdown()


def main():
    with sync_playwright() as p:
        exe = os.environ.get('AIFS_CHROMIUM_EXECUTABLE')
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        try:
            run_fixture(browser, ROOT / 'tests/fixtures', modern=True)
            run_fixture(browser, ROOT / 'tests/fixtures/legacy', modern=False)
        finally:
            browser.close()
    print('Browser tests: house basemap, wet-bulb/pressure(mb)/thickness(dam) lines, point details, per-product layers, dark theme, phone layout, legacy cycles, navigation and PNG passed')


if __name__ == '__main__':
    main()
