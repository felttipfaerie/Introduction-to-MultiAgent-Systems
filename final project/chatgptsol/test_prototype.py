import json
from threading import Thread

import pytest

import app
import credentials
import ranking
from queries import question_query
from agents import Plan, Planner
from providers import LOCAL_MODEL, Providers, TOPIC, QUESTIONS, read_answer
import sources
from sources import scholar

read_windows_key = credentials.read


@pytest.fixture(autouse=True)
def isolate_rate_clocks(tmp_path, monkeypatch):
    monkeypatch.setattr("sources.RATE_DIR", tmp_path)
    for _, variable in credentials.SERVICES.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(credentials, "read", lambda service: "")
    monkeypatch.setattr(credentials, "target", lambda service: pytest.fail("Unexpected Windows key access"))


def test_windows_saved_key_round_trip(monkeypatch):
    import os
    from uuid import uuid4

    if os.name != "nt":
        pytest.skip("Windows Credential Manager requires Windows")
    monkeypatch.setattr(credentials, "read", read_windows_key)
    name = "chatgptsol/test/" + uuid4().hex
    monkeypatch.setattr(credentials, "target", lambda service: name)
    try:
        assert credentials.read("scholar") == ""
        credentials.save("scholar", " test-key-one ")
        assert credentials.read("scholar") == "test-key-one"
        credentials.save("scholar", "test-key-two")
        assert credentials.read("scholar") == "test-key-two"
    finally:
        credentials.forget("scholar")
    assert credentials.read("scholar") == ""


def test_saved_key_precedence_and_isolation(monkeypatch):
    import compare_sources

    saved = {"scholar": "stored-scholar", "openalex": "stored-openalex"}
    monkeypatch.setattr(credentials, "read", saved.get)
    assert Providers(False).scholar_key == "stored-scholar"
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "environment-key")
    assert Providers(False).scholar_key == "environment-key"
    assert Providers(False, scholar_key="override").scholar_key == "override"
    assert Providers(False).openalex_key == "stored-openalex"
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt: pytest.fail("Unexpected key prompt"))
    assert compare_sources.prompt_keys(only_missing=True) == {}
    monkeypatch.setattr(credentials, "read", lambda service: pytest.fail("Unexpected read"))
    assert not Providers(True).openalex_key
    assert not Providers(False, selected=("arXiv",)).openalex_key


def test_unavailable_store_keeps_one_search_override(monkeypatch):
    def unavailable(service):
        raise OSError("private diagnostic")

    monkeypatch.setattr(credentials, "read", unavailable)
    assert credentials.status("scholar")["saved"] is None
    with pytest.raises(RuntimeError, match="Semantic Scholar key unavailable") as exc:
        Providers(False, selected=("Semantic Scholar",))
    assert "private diagnostic" not in str(exc.value)
    assert Providers(False, scholar_key="one-run", selected=("Semantic Scholar",)).scholar_key == "one-run"


