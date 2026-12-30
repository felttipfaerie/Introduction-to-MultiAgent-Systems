import json
import pytest
import providers
from agents import Planner, Storage, Retriever, SAMPLE, TOPIC, identities


def sample(threshold=.4):
    return Planner().run(TOPIC, SAMPLE, True, threshold, None, [])


def test_gate(monkeypatch):
    monkeypatch.setattr(Retriever, "search", lambda *args: pytest.fail("Premature retrieval"))
    with pytest.raises(PermissionError):
        Planner().run(TOPIC, SAMPLE, False, .4, None, [])


def test_limits_ids_and_gaps():
    a, b = sample()["questions"]
    assert len(a["attempts"]) == 1 and len(a["matches"]) == 3
    assert len(b["attempts"]) == 3 and b["status"] == "Evidence gap"
    for q in (a, b):
        for msg in q["attempts"]:
            assert q["id"] == msg["id"]
            assert all(p["question_id"] == msg["id"] for p in msg["candidates"])


def test_duplicates():
    result = sample(.75)
    a = result["questions"][0]
    assert len(a["matches"]) == 2
    assert a["attempts"][1]["candidates"][0]["decision"] == "duplicate"
    assert len(sample(0)["papers"]) == 4
    assert identities(dict(title="A", arxiv_id="123v1")) & identities(dict(title="B", arxiv_id="123v2"))


def test_storage(tmp_path):
    report = sample()
    folder = Storage().save(report, tmp_path)
    assert json.loads((folder/"report.json").read_text(encoding="utf8")) == report
    md = (folder/"report.md").read_text(encoding="utf8")
    for p in report["papers"]:
        assert p["url"] in md and p["summary"] in md


class Fake:
    log = []
    def ask(self, instruction, data):
        return {"terms":["learning", str(len(data["previous"]))]} if "terms" in instruction else {"summary":"Summary"}


def test_backup_and_accumulation(monkeypatch):
    def fail(*args):
        raise RuntimeError()
    def backup(terms, log):
        return " ".join(terms), [dict(title="Paper "+terms[-1], abstract="Data", oa=True,
                                       url="https://example.org/"+terms[-1])]
    monkeypatch.setattr(providers, "arxiv", fail)
    monkeypatch.setattr(providers, "scholar", backup)
    monkeypatch.setattr(providers, "scores", lambda *args: [.4])
    def run():
        return Planner().run("Topic", ["Question"], True, .4, Fake(), [])["questions"][0]
    q = run()
    assert q["status"] == "Target met" and len(q["matches"]) == 3
    assert q["attempts"][0]["sources"][0]["failure"]
    monkeypatch.setattr(providers, "scholar", fail)
    assert run()["status"] == "Search incomplete"


def test_atom(monkeypatch):
    monkeypatch.setattr(providers, "request", lambda *args: b"""<feed xmlns="http://www.w3.org/2005/Atom">
    <entry><title>BERT</title><id>http://arxiv.org/abs/1810.04805v1</id><summary>Text</summary>
    <author><name>Test</name></author></entry></feed>""")
    _, rows = providers.arxiv(["BERT"], [])
    assert rows[0]["authors"] == ["Test"]
    assert rows[0]["url"].startswith("https://")

