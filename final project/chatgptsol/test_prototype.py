import json
from threading import Thread

import pytest

import app
import ranking
from agents import Plan, Planner
from providers import Providers, TOPIC, QUESTIONS
from sources import scholar


def test_approval(tmp_path):
    with pytest.raises(ValueError, match="Approve"):
        Planner(Providers(True), tmp_path).run(None)
    assert not list(tmp_path.iterdir())


def test_demo(tmp_path):
    plan = Plan(TOPIC, tuple(QUESTIONS), .4, 10, True)
    report = Planner(Providers(True), tmp_path).run(plan)
    folder = tmp_path / report["run_id"]
    assert json.loads((folder / "report.json").read_text(encoding="utf-8")) == report
    md = (folder / "report.md").read_text(encoding="utf-8")
    assert [len(q["attempts"]) for q in report["questions"]] == [1, 1, 3]
    assert report["questions"][-1]["gap"]
    assert "Evidence gap" in md
    for q in report["questions"]:
        scores = {}
        for record in q["records"]:
            assert record["question_id"] == q["id"]
            assert record["score"] is not None
            if record["id"] in q["ranked_ids"]:
                assert record["summary"] and record["url"] in md
                scores[record["id"]] = record["score"]
        assert len(scores) == len(q["ranked_ids"])
        assert [scores[pid] for pid in q["ranked_ids"]] == sorted(scores.values(), reverse=True)
    assert all(m["question_id"] in {"Q1", "Q2", "Q3"} for m in report["messages"])


def test_two_sources_and_duplicates(monkeypatch, tmp_path):
    p = Providers(True)
    p.demo = False
    p.sources = {"arXiv": None, "Semantic Scholar": None}
    calls = []

    def search(name, query, limit, log):
        calls.append(name)
        return [{"url": "https://arxiv.org/abs/1706.03762", "title": "Attention",
                 "abstract": "Test", "year": 2017}]

    monkeypatch.setattr(p, "search", search)
    monkeypatch.setattr(p, "rephrase", lambda q, prev, log: "New query " + str(len(prev)))
    monkeypatch.setattr(p, "summarize", lambda paper, log: ("Excerpt", "Test"))
    monkeypatch.setattr(ranking, "rank", lambda q, rows: [.8] * len(rows))
    report = Planner(p, tmp_path).run(Plan(TOPIC, ("Attention?",), .4, 5, False))
    q = report["questions"][0]
    assert calls == ["arXiv", "Semantic Scholar"] * 3
    assert len(q["ranked_ids"]) == 1 and q["gap"]
    assert all(r["decision"] == "Duplicate" for r in q["records"][1:])


def test_scholar_metadata(monkeypatch):
    payload = {"data": [{"externalIds": {"ArXiv": "1706.03762"}, "title": "Attention",
                         "isOpenAccess": True, "url": "https://www.semanticscholar.org/paper/abc"}]}
    monkeypatch.setattr("sources.request", lambda url: json.dumps(payload).encode())
    assert scholar("attention", 3)[0]["arxiv"] == "1706.03762"


def test_scholar_key_is_only_sent_to_scholar(monkeypatch):
    requests = []

    def request(url, headers=None):
        requests.append((url, headers))
        return b'{"data": []}'

    monkeypatch.setattr("sources.request", request)
    providers = Providers(False, scholar_key="example-secret")
    assert providers.search("Semantic Scholar", "attention", 3, print) == []
    url, headers = requests[0]
    assert url.startswith("https://api.semanticscholar.org/")
    assert "example-secret" not in url
    assert headers == {"x-api-key": "example-secret"}


@pytest.mark.parametrize("header, delays", [(None, [15]), ("22", [22]), ("90", [])])
def test_scholar_rate_limit(monkeypatch, header, delays):
    from urllib.error import HTTPError
    from agents import Retriever

    requests = []
    sleeps = []

    def limited(url, headers=None):
        requests.append(url)
        response_headers = {"Retry-After": header} if header else {}
        raise HTTPError(url, 429, "Too Many Requests", response_headers, None)

    monkeypatch.setattr("sources.request", limited)
    monkeypatch.setattr("sources.time.sleep", sleeps.append)
    monkeypatch.setattr("sources.time.monotonic", lambda: 1000 + sum(sleeps))
    providers = Providers(False)
    providers.sources["arXiv"] = lambda query, limit: [{"title": "ArXiv result"}]
    question = {"id": "Q1", "records": []}
    attempts = []
    for number in [1, 2]:
        attempt = {"number": number, "wording": "Attention", "searches": []}
        Retriever(providers).search(question, attempt, 5, lambda *args: None)
        attempts.append(attempt)
    expected = delays or [3.1]
    assert [seconds for seconds in sleeps if seconds > 0] == pytest.approx(expected)
    assert len(requests) == 1 + len(delays)
    assert len(question["records"]) == 2
    assert attempts[0]["searches"][1]["status"] == "error"
    assert attempts[1]["searches"][1]["status"] == "deferred"
    assert "429" in attempts[1]["searches"][1]["error"]