def test_key_controls_and_reuse(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError

    store = {}
    sent = []
    monkeypatch.setattr(credentials, "read", lambda service: store.get(service, ""))
    monkeypatch.setattr(credentials, "save", lambda service, value: store.update({service: credentials.validate(value)}))
    monkeypatch.setattr(credentials, "forget", lambda service: store.pop(service, None))
    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    monkeypatch.setattr(Providers, "plan", lambda self, topic, log: QUESTIONS)

    def search(self, source, query, limit, log):
        sent.append((source, self.scholar_key, self.openalex_key))
        return []

    monkeypatch.setattr(Providers, "search", search)
    with app.LocalServer(("127.0.0.1", 0), app.Handler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        browser = pw.chromium.launch(channel="msedge", headless=True)
        try:
            with pytest.raises(HTTPError) as exc:
                urlopen(Request(url + "/keys", b'{"action":"forget","service":"scholar"}'))
            assert exc.value.code == 403
            page = browser.new_page(viewport={"width": 390, "height": 850})
            page.goto(url)
            page.locator('[value="live"]').check()
            page.wait_for_selector("#scholar-status:has-text('No saved key')")
            assert page.locator("#scholar-key").is_visible()
            assert page.locator("#openalex-key").is_visible()
            assert not page.locator("#credential summary").is_visible()
            page.locator("#scholar-key").fill("invalid key")
            page.locator("#scholar-save").click()
            page.wait_for_selector("#key-error:has-text('without spaces')")
            assert not store
            for name in ("scholar", "openalex"):
                assert page.locator(f"#{name}-key").is_visible()
                page.locator(f"#{name}-key").fill("dummy-" + name)
                page.locator(f"#{name}-save").click()
                page.wait_for_selector(f"#{name}-status:has-text('Saved on this computer')")
                assert page.locator(f"#{name}-key").input_value() == ""
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for _ in range(2):
                page.reload()
                page.locator('[value="live"]').check()
                page.wait_for_selector("#key-count:has-text('2 saved')")
                assert not page.locator("#scholar-key").is_visible()
                assert not page.locator("#openalex-key").is_visible()
                assert "dummy-" not in page.content()
                page.locator("#topic").fill("Computing")
                page.locator("#propose").click()
                page.locator("#approve").click()
                page.wait_for_selector("#results")
                assert "dummy-" not in page.content()
                assert all("dummy-" not in f.read_text(encoding="utf-8") for f in tmp_path.glob("*/report.*"))
            assert len(sent) == 18
            assert all(s == "dummy-scholar" and o == "dummy-openalex" for _, s, o in sent)
            page.locator("#restart").click()
            page.locator('[value="live"]').check()
            page.locator("#credential summary").click()
            page.locator("#scholar-forget").click()
            page.wait_for_selector("#scholar-status:has-text('No saved key')")
            assert store == {"openalex": "dummy-openalex"}
            page.reload()
            page.locator('[value="live"]').check()
            page.wait_for_selector("#scholar-status:has-text('No saved key')")
            assert page.locator("#scholar-key").is_visible()
            assert page.locator("#openalex-key").is_visible()
            assert not page.locator("#credential summary").is_visible()
        finally:
            browser.close()
            server.shutdown()


def test_approval(tmp_path):
    with pytest.raises(ValueError, match="Approve"):
        Planner(Providers(True), tmp_path).run(None)
    assert not list(tmp_path.iterdir())


def test_demo(tmp_path):
    plan = Plan(TOPIC, tuple(QUESTIONS), 10, True)
    report = Planner(Providers(True), tmp_path).run(plan)
    folder = tmp_path / report["run_id"]
    assert json.loads((folder / "report.json").read_text(encoding="utf-8")) == report
    md = (folder / "report.md").read_text(encoding="utf-8")
    assert [len(q["attempts"]) for q in report["questions"]] == [1, 1, 1]
    assert len(report["dashboard"]["papers"]) == 10
    assert report["dashboard"]["duplicates"] == 20
    assert report["dashboard"]["duplicated_papers"] == 10
    assert md.count("### [") == 10 and "Search coverage" in md
    assert sum("summary" in row for q in report["questions"] for row in q["records"]) == 10
    for q in report["questions"]:
        scores = {}
        for record in q["records"]:
            assert record["question_id"] == q["id"]
            assert record["score"] is not None
            if record["id"] in q["ranked_ids"]:
                assert record["url"] in md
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
    monkeypatch.setattr(p, "summarize", lambda paper, log, *, question: ("Excerpt", "Test"))
    ranked = []

    def rank(q, rows):
        ranked.extend(rows)
        return [.8] * len(rows)

    monkeypatch.setattr(ranking, "rank", rank)
    report = Planner(p, tmp_path).run(Plan(TOPIC, ("Attention?",), 5, False))
    assert len(ranked) == 1
    q = report["questions"][0]
    assert sorted(calls) == ["Semantic Scholar", "arXiv"]
    assert len(q["ranked_ids"]) == 1
    assert report["dashboard"]["shared"] == 1
    assert all(r["decision"] == "Duplicate" for r in q["records"][1:])


def test_local_server_rejects_duplicate_listener():
    with app.LocalServer(("127.0.0.1", 0), app.Handler) as server:
        with pytest.raises(OSError):
            app.LocalServer(server.server_address, app.Handler)


def test_one_search_per_source_and_question(tmp_path, monkeypatch):
    provider = Providers(False)
    calls = []
    summaries = []

    def search(name, query, limit, log):
        calls.append(name)
        return [{"title": name, "url": f"https://arxiv.org/abs/{len(name)}", "year": 2024,
                 "abstract": "We examined the effect of screen time on sleep quality in children aged 3–4 years."}]

    def summarize(paper, log, *, question):
        assert question == SLEEP
        summaries.append(paper["id"])
        return "Summary", "Test"

    provider.search = search
    provider.summarize = summarize
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.8] * len(rows))
    report = Planner(provider, tmp_path).run(Plan(SLEEP, (SLEEP,), 10, False))
    assert sorted(calls) == sorted(provider.sources)
    assert len(report["questions"][0]["attempts"]) == 1
    assert len(summaries) == 3


def test_source_selection_and_duration(tmp_path, monkeypatch):
    from agents import Retriever
    data = {"topic": "Learning", "questions": QUESTIONS, "demo": False, "limit": 10,
            "sources": ["arXiv", "OpenAlex"]}
    assert app.approved(data).limit == 10
    with pytest.raises(ValueError, match="three research questions"):
        app.approved({**data, "questions": ["Learning?"]})
    assert app.approved(data).sources == ("arXiv", "OpenAlex")
    with pytest.raises(ValueError, match="source"):
        app.approved({**data, "sources": []})
    for removed in ("PubMed", "ERIC", "Europe PMC", "unknown"):
        with pytest.raises(ValueError, match="source"):
            app.approved({**data, "sources": [removed]})
    assert list(Providers(False).sources) == ["arXiv", "Semantic Scholar", "OpenAlex"]
    provider = Providers(False)
    provider.sources = {"OpenAlex": lambda query, limit: []}
    attempt = {"number": 1, "wording": "Learning", "searches": []}
    Retriever(provider).search({"id": "Q1", "records": []}, attempt, 10, lambda *args: None)
    assert attempt["searches"][0]["elapsed_seconds"] >= 0


