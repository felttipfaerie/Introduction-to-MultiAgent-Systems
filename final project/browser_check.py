from threading import Thread
from playwright.sync_api import sync_playwright
from app import HTTPServer, Handler

with HTTPServer(("127.0.0.1", 0), Handler) as server, sync_playwright() as pw:
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda e: print(e))
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    page.click("#create")
    page.wait_for_selector("#review")
    page.click("#add")
    page.locator("#questions button").last.click()
    page.click("#run")
    page.wait_for_selector("#out")
    assert "3 unique papers" in page.inner_text("#out")
    assert "Evidence gap" in page.inner_text("#out")
    print(page.inner_text("#out")[:300])
    page.select_option("#mode", "live")
    assert page.is_visible("#key") and not page.is_visible("#run")
    browser.close()
    server.shutdown()
