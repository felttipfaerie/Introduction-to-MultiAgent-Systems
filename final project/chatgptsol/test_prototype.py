import json
from threading import Thread

import pytest

import app
import ranking
import screening
from agents import Plan, Planner
from providers import Providers, TOPIC, QUESTIONS
from sources import scholar


@pytest.fixture(autouse=True)
def isolate_rate_clocks(tmp_path, monkeypatch):
    monkeypatch.setattr("sources.RATE_DIR", tmp_path)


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
    monkeypatch.setattr(p, "screen", lambda *args: ([], "Test"))
    ranked = []

    def rank(q, rows):
        ranked.extend(rows)
        return [.8] * len(rows)

    monkeypatch.setattr(ranking, "rank", rank)
    criteria = (("attention | self attention | sparse attention | local attention | global attention",),)
    report = Planner(p, tmp_path).run(Plan(TOPIC, ("Attention?",), .4, 5, False, criteria))
    assert len(ranked) == 1
    q = report["questions"][0]
    assert sorted(calls) == ["Semantic Scholar"] * 3 + ["arXiv"] * 3
    assert len(q["ranked_ids"]) == 1 and q["gap"]
    assert all(r["decision"] == "Duplicate" for r in q["records"][1:])


def test_local_server_rejects_duplicate_listener():
    with app.LocalServer(("127.0.0.1", 0), app.Handler) as server:
        with pytest.raises(OSError):
            app.LocalServer(server.server_address, app.Handler)


def test_stop_after_three_eligible_papers(tmp_path, monkeypatch):
    provider = Providers(False)
    calls = []
    summaries = []

    def search(name, query, limit, log):
        calls.append(name)
        return [{"title": name, "url": f"https://arxiv.org/abs/{len(name)}", "year": 2024,
                 "abstract": "We examined the effect of screen time on sleep quality in children aged 3–4 years."}]

    def summarize(paper, log):
        summaries.append(paper["id"])
        return "Summary", "Test"

    provider.search = search
    provider.summarize = summarize
    provider.local_available = False
    provider.rephrase = lambda *args: pytest.fail("A qualifying result should not trigger another search.")
    monkeypatch.setattr(ranking, "rank", lambda question, rows: [.8] * len(rows))
    report = Planner(provider, tmp_path).run(Plan(SLEEP, (SLEEP,), .4, 10, False, (CRITERIA,)))
    assert sorted(calls) == sorted(provider.sources)
    assert len(report["questions"][0]["attempts"]) == 1
    assert len(summaries) == 3


def test_source_selection_and_duration(tmp_path, monkeypatch):
    from agents import Retriever
    data = {"topic": "Learning", "questions": ["Learning?"], "criteria": [["students", "coding", "feedback"]],
            "demo": False, "cutoff": 0.4, "limit": 10, "sources": ["arXiv", "OpenAlex"]}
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
    payload = {"results": [{"id": "https://openalex.org/W123", "title": "Learning",
                            "abstract_inverted_index": {"a": [0, 2], "b": [1]},
                            "doi": "https://doi.org/10.1/test", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/42/"},
                            "open_access": {"is_oa": True}}]}
    monkeypatch.setattr("sources.request", lambda url, **kwargs: json.dumps(payload).encode())
    from sources import openalex
    row = openalex("learning", 1)[0]
    assert row["abstract"] == "a b a" and row["doi"] == "10.1/test" and row["pmid"] == "42"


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
    payload = {"data": [{"externalIds": {"ArXiv": "1706.03762"}, "title": "Attention",
                         "isOpenAccess": True, "url": "https://www.semanticscholar.org/paper/abc"}]}
    monkeypatch.setattr("sources.request", lambda url, **kwargs: json.dumps(payload).encode())
    assert scholar("attention", 3)[0]["arxiv"] == "1706.03762"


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


def test_groq_waits_for_token_reset(monkeypatch):
    clock = [1000.0]
    calls = []
    monkeypatch.setattr("sources.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("sources.time.sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))

    def fetch(url, payload, headers=None, response_headers=None):
        calls.append(clock[0])
        response_headers.update({"x-ratelimit-remaining-tokens": "500", "x-ratelimit-reset-tokens": "12.5s"})
        return json.dumps({"choices": [{"message": {"content": '{"summary":["A result."]}'}}]}).encode()

    monkeypatch.setattr("sources.request", fetch)
    provider = Providers(False, "test-key")
    for _ in range(2):
        provider.summarize({"title": "Learning", "abstract": "A result."}, print)
    assert calls == pytest.approx([1000, 1012.5])