def test_openalex_metadata(monkeypatch):
    payload = {"results": [{"id": "https://openalex.org/W123", "title": "Learning", "cited_by_count": 0,
                            "abstract_inverted_index": {"a": [0, 2], "b": [1]},
                            "doi": "https://doi.org/10.1/test", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/42/"},
                            "open_access": {"is_oa": True}}]}
    monkeypatch.setattr("sources.request", lambda url, **kwargs: json.dumps(payload).encode())
    from sources import openalex
    row = openalex("learning", 1)[0]
    assert row["abstract"] == "a b a" and row["doi"] == "10.1/test" and row["pmid"] == "42"
    assert row["citations"] == 0


def test_keyed_comparison(monkeypatch, capsys):
    import compare_sources
    from urllib.parse import parse_qs, urlsplit

    keys = iter(["test-scholar-key", "test-openalex-key"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(keys))
    monkeypatch.setattr("sources.time.sleep", lambda seconds: None)
    sent = {}

    def fetch(url, headers=None, **kwargs):
        host = urlsplit(url).hostname
        sent[host] = (parse_qs(urlsplit(url).query).get("api_key"), headers)
        responses = {
            "export.arxiv.org": b"<feed/>",
            "api.semanticscholar.org": b'{"data":[]}',
            "api.openalex.org": b'{"results":[]}',
        }
        return responses[host]

    monkeypatch.setattr("sources.request", fetch)
    run = compare_sources.collect(**compare_sources.prompt_keys())
    assert set(sent) == {"export.arxiv.org", "api.semanticscholar.org", "api.openalex.org"}
    assert len(run["questions"]) == 5
    searches = [s for q in run["questions"] for s in q["searches"]]
    assert len(searches) == 15 and all(len(s["http_calls"]) == 1 for s in searches)
    assert all(q["retrieval_seconds"] >= 0 for q in run["questions"])
    assert all(run["keys_used"].values())
    assert sent["api.semanticscholar.org"] == (None, {"x-api-key": "test-scholar-key"})
    assert sent["api.openalex.org"] == (["test-openalex-key"], None)
    assert all(value == (None, None) for host, value in sent.items()
               if host not in ("api.semanticscholar.org", "api.openalex.org"))
    assert "test-" not in json.dumps(run) + capsys.readouterr().out


def test_key_check_distinguishes_rate_limits_and_rejection(monkeypatch, capsys):
    from compare_sources import check_keys
    from urllib.error import HTTPError

    requests = []

    def fetch(url, headers=None, **kwargs):
        requests.append(url)
        raise HTTPError(url, 429 if headers else 401, "Rejected", {}, None)

    monkeypatch.setattr("sources.request", fetch)
    assert not check_keys("dummy-scholar", "dummy-openalex")
    messages = capsys.readouterr().out
    assert "Semantic Scholar: HTTP 429" in messages
    assert "OpenAlex: HTTP 401" in messages
    assert "dummy-" not in messages and len(requests) == 2
    assert not check_keys("same-key", "same-key")
    assert len(requests) == 2


def test_key_check_success(monkeypatch, capsys):
    from compare_sources import check_keys

    monkeypatch.setattr("sources.request", lambda url, headers=None, **kwargs: b'{"data":[]}' if headers else b'{"results":[]}')
    assert check_keys("dummy-scholar", "dummy-openalex")
    assert capsys.readouterr().out.count("HTTP 200") == 2


def test_key_prompt_requires_private_console(monkeypatch):
    from compare_sources import prompt_keys
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="local terminal"):
        prompt_keys()


def test_source_overlap():
    from compare_sources import clusters, stats
    records = [
        {"title": "One", "url": "https://arxiv.org/abs/123v2", "arxiv": "123v2", "source": "arXiv"},
        {"title": "One revised", "url": "https://openalex.org/W1", "doi": "10.48550/arXiv.123",
         "source": "OpenAlex", "pmid": "23", "score": .62},
        {"title": "One final", "url": "https://www.semanticscholar.org/paper/23", "pmid": 23, "source": "Semantic Scholar"},
        {"title": "Two", "url": "https://openalex.org/W2", "source": "OpenAlex", "score": .31},
    ]
    groups = clusters(records)
    assert len(groups) == 2
    coverage = stats(groups, "OpenAlex", .4)
    assert (coverage["unique"], coverage["exclusive"], coverage["above_cutoff"]) == (2, 1, 1)


def test_scholar_metadata(monkeypatch):
    payload = {"data": [{"externalIds": {"ArXiv": "1706.03762"}, "title": "Attention", "citationCount": 17,
                         "isOpenAccess": True, "url": "https://www.semanticscholar.org/paper/abc"}]}
    monkeypatch.setattr("sources.request", lambda url, **kwargs: json.dumps(payload).encode())
    row = scholar("attention", 3)[0]
    assert row["arxiv"] == "1706.03762" and row["citations"] == 17


