import json
from threading import Thread

import pytest

import app
import ranking
import screening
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


def test_local_server_rejects_duplicate_listener():
    with app.LocalServer(("127.0.0.1", 0), app.Handler) as server:
        with pytest.raises(OSError):
            app.LocalServer(server.server_address, app.Handler)


def test_source_selection_and_duration(tmp_path, monkeypatch):
    from agents import Retriever
    data = {"topic": "Learning", "questions": ["Learning?"], "criteria": [["students", "coding", "feedback"]],
            "demo": False, "cutoff": 0.4, "limit": 10, "sources": ["ERIC", "OpenAlex"]}
    assert app.approved(data).sources == ("ERIC", "OpenAlex")
    with pytest.raises(ValueError, match="source"):
        app.approved({**data, "sources": []})
    with pytest.raises(ValueError, match="source"):
        app.approved({**data, "sources": ["unknown"]})
    provider = Providers(False)
    provider.sources = {"ERIC": lambda query, limit: []}
    attempt = {"number": 1, "wording": "Learning", "searches": []}
    Retriever(provider).search({"id": "Q1", "records": []}, attempt, 10, lambda *args: None)
    assert attempt["searches"][0]["elapsed_seconds"] >= 0


def test_openalex_metadata(monkeypatch):
    payload = {"results": [{"id": "https://openalex.org/W123", "title": "Learning",
                            "abstract_inverted_index": {"a": [0, 2], "b": [1]},
                            "doi": "https://doi.org/10.1/test", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/42/"},
                            "open_access": {"is_oa": True}}]}
    monkeypatch.setattr("sources.request", lambda url: json.dumps(payload).encode())
    from sources import openalex
    row = openalex("learning", 1)[0]
    assert row["abstract"] == "a b a" and row["doi"] == "10.1/test" and row["pmid"] == "42"


def test_eric_access_and_embedded_error(monkeypatch):
    from sources import eric
    data = {"response": {"docs": [{"id": "EJ123", "title": "Students&apos; work", "e_fulltextactual": 1}]}}
    monkeypatch.setattr("sources.request", lambda url: json.dumps(data).encode())
    row = eric("coding", 1)[0]
    assert row["open_access"] and row["title"] == "Students' work"
    assert row["url"] == "https://eric.ed.gov/?id=EJ123"
    data["error"] = {"code": 400}
    with pytest.raises(ValueError, match="ERIC"):
        eric("coding", 1)


def test_europe_pmc_metadata(monkeypatch):
    from sources import europe_pmc
    payload = {"resultList": {"result": [{"id": "42", "source": "MED", "pmid": "42",
                                         "isOpenAccess": "Y", "abstractText": "<b>Study</b> &amp; data"}]}}
    monkeypatch.setattr("sources.request", lambda url: json.dumps(payload).encode())
    row = europe_pmc("learning", 1)[0]
    assert row["url"] == "https://europepmc.org/article/MED/42"
    assert row["abstract"].strip() == "Study & data" and row["open_access"]


def test_source_overlap():
    from compare_sources import clusters, stats
    records = [
        {"title": "One", "url": "https://arxiv.org/abs/123v2", "arxiv": "123v2", "source": "arXiv"},
        {"title": "One revised", "url": "https://openalex.org/W1", "doi": "10.48550/arXiv.123",
         "source": "OpenAlex", "pmid": "23", "score": .62},
        {"title": "One final", "url": "https://pubmed.ncbi.nlm.nih.gov/23/", "pmid": 23, "source": "PubMed"},
        {"title": "Two", "url": "https://openalex.org/W2", "source": "OpenAlex", "score": .31},
    ]
    groups = clusters(records)
    assert len(groups) == 2
    coverage = stats(groups, "OpenAlex", .4)
    assert (coverage["unique"], coverage["exclusive"], coverage["above_cutoff"]) == (2, 1, 1)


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
    providers.sources = {name: providers.sources[name] for name in ("arXiv", "Semantic Scholar")}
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
    planned = [{"question": q, "criteria": ["transformers", "language models", "efficiency"]} for q in QUESTIONS]

    def request(url, payload, headers=None):
        requests.append((url, payload["model"]))
        if headers:
            raise HTTPError(url, 401, "Invalid key", {}, None)
        return json.dumps({"message": {"content": json.dumps({"questions": planned})}}).encode()

    monkeypatch.setattr("sources.request", request)
    log = []
    assert Providers(False, "test-key").plan(TOPIC, log.append) == planned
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


SLEEP = "What is the relationship between screen time duration and sleep quality in children under 5?"
CRITERIA = ("Children under 5", "Screen time", "sleep quality")


@pytest.mark.parametrize("source", ["arXiv", "Semantic Scholar", "PubMed", "OpenAlex", "ERIC", "Europe PMC"])
def test_grouped_search(source):
    queries = [screening.query_for(source, CRITERIA, n) for n in range(1, 4)]
    assert len(set(queries)) == 3
    for query in queries:
        assert all(term.casefold() in query.casefold() for term in CRITERIA)
        assert query.count(" + " if source == "Semantic Scholar" else " AND ") >= 2
        assert (" | " if source == "Semantic Scholar" else " OR ") in query