def test_groq_daily_quota_uses_fallback_without_repeated_calls(monkeypatch):
    from urllib.error import HTTPError
    calls = []

    def fetch(url, payload, headers=None, **kwargs):
        if headers:
            calls.append(url)
            raise HTTPError(url, 429, "Rate limited",
                            {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "2m59.56s"}, None)
        return json.dumps({"message": {"content": '{"summary":["Local summary."]}'}}).encode()

    monkeypatch.setattr("sources.request", fetch)
    provider = Providers(False, "test-key")
    for _ in range(2):
        assert provider.summarize({"title": "Learning", "abstract": "A result."}, print)[1] == "llama3.2"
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


def test_identical_screen_time_queries_reuse_success(monkeypatch, tmp_path):
    criteria = ("preschoolers under 5 | children under 5", "screen time use | digital media exposure",
                "early academic readiness | preschool readiness")
    provider = Providers(False, scholar_key="dummy-key")
    monkeypatch.setattr(provider, "rephrase", lambda *args: "Screen time and school readiness")
    requests = []

    def fetch(url, headers):
        requests.append(url)
        return b'{"data":[]}'

    monkeypatch.setattr("sources.request", fetch)
    plan = Plan("Screen time", ("School readiness?",), .4, 10, False, (criteria,), ("Semantic Scholar",))
    report = Planner(provider, tmp_path).run(plan)
    searches = [a["searches"][0] for a in report["questions"][0]["attempts"]]
    assert len(requests) == 1
    assert [s["status"] for s in searches] == ["ok", "reused", "reused"]
    assert all(s["reused_from"] == 1 for s in searches[1:])
    assert "dummy-key" not in json.dumps(report)
    md = (tmp_path / report["run_id"] / "report.md").read_text(encoding="utf-8")
    assert md.count("Reused attempt 1") == 2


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


def test_llm_fallback(monkeypatch):
    from urllib.error import HTTPError
    requests = []
    planned = [{"question": q, "criteria": ["transformers", "language models", "efficiency"]} for q in QUESTIONS]

    def request(url, payload, headers=None, **kwargs):
        requests.append((url, payload["model"]))
        if headers:
            raise HTTPError(url, 401, "Invalid key", {}, None)
        return json.dumps({"message": {"content": json.dumps({"questions": planned})}}).encode()

    monkeypatch.setattr("sources.request", request)
    log = []
    assert Providers(False, "test-key").plan(TOPIC, log.append) == planned
    assert [model for _, model in requests] == ["openai/gpt-oss-120b", "llama3.2"]
    assert "test-key" not in str(log)


def test_groq_daily_reset_and_unavailable_ollama(monkeypatch):
    from urllib.error import URLError

    calls = []

    def request(url, payload, headers=None, response_headers=None, **kwargs):
        calls.append(url)
        if headers:
            response_headers.update({"x-ratelimit-remaining-requests": "0",
                                     "x-ratelimit-reset-requests": "23h53m"})
            content = json.dumps({"summary": ["Last available request."]})
            return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        raise URLError(ConnectionRefusedError())

    monkeypatch.setattr("sources.request", request)
    monkeypatch.setattr("sources.time.monotonic", lambda: 1000)
    provider = Providers(False, "private-key")
    provider.summarize({"title": "Learning", "abstract": "A result."}, print)
    log = []
    with pytest.raises(RuntimeError) as error:
        Providers(False, "private-key").plan(TOPIC, log.append)
    message = str(error.value)
    assert "Daily request limit reached" in message and "local time" in message
    assert "Ollama" in message and "127.0.0.1:11434" in message
    assert "private-key" not in message and "Check your Groq key" not in message
    assert len(calls) == 2 and not any("retry in 4s" in entry for entry in log)


def test_provider_errors(monkeypatch):
    from urllib.error import HTTPError, URLError

    def request(url, payload, headers=None, **kwargs):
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
    def request(url, payload, headers=None, **kwargs):
        content = json.dumps({"summary": ["The authors compare two models."]})
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()

    monkeypatch.setattr("sources.request", request)
    result = Providers(False, "test-key").summarize({"title": "Models", "abstract": "Comparison"}, print)
    assert result == ("The authors compare two models.", "openai/gpt-oss-120b")


SLEEP = "What is the relationship between screen time duration and sleep quality in children under 5?"
CRITERIA = ("Children under 5", "Screen time", "sleep quality")


@pytest.mark.parametrize("source", ["arXiv", "Semantic Scholar", "OpenAlex"])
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
    monkeypatch.setattr("sources.request", lambda *args, **kwargs: json.dumps(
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
            selected = page.locator("#source-options input:checked")
            assert selected.evaluate_all("inputs => inputs.map(i => i.value)") == ["arXiv", "Semantic Scholar", "OpenAlex"]
            page.locator('#source-options [value="OpenAlex"]').uncheck()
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
            assert saved["sources"] == ["arXiv", "Semantic Scholar"]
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
