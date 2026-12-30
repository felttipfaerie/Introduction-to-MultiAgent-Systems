import io
import json
import os
from urllib.error import HTTPError

import pytest

import providers
from agents import Planner, Storage, plan


def reply(data):
    return json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}).encode()


@pytest.mark.parametrize("status,code", [(404, "model_not_found"), (400, "model_decommissioned")])
def test_model_replacement(monkeypatch, status, code):
    calls = []

    def send(request, timeout):
        payload = json.loads(request.data)
        assert request.full_url == "https://api.groq.com/openai/v1/chat/completions"
        assert payload["response_format"]["type"] == "json_object"
        calls.append(payload["model"])
        if len(calls) == 1:
            body = json.dumps({"error": {"code": code, "message": "private text"}}).encode()
            raise HTTPError(request.full_url, status, "Unavailable", {}, io.BytesIO(body))
        return io.BytesIO(reply({"questions": ["What is a transformer?"]}))

    monkeypatch.setattr(providers, "urlopen", send)
    monkeypatch.setattr(providers.time, "sleep", lambda _: None)
    log = []
    model = providers.LanguageModel("live", "private key", log)
    assert plan("Transformers", model)
    assert plan("Second", model)
    assert calls == ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "openai/gpt-oss-20b"]
    assert log[-1]["outcome"] == "succeeded" and code in log[-1]["reason"]
    assert "private" not in json.dumps(log)


@pytest.mark.parametrize("status", [401, 403, 429])
def test_no_second_hosted_model_on_access_error(monkeypatch, status):
    calls = []

    def request(service, url, log, *args):
        calls.append(service)
        if service == "Groq":
            log.append(dict(service=service, error=status))
            raise RuntimeError()
        return json.dumps({"message": {"content": '{"questions":["Local?"]}'}})

    monkeypatch.setattr(providers, "request", request)
    log = []
    assert plan("Example", providers.LanguageModel("live", "fake", log)) == ["Local?"]
    assert calls == ["Groq", "Ollama"]
    assert str(status) in log[-1]["reason"]


def test_audit_end_to_end(monkeypatch, tmp_path):
    def unavailable(service, url, log, *args):
        log.append(dict(service=service, error=404))
        raise RuntimeError()

    def primary(terms, log):
        if not hasattr(primary, "called"):
            primary.called = True
            return "sample", []
        log.append(dict(error=503))
        raise RuntimeError()

    def secondary(terms, log):
        if not hasattr(secondary, "called"):
            secondary.called = True
            return "sample", [dict(title="Paper", abstract="Finding. More.", oa=True,
                                   url="https://example.org/a")]
        log.append(dict(error=429))
        raise RuntimeError()

    monkeypatch.setattr(providers, "request", unavailable)
    monkeypatch.setattr(providers, "arxiv", primary)
    monkeypatch.setattr(providers, "scholar", secondary)
    monkeypatch.setattr(providers, "scores", lambda *args: [.8])
    log = []
    model = providers.LanguageModel("live", "private-key", log)
    report = Planner().run("Research", ["What is learning?"], True, .4, model, log)
    backup = report["backups"]
    assert all(e["question_id"] == "Q1" for e in backup)
    assert any(e["backup"] == "Question keywords" for e in backup)
    assert any(e["backup"] == "Abstract excerpt" and e["paper_id"] == "P1" and e["attempt"] == 1 for e in backup)
    assert any("Ollama" in e["backup"] and "20b" in e["reason"] and "404" in e["outcome"] for e in backup)
    searches = [e for e in backup if e["stage"] == "retrieval"]
    assert [e["attempt"] for e in searches] == [1, 2, 3]
    assert "0 records" in searches[0]["reason"] and "1 record" in searches[0]["outcome"]
    assert "503" in searches[1]["reason"] and "429" in searches[1]["outcome"]
    folder = Storage().save(report, tmp_path)
    assert json.loads((folder/"report.json").read_text(encoding="utf8"))["backups"] == backup
    md = (folder/"report.md").read_text(encoding="utf8")
    assert all(e["label"] in md and e["reason"] in md and e["outcome"] in md for e in backup)
    assert "private-key" not in json.dumps(report)


@pytest.mark.skipif(not os.getenv("GROQ_API_KEY") or os.getenv("FOLIO_LIVE_TEST") != "1",
                    reason="Set FOLIO_LIVE_TEST=1 and GROQ_API_KEY for network tests")
@pytest.mark.parametrize("model_id", providers.GROQ_MODELS)
def test_live_groq_contract(model_id, monkeypatch):
    log = []
    model = providers.LanguageModel("live", "", log)
    model.options = [model_id]
    # The contract check must never accept or contact a local fallback.
    original = providers.request

    def groq_only(service, *args, **kwargs):
        if service != "Groq":
            pytest.fail(f"{model_id} unavailable. Provider diagnostics: {log}", pytrace=False)
        return original(service, *args, **kwargs)

    monkeypatch.setattr(providers, "request", groq_only)
    try:
        questions = plan("Applications of machine learning in image classification", model)
    except Exception:
        pytest.fail(f"{model_id} failed. Check model access and quota. {log}", pytrace=False)
    assert questions and log[-1].get("provider") == "Groq" and log[-1]["model"] == model_id
