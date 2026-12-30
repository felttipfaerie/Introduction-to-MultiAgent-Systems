"""Exercise the browser, parallel workers and saved reports without contacting APIs."""
import json
from threading import Barrier, Thread
from urllib.error import HTTPError

import pytest
from pypdf import PdfReader

import app
import benchmark
import ranking
import sources
from agents import Plan
from providers import GROQ_MODEL, LOCAL_MODEL, Providers

QUESTION = "Does screen time affect sleep quality in children under 5?"
CRITERIA = ("Children under 5", "Screen time", "Sleep quality")
PLAN = Plan(QUESTION, (QUESTION,), .4, 10, False, (CRITERIA,), ("arXiv",))
ABSTRACT = "Children aged 3–4 years were observed. Screen time was associated with sleep quality."


@pytest.fixture
def simulated(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "RATE_DIR", tmp_path)
    monkeypatch.setattr(sources.time, "sleep", lambda delay: None)
    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    calls = []
    requests = []
    ready = Barrier(2, timeout=5)

    def retrieve(self, name, query, limit, log):
        calls.append(query)
        if len(calls) > 1:
            return []
        return [{"url": "https://arxiv.org/abs/" + str(i), "title": f"Example paper {i} & sleep",
                 "year": 2024, "abstract": ABSTRACT} for i in range(1, 4)]

    def request(url, payload=None, headers=None, **kwargs):
        if url.endswith("/tags"):
            return json.dumps({"models": [{"name": "llama3.2:latest", "details": {"parameter_size": "3.2B"},
                                            "digest": "example"}]}).encode()
        model = payload["model"]
        remote = model == GROQ_MODEL
        assert bool(headers) == remote
        messages = payload["messages"]
        prompt = json.loads(messages[1]["content"])
        requests.append((model, prompt))
        if "criteria" in prompt:
            ready.wait()
            assert prompt["question"] == QUESTION and prompt["abstract"] == ABSTRACT
            quotes = ["aged 3–4 years", "Screen time", "sleep quality"]
            if not remote:
                quotes[2] = "not in the abstract"
            content = {"checks": [{"status": "Meets", "quote": value, "reason": "Example"} for value in quotes]}
        else:
            assert prompt["abstract"] == ABSTRACT
            content = {"summary": ["Simulated Groq summary." if remote else "Simulated Llama summary."]}
        reply = {"message": {"content": json.dumps(content)}}
        return json.dumps({"choices": [reply]} if remote else reply).encode()

    monkeypatch.setattr(Providers, "search", retrieve)
    monkeypatch.setattr(sources, "request", request)
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.72] * len(rows))
    return calls, requests


def test_comparison(simulated, tmp_path):
    searches, requests = simulated
    report = benchmark.compare(PLAN, Providers(False, "private-test-key"), tmp_path)
    assert len(searches) == 3 and len(set(searches)) == 3
    assert len(requests) == 12
    assert [prompt for model, prompt in requests if model == GROQ_MODEL] == [
        prompt for model, prompt in requests if model == LOCAL_MODEL]
    assert not report["incomplete"]
    scores = report["metrics"]
    assert scores["models"][GROQ_MODEL]["distinct"] == 3
    assert scores["models"][LOCAL_MODEL]["distinct"] == 0
    assert scores["models"][LOCAL_MODEL]["unverified_quotes"] == 3
    assert scores["agreed"] == 0 and scores["paired"] == 3
    assert all(stats["summaries"] == 3 for stats in scores["models"].values())
    batches = [stats["batches"] for stats in report["questions"][0]["models"].values()]
    assert [b["papers"] for b in batches[0]] == [b["papers"] for b in batches[1]]
    assert [b["stage"] for b in batches[0]] == ["screen", "summary"]
    folder = tmp_path / report["run_id"]
    assert "private-test-key" not in (folder / "comparison.json").read_text(encoding="utf-8")
    reader = PdfReader(folder / "comparison.pdf")
    text = " ".join(page.extract_text() for page in reader.pages)
    assert "Example paper 1 & sleep" in text
    assert text.count("Simulated Groq summary.") == text.count("Simulated Llama summary.") == 3
    assert "private-test-key" not in text
    assert any(page.get("/Annots") for page in reader.pages)