@pytest.mark.parametrize("text, expected", [
    ("Participants aged 6 to 17 years", screening.EXCLUDED),
    ("Participants were young adults.", screening.EXCLUDED),
    ("Children aged 2–5 years", screening.UNCLEAR),
    ("Children aged 24 to 72 months", screening.UNCLEAR),
    ("Children aged 3–4 years", screening.MEETS),
    ("Children aged 6–48 months", screening.MEETS),
    ("Preschool children", screening.UNCLEAR),
    ("WHO guidelines for children under 5 years.", screening.UNCLEAR),
    ("Children aged 4 years 9 months to 5 years 3 months.", screening.UNCLEAR),
])
def test_age_limits(text, expected):
    result = screening.age_check(text)
    assert result["status"] == expected
    assert result["quote"] in text


def test_screening_requires_verified_evidence(monkeypatch):
    paper = {"abstract": "The participants were children aged 3–4 years. We measured screen time."}
    items = [{"status": "Meets", "quote": value} for value in ("aged 3–4 years", "screen time", "sleep quality")]
    content = json.dumps({"checks": items})
    monkeypatch.setattr("sources.request", lambda *args: json.dumps(
        {"choices": [{"message": {"content": content}}]}).encode())
    checks, model = Providers(False, "test-key").screen(paper, CRITERIA, print)
    assert [item["status"] for item in checks] == [screening.MEETS, screening.MEETS, screening.UNCLEAR]


def test_measurements_alone_do_not_establish_relationship():
    text = "Children aged 3–4 years participated. Screen time and sleep quality were assessed via parent questionnaire."
    checks = screening.local_checks(CRITERIA, text)
    assert [c["status"] for c in checks] == [screening.MEETS, screening.UNCLEAR, screening.UNCLEAR]


def test_background_evidence_does_not_establish_outcome():
    text = ("Research suggests that screen time is linked to language development. "
            "This review examined correlates of screen time in children aged 0–36 months.")
    checks = screening.local_checks(("Children under 5", "Screen time", "language development"), text)
    assert checks[-1]["status"] == screening.UNCLEAR


def test_eligibility_controls_retry(monkeypatch, tmp_path):
    p = Providers(False)
    p.local_available = False
    p.sources = {"arXiv": None}
    p.rephrase = lambda question, previous, log: "Reworded question"
    p.summarize = lambda paper, log: ("Excerpt", "Sample")
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.8] * len(rows))
    records = [
        "We examined the relationship between screen time and sleep quality in young adults.",
        "We examined the relationship between screen time and sleep quality in children aged 2–6 years.",
        "We studied children aged 3–4 years. We measured vitamin D.",
    ]
    accepted = "We examined the association between screen time and sleep quality in children aged 3–4 years."

    def search(name, query, limit, log):
        batch = records if "preschool" not in query else [accepted] * 3
        return [{"url": f"https://arxiv.org/abs/{i}", "title": f"Paper {i}", "abstract": text, "year": 2024}
                for i, text in enumerate(batch, 1 if batch is records else 4)]

    p.search = search
    plan = Plan(SLEEP, (SLEEP,), .4, 10, False, (CRITERIA,))
    report = Planner(p, tmp_path).run(plan)
    q = report["questions"][0]
    assert [a["included_total"] for a in q["attempts"]] == [0, 3]
    assert [p["decision"] for p in q["records"][:3]] == ["Excluded by criteria", "Needs review", "Needs review"]
    assert not q["gap"]
    assert all(r["summary"] for r in q["records"][3:])
    assert "young adults" in (tmp_path / report["run_id"] / "report.md").read_text(encoding="utf-8")


def test_live_review_form(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    monkeypatch.setattr(Providers, "plan", lambda self, topic, log: [{"question": SLEEP, "criteria": CRITERIA}])
    monkeypatch.setattr(Providers, "rephrase", lambda self, question, previous, log: question)
    monkeypatch.setattr(Providers, "search", lambda self, source, query, limit, log: [
        {"title": "Mixed ages", "year": 2024, "url": "https://arxiv.org/abs/1234",
         "abstract": "Children aged 2 to 6 years. Screen time and sleep quality were measured."}
    ] if source == "arXiv" else [])
    monkeypatch.setattr(Providers, "screen", lambda self, paper, criteria, log, question:
                        (screening.local_checks(criteria, paper["abstract"]), "Local checks"))
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.8] * len(rows))
    with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            page = browser.new_page(viewport={"width": 390, "height": 850})
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.locator('[value="live"]').check()
            page.locator("#topic").fill(SLEEP)
            page.locator("#propose").click()
            page.wait_for_selector(".criteria")
            assert page.locator(".criteria input").count() == 3
            assert page.locator("#source-options input:checked").count() == 6
            page.locator('#source-options [value="ERIC"]').uncheck()
            page.locator(".criteria input").last.fill("Sleep quality | sleep disorders")
            assert not list(tmp_path.iterdir())
            page.locator("#approve").click()
            page.wait_for_selector("#results")
            assert "0 qualifying papers" in page.locator("#report").inner_text()
            page.get_by_text("Needs review (1)", exact=False).first.click()
            assert "aged 2 to 6 years" in page.locator("#report").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            saved = json.loads(next(tmp_path.glob("*/report.json")).read_text(encoding="utf-8"))
            assert saved["questions"][0]["criteria"][2] == "Sleep quality | sleep disorders"
            assert "ERIC" not in saved["sources"] and len(saved["sources"]) == 5
        finally:
            browser.close()
            server.shutdown()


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