def test_shared_scholar_request_spacing(monkeypatch, tmp_path):
    import sources
    clock = [1000.0]
    starts = []
    monkeypatch.setattr("sources.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("sources.time.sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))

    def fetch(url, headers=None, **kwargs):
        starts.append(clock[0])
        return b'{"data":[]}'

    monkeypatch.setattr("sources.request", fetch)
    first = Providers(False, scholar_key="fake-key")
    second = Providers(False, scholar_key="fake-key")
    first.search("Semantic Scholar", "attention", 2, print)
    second.search("Semantic Scholar", "(attention) + (transformers)", 2, print)
    scholar("attention", 1, "fake-key")
    assert starts == pytest.approx([1000, 1001.1, 1002.2])
    assert "fake-key" not in (sources.RATE_DIR / "chatgptsol-semantic-scholar.rate").read_text(encoding="ascii")


def test_arxiv_rate_is_shared_across_runs(monkeypatch):
    import sources
    clock = [1000.0]
    starts = []
    monkeypatch.setattr("sources.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("sources.time.sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))

    def fetch(url):
        starts.append(clock[0])
        return b"<feed/>"

    monkeypatch.setattr("sources.request", fetch)
    for _ in range(2):
        Providers(False).search("arXiv", "all:attention", 2, print)
    assert starts == pytest.approx([1000, 1003.1])


@pytest.mark.parametrize("key, operators, expected", [
    ("", 5, 0.11), ("test", 5, 0.04), ("", 6, 1.1), ("test", 6, 0.55),
])
def test_openalex_search_spacing(key, operators, expected):
    from urllib.parse import urlencode
    from sources import interval_for
    params = {"search.title_and_abstract": " AND ".join(["term"] * (operators + 1))}
    if key:
        params["api_key"] = key
    assert interval_for("OpenAlex", "https://api.openalex.org/works?" + urlencode(params)) == expected


def test_retry_after_is_honoured_without_extra_wait(monkeypatch):
    from urllib.error import HTTPError
    import sources
    clock = [1000.0]
    starts = []
    monkeypatch.setattr("sources.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("sources.time.sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))

    def fetch(url, **kwargs):
        starts.append(clock[0])
        if len(starts) == 1:
            raise HTTPError(url, 429, "Rate limited", {"Retry-After": "8"}, None)
        return b'{"results":[]}'

    monkeypatch.setattr("sources.request", fetch)
    assert Providers(False).search("OpenAlex", "attention", 1, print) == []
    assert starts == pytest.approx([1000, 1008])


def test_openalex_daily_limit_defers_future_calls(monkeypatch):
    from urllib.error import HTTPError
    import sources
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        raise HTTPError(url, 429, "Rate limited",
                        {"Retry-After": "7200", "X-RateLimit-Remaining": "0"}, None)

    monkeypatch.setattr("sources.request", fetch)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="7200"):
            Providers(False).search("OpenAlex", "attention", 1, print)
    assert len(calls) == 1


def test_retriever_overlaps_sources_but_preserves_record_order(monkeypatch):
    from threading import Barrier
    from agents import Retriever
    ready = Barrier(3)
    provider = Providers(False)

    def fetch(name, query, limit, log):
        ready.wait(timeout=3)
        return [{"title": name}]

    monkeypatch.setattr(provider, "search", fetch)
    question = {"id": "Q1", "records": []}
    attempt = {"number": 1, "wording": "attention", "searches": []}
    Retriever(provider).search(question, attempt, 10, lambda *args: None)
    assert [row["source"] for row in question["records"]] == list(provider.sources)
    assert all(call["count"] == 1 for call in attempt["searches"])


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
    expected = delays
    assert [seconds for seconds in sleeps if seconds > 0] == pytest.approx(expected)
    assert len(requests) == 1 + len(delays)
    assert len(question["records"]) == 2
    assert attempts[0]["searches"][1]["status"] == "error"
    assert attempts[1]["searches"][1]["status"] == "deferred"
    assert "429" in attempts[1]["searches"][1]["error"]


def test_empty_search_does_not_expand_or_repeat(monkeypatch, tmp_path):
    provider = Providers(False, scholar_key="dummy-key")
    requests = []

    def fetch(url, headers):
        requests.append(url)
        return b'{"data":[]}'

    monkeypatch.setattr("sources.request", fetch)
    plan = Plan("Screen time", ("School readiness?",), 10, False, ("Semantic Scholar",))
    report = Planner(provider, tmp_path).run(plan)
    assert len(requests) == 1
    assert len(report["questions"][0]["attempts"]) == 1
    assert not report["dashboard"]["papers"]
    assert "dummy-key" not in json.dumps(report)
    md = (tmp_path / report["run_id"] / "report.md").read_text(encoding="utf-8")
    assert "0 cleaned" in md