def test_llm_fallback(monkeypatch):
    from urllib.error import HTTPError
    requests = []

    def request(url, payload, headers=None):
        requests.append((url, payload["model"]))
        if headers:
            raise HTTPError(url, 401, "Invalid key", {}, None)
        return json.dumps({"message": {"content": json.dumps({"questions": QUESTIONS})}}).encode()

    monkeypatch.setattr("sources.request", request)
    log = []
    assert Providers(False, "test-key").plan(TOPIC, log.append) == QUESTIONS
    assert [model for _, model in requests] == ["openai/gpt-oss-120b", "llama3.2"]
    assert "test-key" not in str(log)


def test_provider_errors(monkeypatch):
    from urllib.error import HTTPError, URLError

    def request(url, payload, headers=None):
        if headers:
            raise HTTPError(url, 401, "Invalid key", {}, None)
        raise URLError(ConnectionRefusedError())

    monkeypatch.setattr("sources.request", request)
    monkeypatch.setattr("sources.time.sleep", lambda seconds: None)
    with pytest.raises(RuntimeError) as error:
        Providers(False, "private-key").plan(TOPIC, print)
    message = str(error.value)
    assert "Groq" in message and "HTTP 401" in message
    assert "Ollama" in message and "Connection refused" in message
    assert "private-key" not in message


def test_live_summary(monkeypatch):
    def request(url, payload, headers=None):
        content = json.dumps({"summary": ["The authors compare two models."]})
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()

    monkeypatch.setattr("sources.request", request)
    result = Providers(False, "test-key").summarize({"title": "Models", "abstract": "Comparison"}, print)
    assert result == ("The authors compare two models.", "openai/gpt-oss-120b")


def test_browser(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            url = f"http://127.0.0.1:{server.server_port}"
            page.goto(url)
            for width in (1280, 768, 390):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator('[value="live"]').check()
            assert page.locator("#scholar-key").is_enabled()
            page.locator('[value="demo"]').check()
            page.route("**/plan", lambda route: route.abort(), times=1)
            page.locator("#propose").click()
            page.wait_for_selector("#error", state="visible")
            message = page.locator("#error").inner_text()
            assert "Preparing questions" in message and "Start.cmd" in message
            assert "Failed to fetch" not in message
            page.locator("#propose").click()
            page.wait_for_selector("#approve")
            assert page.locator(".question").count() == 3
            assert not list(tmp_path.iterdir())
            assert page.evaluate("""async () => {
                const response = await fetch('/approve', {
                    method: 'POST',
                    headers: {'X-Session': document.querySelector('meta[name=session]').content},
                    body: JSON.stringify({demo: true, topic: 'Test', approved: false})
                })
                return (await response.json()).error === 'Approval required.'
            }""")
            page.locator("#add").click()
            page.locator(".question button").last.click()
            page.locator("#limit").fill("8")
            page.locator("#cutoff").fill("0.42")
            before = len(app.jobs)
            page.route("**/status", lambda route: route.abort(), times=1)
            page.locator("#approve").press("Enter")
            page.wait_for_selector("#reconnect")
            assert "Checking search progress" in page.locator("#error").inner_text()
            assert page.locator("#limit").input_value() == "8"
            page.locator("#reconnect").click()
            page.wait_for_selector("#results", timeout=60000)
            assert len(app.jobs) == before + 1
            assert page.locator(".paper a").count() > 0
            assert page.locator(".gap").count() > 0
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for ext in ("json", "md"):
                with page.expect_download() as download:
                    page.locator("#" + ext).click()
                assert download.value.path().stat().st_size > 0
            assert not errors
        finally:
            browser.close()
            server.shutdown()
