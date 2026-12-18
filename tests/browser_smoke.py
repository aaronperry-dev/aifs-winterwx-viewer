"""Optional integration test. Install playwright, then playwright install chromium.
Use AIFS_CHROMIUM_EXECUTABLE for a custom Chromium binary.
"""
import functools,http.server,os,threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args):pass
server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(Handler,directory=str(ROOT/"docs")))
threading.Thread(target=server.serve_forever,daemon=True).start()
url=f"http://127.0.0.1:{server.server_port}/"
try:
    with sync_playwright() as p:
        opts={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
        if os.environ.get("AIFS_CHROMIUM_EXECUTABLE"):
            opts["executable_path"]=os.environ["AIFS_CHROMIUM_EXECUTABLE"]
            opts["args"]+=["--disable-gpu","--use-gl=angle","--use-angle=swiftshader","--disable-software-rasterizer","--no-zygote"]
        browser=p.chromium.launch(**opts)
        page=browser.new_page(viewport={"width":1332,"height":790})
        errors=[]
        page.on("pageerror",lambda err:errors.append(str(err)))
        page.goto(url,wait_until="networkidle")
        page.wait_for_function("document.querySelector('#cycle-select').options.length >= 2")
        page.locator("#btn-view-ne").click()
        page.wait_for_timeout(500)
        assert page.locator("#btn-png").is_enabled()
        page.locator("#product-select").select_option("snow")
        page.locator("#window-select").select_option("total")
        page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Cumulative')")
        page.locator("#product-select").select_option("precip")
        page.locator("#window-select").select_option("6")
        page.locator("#product-select").select_option("snow")
        page.locator("#window-select").select_option("total")
        page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Cumulative') && !document.querySelector('#btn-png').disabled")
        page.locator("#product-select").select_option("ptype")
        page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Ending Type') && !document.querySelector('#btn-png').disabled")
        with page.expect_download() as download:page.locator("#btn-png").click()
        assert download.value.suggested_filename.endswith(".png")
        page.close()
        # Route only the test manifest and frame, never mutate operational docs.
        page=browser.new_page(viewport={"width":1332,"height":790})
        page.on("pageerror",lambda err:errors.append(str(err)))
        fixture=ROOT/"tests/fixtures"
        def route_fixture(route):
            path=route.request.url.split("/data/",1)[1]
            file=fixture/"data"/path
            if file.is_file():route.fulfill(path=str(file))
            else:route.abort()
        page.route("**/data/**",route_fixture)
        page.goto(url,wait_until="networkidle")
        page.wait_for_function("document.querySelector('#legend-card').innerText.includes('Modified Bourgouin') && !document.querySelector('#btn-png').disabled")
        assert page.locator("#pill-tw2m").is_enabled()
        assert page.locator("#pill-twaloft").is_enabled()
        assert not errors, errors
        browser.close()
        print("Browser tests: legacy and schema-7 fixture, product/window race, PNG and wet-bulb overlays passed")
finally:
    server.shutdown()