def test_no_fallback_when_groq_rejects_key(monkeypatch, simulated, tmp_path):
    calls = []
    original = sources.request

    def request(url, payload=None, headers=None, **kwargs):
        if not payload:
            return original(url)
        calls.append(payload["model"])
        if headers:
            raise HTTPError(url, 401, "Rejected", {}, None)
        return json.dumps({"message": {"content": json.dumps({"checks": [
            {"status": "Meets", "quote": term} for term in ("aged 3–4 years", "Screen time", "sleep quality")
        ]})}}).encode()

    monkeypatch.setattr(sources, "request", request)
    report = benchmark.compare(PLAN, Providers(False, "private-test-key"), tmp_path)
    assert report["incomplete"] and "401" in report["metrics"]["failures"][0]
    assert calls.count(GROQ_MODEL) == 1 and calls.count(LOCAL_MODEL) == 3
    assert report["metrics"]["paired"] == 0
    assert not report["metrics"]["models"][GROQ_MODEL]["included"]


def test_local_inference_has_longer_deadline_and_no_duplicate_timeout(monkeypatch):
    deadlines = []

    def request(url, payload, *, timeout):
        deadlines.append(timeout)
        raise TimeoutError()

    monkeypatch.setattr(sources, "request", request)
    local = Providers(False, only_model=LOCAL_MODEL)
    with pytest.raises(RuntimeError, match="180 seconds"):
        local.summarize({"title": "Example", "abstract": ABSTRACT}, print)
    assert deadlines == [180]


def test_preflight_before_retrieval(monkeypatch, simulated, tmp_path):
    searches, requests = simulated
    monkeypatch.setattr(sources, "request", lambda url: b'{"models":[]}')
    with pytest.raises(RuntimeError, match="ollama pull"):
        benchmark.compare(PLAN, Providers(False, "private-test-key"), tmp_path)
    assert not searches and not requests


def test_empty_search_does_not_claim_model_agreement(monkeypatch, simulated, tmp_path):
    monkeypatch.setattr(Providers, "search", lambda *args: [])
    report = benchmark.compare(PLAN, Providers(False, "private-test-key"), tmp_path)
    assert report["metrics"]["paired"] == 0 and not simulated[1]
    pdf = PdfReader(tmp_path / report["run_id"] / "comparison.pdf")
    assert "No paired screening decisions" in pdf.pages[0].extract_text()


def test_shared_exclusion_is_not_model_agreement(monkeypatch, simulated, tmp_path):
    monkeypatch.setattr(Providers, "search", lambda *args: [
        {"title": "Older participants", "url": "https://arxiv.org/abs/1234",
         "abstract": "Participants were young adults."}
    ])
    report = benchmark.compare(PLAN, Providers(False, "private-test-key"), tmp_path)
    assert report["metrics"]["shared_exclusions"] == 1
    assert report["metrics"]["paired"] == 0 and not simulated[1]
    assert len(report["questions"][0]["records"]) == 3


def test_browser_comparison(simulated):
    from playwright.sync_api import sync_playwright

    with app.LocalServer(("127.0.0.1", 0), app.Handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 850})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.locator('[value="live"]').check()
            page.locator("#key").fill("private-test-key")
            page.locator("#topic").fill(QUESTION)
            page.locator("#manual").click()
            for field, term in zip(page.locator(".criteria input").all(), CRITERIA, strict=True):
                field.fill(term)
            page.locator('#source-options [value="OpenAlex"]').uncheck()
            page.locator('#source-options [value="Semantic Scholar"]').uncheck()
            page.locator("#compare").check()
            assert not simulated[0] and not simulated[1]
            page.locator("#approve").click()
            page.wait_for_selector("#results", timeout=15000)
            assert "3 distinct qualifying papers" in page.locator("#report").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for ext in ("json", "pdf"):
                with page.expect_download() as download:
                    page.locator("#" + ext).click()
                assert download.value.suggested_filename == "comparison." + ext
                assert download.value.path().stat().st_size > 0
            assert not errors
        finally:
            browser.close()
            server.shutdown()
