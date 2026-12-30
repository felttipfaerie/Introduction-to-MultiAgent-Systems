"""Repeatable, fixed-depth comparison of the live Retriever, without LLM calls."""
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch
from urllib.error import HTTPError

import ranking
import sources
from agents import Retriever, identifiers
from providers import Providers

QUESTIONS = (
    ("How does retrieval-augmented generation affect factual accuracy in large language models?",
     ("large language models | LLMs", "retrieval-augmented generation | retrieval augmented generation",
      "factual accuracy | hallucinations")),
    ("How well do graph neural networks detect software vulnerabilities in source code?",
     ("source code | software", "graph neural network | graph neural networks",
      "vulnerability detection | software vulnerabilities")),
    ("How does federated learning affect classification accuracy in medical imaging?",
     ("medical imaging | medical images", "federated learning", "classification accuracy | diagnostic accuracy")),
    ("How does quantization change inference latency in large language models?",
     ("large language models | LLMs", "quantization | quantisation", "inference latency | inference speed")),
    ("How does block-based programming affect computational thinking in novice coders?",
     ("introductory programming | coding", "block-based programming | Scratch",
      "computational thinking | problem solving")),
)
LIMIT = 10
CUTOFF = 0.40


def collect():
    """Keep the request clock separate from app pacing, parsing and recovery waits."""
    providers = Providers(False)
    retriever = Retriever(providers)
    run = {"started": datetime.now(timezone.utc).isoformat(), "limit": LIMIT, "cutoff": CUTOFF,
           "sources": list(providers.sources), "questions": [],
           "keys_used": {"Semantic Scholar": bool(providers.scholar_key), "OpenAlex": bool(providers.openalex_key)}}
    request = sources.request
    calls = []

    def measured(*args, **kwargs):
        started = perf_counter()
        call = {"http": 200}
        try:
            response = request(*args, **kwargs)
            call["bytes"] = len(response)
            return response
        except HTTPError as exc:
            call["http"] = exc.code
            raise
        except OSError:
            call["http"] = None
            raise
        finally:
            call["seconds"] = round(perf_counter() - started, 4)
            calls.append(call)

    with patch.object(sources, "request", measured):
        for number, (wording, concepts) in enumerate(QUESTIONS, 1):
            attempt = {"number": 1, "wording": wording, "searches": []}
            question = {"id": f"Q{number}", "question": wording, "criteria": list(concepts),
                        "records": [], "searches": attempt["searches"]}
            run["questions"].append(question)

            def log(agent, action, message):
                if action == "ask":
                    calls.clear()
                    attempt["searches"][-1]["http_calls"] = []
                    attempt["searches"][-1]["notices"] = []
                current = attempt["searches"][-1]
                current["http_calls"] = calls.copy()
                if action in ("failure", "inform"):
                    current["notices"].append(message)
                if action in ("tell", "failure"):
                    print(question["id"], message, flush=True)

            retriever.search(question, attempt, LIMIT, log)
            records = question["records"]
            usable = [p for p in records if p.get("title") and p.get("abstract") and p.get("open_access") is not False]
            for p in usable:
                p["title"] = " ".join(p["title"].split())
                p["abstract"] = " ".join(p["abstract"].split())
            for p, score in zip(usable, ranking.rank(wording, usable), strict=True):
                p["score"] = round(score, 6)
            for paper in records:
                paper["has_abstract"] = bool(paper.pop("abstract", ""))
                paper.pop("authors", None)
                paper.pop("fields", None)
            print(question["id"], "received", len(records), "records", flush=True)
    run["finished"] = datetime.now(timezone.utc).isoformat()
    return run


def clusters(records):
    """Match identifiers transitively even when one provider bridges two other records."""
    groups = []
    for row in records:
        keys = identifiers(row)
        matches = [group for group in groups if group["keys"] & keys]
        merged = {"keys": keys, "records": [row]}
        for group in matches:
            merged["keys"].update(group["keys"])
            merged["records"].extend(group["records"])
            groups.remove(group)
        groups.append(merged)
    return [group["records"] for group in groups]


def stats(groups, name, cutoff):
    present = [group for group in groups if any(p["source"] == name for p in group)]
    exclusive = sum(all(p["source"] == name for p in group) for group in present)
    scored = [p for group in present for p in group if p["source"] == name and "score" in p]
    above = sum(any(p["source"] == name and p.get("score", -1) >= cutoff for p in group) for group in present)
    return {"unique": len(present), "exclusive": exclusive, "above_cutoff": above,
            "abstracts": len(scored), "median_score": median(p["score"] for p in scored) if scored else None}


def summarize(run):
    records = [p for q in run["questions"] for p in q["records"]]
    groups = clusters(records)
    result = {"total_records": len(records), "unique": len(groups), "by_source": {}, "questions": []}
    for q in run["questions"]:
        local = clusters(q["records"])
        result["questions"].append({"id": q["id"], "unique": len(local),
            "by_source": {name: stats(local, name, run["cutoff"]) for name in run["sources"]}})
    for name in run["sources"]:
        searches = [s for q in run["questions"] for s in q["searches"] if s["source"] == name]
        success = [s for s in searches if s["status"] == "ok"]
        durations = [s["elapsed_seconds"] for s in success]
        calls = [c for s in searches for c in s["http_calls"]]
        elapsed = sum(s["elapsed_seconds"] for s in searches)
        network = sum(c["seconds"] for c in calls)
        result["by_source"][name] = {
            **stats(groups, name, run["cutoff"]), "records": sum(s["count"] for s in searches),
            "successes": len(success), "empty": sum(not s["count"] for s in success),
            "failed": len(searches) - len(success), "requests": len(calls),
            "http_429": sum(c["http"] == 429 for c in calls),
            "median_seconds": median(durations) if durations else None,
            "total_seconds": round(elapsed, 3), "request_seconds": round(network, 3),
            "overhead_seconds": round(max(0, elapsed - network), 3),
        }
    return result


if __name__ == "__main__":
    run = collect()
    run["summary"] = summarize(run)
    output = Path(__file__).with_name("reports") / ("source-comparison-" + run["started"][:19].replace(":", "-"))
    output.mkdir(parents=True)
    (output / "data.json").write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    print(output, flush=True)
    print(json.dumps(run["summary"]["by_source"], indent=2))