def test_repeated_limit_pauses_checker_and_new_runs(monkeypatch, capsys):
    from compare_sources import check_keys
    from urllib.error import HTTPError

    clock = [1000.0]
    calls = []

    def fetch(url, headers):
        calls.append(clock[0])
        if len(calls) <= 2:
            raise HTTPError(url, 429, "Limited", {"retry-after": "18"}, None)
        return b'{"data":[]}'

    monkeypatch.setattr("sources.request", fetch)
    monkeypatch.setattr("sources.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("sources.time.sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert not check_keys("dummy-key")
    assert "wait of 18s" in capsys.readouterr().out
    clock[0] += 18
    assert not check_keys("dummy-key")
    assert not check_keys("dummy-key")
    assert "Retry in 60s" in capsys.readouterr().out
    provider = Providers(False, scholar_key="dummy-key")
    with pytest.raises(RuntimeError, match="A key was supplied"):
        provider.search("Semantic Scholar", "screen time", 1, print)
    assert calls == [1000, 1018]
    clock[0] += 60
    assert provider.search("Semantic Scholar", "screen time", 1, print) == []
    assert calls == [1000, 1018, 1078]


def test_local_planning_and_summary(monkeypatch):
    calls = []
    replies = iter([{"questions": QUESTIONS}, {"summary": "A concise summary."}])

    def request(url, payload, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert payload["model"] == LOCAL_MODEL and "headers" not in kwargs
        calls.append(json.loads(payload["messages"][1]["content"]))
        return json.dumps({"model": "llama3.2:latest", "message": {"content": json.dumps(next(replies))}}).encode()

    monkeypatch.setattr(sources, "request", request)
    provider = Providers(False, scholar_key="scholar-secret", openalex_key="openalex-secret")
    assert provider.plan(TOPIC, print) == QUESTIONS
    result = provider.summarize({"title": "Sample", "abstract": "Abstract."}, print, question=QUESTIONS[0])
    assert result == ("A concise summary.", LOCAL_MODEL)
    assert calls[-1]["question"] == QUESTIONS[0]
    assert len(calls) == 2 and "secret" not in json.dumps(calls)


def test_unavailable_ollama(monkeypatch):
    from urllib.error import URLError

    def request(*args, **kwargs):
        raise URLError(ConnectionRefusedError())

    monkeypatch.setattr(sources, "request", request)
    provider = Providers(False)
    with pytest.raises(RuntimeError, match="Start Ollama"):
        provider.plan(TOPIC, print)
    summary, method = provider.summarize({"title": "Test", "abstract": "First sentence. Second."}, print)
    assert summary == "First sentence." and "LLM unavailable" in method


@pytest.mark.parametrize("content,reason", [
    ("private content", "Invalid JSON"), ("{}", "Missing summary"),
    ('{"summary":{}}', "Expected a list"), ('{"summary":[]}', "received 0"),
    ('{"summary":["one","two","three"]}', "received 3"),
    ('{"summary":["one",null]}', "Expected text"), ('{"summary":["one"," "]}', "Empty text"),
    (json.dumps({"summary": ["a" * 300, "b" * 300]}), "Combined summary exceeds 600"),
    ('{"summary":[null]}', "Expected text"), ('{"summary":[" "]}', "Empty text"),
    (json.dumps({"summary": ["a" * 601]}), "exceeds 600 characters")
])
def test_rejected_content_is_not_logged(content, reason):
    reply = json.dumps({"message": {"content": content}})
    with pytest.raises(sources.InvalidReply, match=reason) as failure:
        read_answer(reply, "summary", 1)
    assert "private content" not in str(failure.value)


@pytest.mark.parametrize("value,expected", [
    ("  One sentence.  ", "One sentence."),
    (["One sentence."], "One sentence."),
    (["  First sentence. ", " Second sentence.  "], "First sentence. Second sentence."),
    (["a" * 299, "b" * 300], "a" * 299 + " " + "b" * 300),
])
def test_summary_formats_need_one_request(monkeypatch, value, expected):
    calls = []

    def reply(url, payload, **kwargs):
        calls.append(payload["model"])
        return json.dumps({"message": {"content": json.dumps({"summary": value})}}).encode()

    monkeypatch.setattr(sources, "request", reply)
    log = []
    result = Providers(False).summarize({"title": "Test", "abstract": "Sample."}, log.append)
    assert result == (expected, LOCAL_MODEL)
    assert calls == [LOCAL_MODEL]
    assert not any("Retrying" in message for message in log)


@pytest.mark.parametrize("questions", ["One question?", ["First?", "Second?"]])
def test_question_count_stays_strict(questions):
    raw = json.dumps({"message": {"content": json.dumps({"questions": questions})}})
    with pytest.raises(sources.InvalidReply):
        read_answer(raw, "questions", 3)


def test_wrong_model_is_never_counted():
    raw = json.dumps({"model": "unexpected-model", "message": {"content": '{"summary":["text"]}'}})
    with pytest.raises(sources.InvalidReply, match="different model"):
        read_answer(raw, "summary", 1)


def test_short_scholar_pause_waits_once(monkeypatch):
    clock = [1000.0]
    waits = []
    calls = []

    def advance(seconds):
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr("providers.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("providers.time.sleep", advance)
    provider = Providers(False)
    provider.retry_at["Semantic Scholar"] = 1007.0
    provider.sources["Semantic Scholar"] = lambda query, limit: calls.append(clock[0]) or []
    provider.search("Semantic Scholar", "screen time", 10, print)
    assert waits == [7] and calls == [1007]


def test_local_inference_timeout_is_not_replayed(monkeypatch):
    calls = []

    def timeout(url, payload, *, timeout):
        calls.append(timeout)
        raise TimeoutError()

    monkeypatch.setattr(sources, "request", timeout)
    provider = Providers(False)
    with pytest.raises(RuntimeError, match="180 seconds"):
        provider.plan(TOPIC, print)
    assert calls == [180]
    summary, method = provider.summarize({"title": "Test", "abstract": "Sample."}, print)
    assert summary == "Sample." and method == "Abstract excerpt (LLM unavailable)"
    assert calls == [180, 180]


SLEEP = "What is the relationship between screen time duration and sleep quality in children under 5?"



def test_live_queries_use_question_only():
    assert question_query("Semantic Scholar", SLEEP) == SLEEP
    for name in ("arXiv", "OpenAlex"):
        query = question_query(name, SLEEP)
        assert "screen time duration" in query and "sleep quality" in query
        assert "children under 5" in query and " OR " in query
        assert " AND " not in query


def test_live_ranks_every_paper_without_screening(monkeypatch, tmp_path):
    provider = Providers(False)
    papers = ["Participants were young adults.", "Children aged 2 to 6 years.", "No age range reported."]
    provider.search = lambda *args: [
        {"url": f"https://arxiv.org/abs/{i}", "title": f"Paper {i}", "abstract": text}
        for i, text in enumerate(papers)]
    provider.summarize = lambda paper, log, *, question: (paper["abstract"], "Test")
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.12, .7, -.1])
    plan = Plan(SLEEP, (SLEEP,), 10, False, ("arXiv",))
    report = Planner(provider, tmp_path).run(plan)
    q = report["questions"][0]
    assert report["cutoff"] is None and "criteria" not in q
    assert q["ranked_ids"] == ["Q1-P2", "Q1-P1", "Q1-P3"]
    assert len(q["attempts"]) == 1
    assert all(r["decision"] == "Included" and "checks" not in r for r in q["records"])
    md = (tmp_path / report["run_id"] / "report.md").read_text(encoding="utf-8")
    assert "Needs review" not in md and "Required criteria" not in md


@pytest.mark.parametrize("reply, direction, position", [
    (["+84", "2"], "support", 84),
    (["-31", "1"], "challenge", -31),
    (["0", "2"], "mixed", 0),
    (["insufficient", "0"], "insufficient", None),
])
def test_claim_evidence(monkeypatch, reply, direction, position):
    def request(url, data, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        content = json.dumps({"finding": reply})
        return json.dumps({"message": {"content": content}}).encode()

    monkeypatch.setattr(sources, "request", request)
    paper = {"title": "Test", "abstract": "The first sentence. The second sentence."}
    answer = Providers(False, selected=()).finding("Test claim", paper, print)
    assert answer["direction"] == direction and answer["position"] == position
    assert answer["quote"] == {"1": "The first sentence.", "2": "The second sentence.", "0": ""}[reply[1]]


def test_bad_finding_stays_unreviewed(monkeypatch):
    model = Providers(False, selected=())
    monkeypatch.setattr(model, "complete", lambda *args: ["72", "57"])
    with pytest.raises(sources.InvalidReply, match="verified"):
        model.finding("Test claim", {"title": "Test", "abstract": "One sentence."}, print)
    monkeypatch.setattr(model, "complete", lambda *args: ["101", "1"])
    with pytest.raises(sources.InvalidReply, match="between"):
        model.finding("Test claim", {"title": "Test", "abstract": "One sentence."}, print)


@pytest.mark.parametrize("papers, copies", [(1, 30), (30, 2)])
def test_duplicate_papers_and_extra_copies(papers, copies):
    import dashboard

    records = [
        dict(id=f"Q1-P{i}-{j}", title=f"Paper {i}", url=f"https://arxiv.org/abs/{i}",
             source="arXiv", abstract="A result.", question_id="Q1", score=.5)
        for i in range(papers) for j in range(copies)
    ]
    view = dashboard.catalogue({"questions": [{"id": "Q1", "records": records, "attempts": []}]})
    assert view["duplicated_papers"] == papers
    assert view["duplicates"] == papers * (copies - 1)
    assert view["shared"] == 0
    assert all(p["citation_count"] is None for p in view["papers"])


def test_saved_coverage_and_cross_question_duplicates(tmp_path):
    import dashboard

    def row(q, i, name, url, title, abstract, score):
        return dict(id=f"{q}-P{i}", question_id=q, title=title, url=url, source=name,
                    abstract=abstract, score=score)

    a = row("Q1", 1, "arXiv", "https://arxiv.org/abs/111", "Graph theory", "A result.", .6)
    b = row("Q1", 2, "OpenAlex", "https://openalex.org/W1", "Graph theory", None, None)
    c = row("Q2", 1, "Semantic Scholar", "https://semanticscholar.org/paper/1", "Graph theory", "A result.", .9)
    d = row("Q2", 2, "OpenAlex", "https://openalex.org/W2", "No text", " ", None)
    b["citations"] = 17
    c["citations"] = 12
    report = {"run_id": "123456abcdef", "approved_at": "2027-01-02", "topic": "Graphs", "questions": [
        {"id": "Q1", "records": [a, b], "attempts": [{"number": 1, "searches": [
            {"source": "OpenAlex", "status": "ok", "notices": ["HTTP 429. Retrying."]}]}]},
        {"id": "Q2", "records": [c, d], "attempts": [{"number": 1, "searches": [
            {"source": "Semantic Scholar", "status": "error", "error": "HTTP 429"}]}]},
    ]}
    folder = tmp_path / report["run_id"]
    folder.mkdir()
    path = folder / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    view = dashboard.open_report(tmp_path, report["run_id"])["dashboard"]
    assert view["records"] == 4 and len(view["papers"]) == 1
    assert view["duplicates"] == 1 and view["missing"] == 2 and view["shared"] == 1
    paper = view["papers"][0]
    assert paper["id"] == "Q1-P1" and paper["matches"]["Q2"]["score"] == .9
    assert paper["citations"] == {"OpenAlex": 17, "Semantic Scholar": 12}
    assert paper["citation_count"] == 17 and view["duplicated_papers"] == 1
    assert view["coverage"]["OpenAlex"]["limited"] == 1 and view["coverage"]["OpenAlex"]["failed"] == 0
    assert view["coverage"]["Semantic Scholar"]["limited"] == 1 and view["coverage"]["Semantic Scholar"]["failed"] == 1
    assert json.loads(path.read_text(encoding="utf-8")) == report
    with pytest.raises(ValueError):
        dashboard.open_report(tmp_path, "../report")


def test_live_review_form(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    monkeypatch.setattr(Providers, "plan", lambda self, topic, log: [SLEEP, *QUESTIONS[1:]])
    monkeypatch.setattr(Providers, "summarize", lambda self, paper, log, *, question: ("Summary", "Test"))
    monkeypatch.setattr(Providers, "search", lambda self, source, query, limit, log: [
        {"title": "Mixed ages", "year": 2024, "url": "https://arxiv.org/abs/1234",
         "abstract": "Children aged 2 to 6 years. Screen time and sleep quality were measured."}
    ] if source == "arXiv" else [])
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
            page.wait_for_selector("#approve")
            assert page.locator(".question textarea").count() == 3
            assert not page.locator("#cutoff").is_visible()
            assert not page.locator("#add").is_visible()
            assert page.locator(".criteria").count() == 0
            selected = page.locator("#source-options input:checked")
            assert selected.evaluate_all("inputs => inputs.map(i => i.value)") == ["arXiv", "Semantic Scholar", "OpenAlex"]
            page.locator('#source-options [value="OpenAlex"]').uncheck()
            page.locator(".question textarea").first.fill("How does screen time affect sleep?")
            assert not list(tmp_path.iterdir())
            page.locator("#approve").click()
            page.wait_for_selector("#results")
            assert page.locator("#paper-count").inner_text() == "1 paper"
            assert "Needs review" not in page.locator("#report").inner_text()
            page.get_by_text("Original abstract", exact=True).first.click()
            assert "aged 2 to 6 years" in page.locator("#report").inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            saved = json.loads(next(tmp_path.glob("*/report.json")).read_text(encoding="utf-8"))
            assert saved["questions"][0]["approved"] == "How does screen time affect sleep?"
            assert saved["cutoff"] is None and "criteria" not in saved["questions"][0]
            assert saved["sources"] == ["arXiv", "Semantic Scholar"]
        finally:
            browser.close()
            server.shutdown()


def test_browser(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(app, "OUTPUT", tmp_path)
    from itertools import cycle
    labels = cycle([("support", 78), ("challenge", -34), ("mixed", 0)] + [("insufficient", None)] * 5)
    sample = Providers.sample

    def cited_sample(self, query, limit):
        rows = sample(self, query, limit)
        for row, count in zip(rows, [99, 99, 0, 7, 3, 5, 6, None]):
            row["citations"] = count
        return rows

    monkeypatch.setattr(Providers, "sample", cited_sample)

    def finding(self, claim, paper, log):
        direction, position = next(labels)
        return dict(direction=direction, position=position, quote=paper["abstract"][:50])

    monkeypatch.setattr(Providers, "finding", finding)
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
            assert page.locator("#openalex-key").is_enabled()
            assert page.locator('input[type="password"]').count() == 2
            assert page.locator("#compare, #key").count() == 0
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
            page.locator(".question textarea").nth(1).fill(QUESTIONS[1] + " " + "Long question " * 24)
            page.locator("#add").click()
            page.locator(".question button").last.click()
            page.locator("#limit").fill("8")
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
            assert page.locator(".paper").count() == 8
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for ext in ("json", "md"):
                with page.expect_download() as download:
                    page.locator("#" + ext).click()
                assert download.value.path().stat().st_size > 0
            page.locator("#restart").click()
            page.locator("#library summary").click()
            page.locator("#saved-runs button").first.click()
            page.wait_for_selector("#paper-count")
            assert page.locator(".paper").count() == 8
            assert len(app.jobs) == before + 1
            assert page.locator("#coverage tbody tr").count() == 1
            assert page.locator("#metrics button").all_text_contents() == [
                "24Records", "8Cleaned", "8Duplicates", "16Extra copies", "0Missing Abstract"]
            page.locator("#metrics button").nth(1).hover()
            assert "DOI" in page.locator("#metric-help").inner_text()
            page.locator("#metrics button").nth(2).hover()
            assert "1 duplicate" in page.locator("#metric-help").inner_text()
            page.locator("#metrics button").nth(3).focus()
            assert "29 extra copies" in page.locator("#metric-help").inner_text()
            page.keyboard.press("Escape")
            assert not page.locator("#metric-help").is_visible()
            page.locator("#citation-filter").select_option("most")
            assert page.locator(".paper").count() == 2
            assert all("99" in text for text in page.locator(".paper").all_inner_texts())
            page.locator("#citation-filter").select_option("least")
            assert page.locator(".paper").count() == 1
            assert "Citations · arXiv sample 0" in page.locator(".paper").inner_text()
            page.locator("#citation-filter").select_option("")
            for order in ["most", "least"]:
                page.locator("#sort").select_option(order)
                counts = page.evaluate("visible.map(p => p.citation_count)")
                assert counts[-1] is None
                assert counts[:-1] == sorted(counts[:-1], reverse=order == "most")
            assert page.locator("#coverage thead th").all_text_contents() == [
                "Source", "Records", "Cleaned", "Unique to Source", "Missing Abstract", "Failed", "Rate limited"]
            page.locator("#scope").click()
            page.locator('[data-question="Q2"]').click()
            assert page.locator("#scope").inner_text() == "Q2 · " + QUESTIONS[1] + " " + ("Long question " * 24).strip()
            assert page.locator("#scope").evaluate("e => e.scrollWidth <= e.clientWidth")
            assert not page.locator("#question-picker").evaluate("e => e.open")
            assert not page.locator("#cluster, #scope-note").count()
            assert page.locator("#claim-choice option").count() >= 3
            assert not page.locator("#claim").is_visible()
            for order in ["high", "low", "recent", "oldest"]:
                page.locator("#sort").select_option(order)
                values = page.evaluate("""order => Array.from(document.querySelectorAll('.paper'), card => {
                    const p = reportData.dashboard.papers.find(p => 'paper-' + p.id === card.id);
                    return order === 'high' || order === 'low' ? score(p) : Number(p.year);
                })""", order)
                assert values == sorted(values, reverse=order in ("high", "recent"))
            page.locator("#groups button").first.click()
            assert 0 < page.locator(".paper").count() < 8
            page.locator("#groups button[aria-pressed=true]").click()
            assert page.locator(".paper").count() == 8
            page.locator("#claim-choice").select_option(index=1)
            suggestion = page.locator("#claim-choice").input_value()
            assert suggestion and not page.locator("#claim").is_visible()
            page.locator("#analyse").click()
            page.wait_for_selector("#finding-status:has-text('Local analysis complete')")
            assert page.locator("#active-claim").inner_text() == suggestion
            assert not page.locator("#manual-review, #papers select, #zoom-in, #zoom-out, #zoom-reset").count()
            page.locator("#claim-choice").select_option("custom")
            assert not page.locator("#assessment").is_visible()
            page.locator("#claim").fill("Transformers improve translation accuracy.")
            page.locator("#analyse").click()
            page.wait_for_selector("#finding-status:has-text('Local analysis complete')")
            assert page.locator("#active-claim").inner_text() == "Transformers improve translation accuracy."
            points = page.locator("#scatter .point")
            assert points.count() == 3
            assert len(set(points.evaluate_all("points => points.map(p => p.style.left)"))) == 3
            assert page.locator("#scatter .axis span").count() == 3
            assert page.locator("#scatter .point.mixed").evaluate("e => e.style.left") == "50%"
            page.locator("#scatter .point").first.click()
            assert page.locator(".paper details[open]").count() == 1
            page.locator("#balance .mixed").click()
            assert page.locator(".paper").count() == 1
            page.locator("#clear-filter").click()
            page.locator("#scope").click()
            page.locator('[data-question=""]').click()
            assert page.locator(".paper").count() == 8
            assert page.locator("#scatter .point").count() == 3
            for width in (1280, 768, 390):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
        finally:
            browser.close()
            server.shutdown()
