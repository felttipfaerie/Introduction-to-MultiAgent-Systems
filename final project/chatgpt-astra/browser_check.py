import json
from threading import Thread
from tempfile import TemporaryDirectory
from pathlib import Path
from agents import Storage
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from app import HTTPServer, Handler

with (TemporaryDirectory(dir=Path(__file__).parent) as tmp,
      patch.object(Storage.save, "__defaults__", (Path(tmp),)),
      HTTPServer(("127.0.0.1", 0), Handler) as server, sync_playwright() as pw):
    Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda e: print(e))
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    page.evaluate("document.fonts.ready")
    assert page.evaluate("document.fonts.check('700 16px Montserrat')")
    assert page.locator("nav [aria-current]").inner_text() == "Interactive labs"
    for width in (1366, 800, 390, 320):
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator("#create").evaluate("e => getComputedStyle(e).justifyContent === 'center'")
    page.keyboard.press("Tab")
    assert page.locator(".skip-link").evaluate("e => e.matches(':focus-visible')")
    page.set_viewport_size({"width": 1280, "height": 850})
    page.click("#create")
    page.wait_for_selector("#review")
    page.click("#add")
    page.locator("#questions button").last.click()
    page.click("#run")
    page.wait_for_selector("#out")
    assert "3 unique papers" in page.inner_text("#out")
    assert "Evidence gap" in page.inner_text("#out")
    assert "No backups used." in page.inner_text("#out")
    print(page.inner_text("#out")[:300])
    page.select_option("#mode", "live")
    assert page.is_visible("#key") and not page.is_visible("#run")
    assert page.is_visible("#scholarKey")
    page.fill("#scholarKey", "scholar-test-only")
    page.fill("#key", "test-only")
    page.fill("#topic", "Language models")
    reply = json.dumps({"choices": [{"message": {"content": '{"questions":["What is BERT?"]}'}}]})

    def lose_first_reply(route):
        assert "scholar_key" not in route.request.post_data_json
        response = route.fetch()
        assert response.ok
        route.fulfill(status=200, body="", content_type="application/json")

    with patch("providers.request", return_value=reply) as request:
        page.route("**/plan", lose_first_reply, times=1)
        page.click("#create")
        page.wait_for_selector("#review")
        assert page.input_value("#questions textarea") == "What is BERT?"
        assert request.call_count == 1

    def blocked(terms, log, api_key):
        assert api_key == "scholar-test-only"
        log.append(dict(error=429))
        raise RuntimeError()

    with patch("providers.arxiv", return_value=("example", [])), patch("providers.scholar", side_effect=blocked), patch("providers.LanguageModel.ask", return_value={"terms": ["example"]}):
        page.click("#run")
        page.wait_for_selector("#out")
        assert "Search incomplete" in page.inner_text("#out")
        assert "HTTP 429" in page.inner_text("#out")
        assert "Evidence gap" not in page.inner_text("#out")
        assert "scholar-test-only" not in page.inner_text("#out")

    page.route("**/plan", lambda route: route.fulfill(status=200, body="{"), times=2)
    page.click("#create")
    page.get_by_text("an unreadable reply", exact=False).wait_for()
    assert page.input_value("#topic") == "Language models"

    def denied(service, url, log, *args):
        log.append(dict(service=service, error=401))
        raise RuntimeError("Unavailable")

    with patch("providers.request", side_effect=denied):
        page.click("#create")
        page.get_by_text("Groq rejected the API key", exact=False).wait_for()
        assert "test-only" not in page.inner_text("#status")
    print("Draft retry, malformed reply and authentication checks passed.")
    browser.close()
    server.shutdown()
