"""Repeatable, fixed-depth comparison of the live Retriever, without LLM calls."""
import argparse
import getpass
import json
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

import credentials
import ranking
import sources
from agents import Retriever, identifiers
from providers import Providers
from queries import comparison_query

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


def prompt_keys(*, only_missing=False):
    """Only collect credentials from a console that can hide input."""
    if not sys.stdin.isatty():
        raise SystemExit("Open Repeat comparison.cmd in a local terminal to enter keys privately.")
    values = {}
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        for service, (name, _) in credentials.SERVICES.items():
            field = service + "_key"
            if only_missing:
                state = credentials.status(service)
                if state["environment"] or state["saved"]:
                    print(f"{name}: using the configured key.")
                    continue
            try:
                value = getpass.getpass(f"{name} API key (hidden, press Enter to use a configured key or anonymous access): ").strip()
            except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
                raise SystemExit("Key entry cancelled. No searches were started.") from None
            if any(c.isspace() for c in value) or not value.isascii():
                raise SystemExit(f"Check the {name} key for spaces or non-ASCII characters. No searches were started.")
            values[field] = value
    return values


def check_keys(scholar_key="", openalex_key=""):
    """Test each supplied key once without logging URLs, response bodies or credentials."""
    providers = Providers(False, scholar_key=scholar_key, openalex_key=openalex_key)
    if providers.scholar_key and providers.scholar_key == providers.openalex_key:
        print("Both fields contain the same value. Copy a separate key from each service.")
        return False

    passed = True
    for name, key in (("Semantic Scholar", providers.scholar_key), ("OpenAlex", providers.openalex_key)):
        if not key:
            print(f"{name}: no key supplied. This check skipped the request.")
            passed = False
            continue
        try:
            providers.sources[name]("federated learning", 1)
        except sources.RateLimited as error:
            print(f"{name}: {error} This check could not verify the key.")
            passed = False
        except HTTPError as error:
            messages = {
                401: "Authentication failed. Recopy the key from this service.",
                403: "Access denied. Check the key and account permissions.",
                429: "Rate limited. This response does not verify the key. Wait before trying again.",
            }
            detail = messages.get(error.code, "The service did not accept the request.")
            if error.code == 429:
                wait = sources.retry_after(error.headers)
                if wait:
                    detail += f" The service requested a wait of {wait}s."
                elif name == "Semantic Scholar":
                    detail += " No retry time supplied. The app allows at least 15s for Semantic Scholar."
            print(f"{name}: HTTP {error.code}. {detail}")
            passed = False
        except (OSError, ValueError, KeyError, TypeError):
            print(f"{name}: could not verify the key. Check your connection and try again later.")
            passed = False
        else:
            print(f"{name}: search succeeded with a key supplied (HTTP 200).")
    return passed


def collect(scholar_key="", openalex_key=""):
    """Keep the request clock separate from app pacing, parsing and recovery waits."""
    providers = Providers(False, scholar_key=scholar_key, openalex_key=openalex_key)
    retriever = Retriever(providers)
    run = {"started": datetime.now(timezone.utc).isoformat(), "limit": LIMIT, "cutoff": CUTOFF,
           "sources": list(providers.sources), "questions": [],
           "keys_used": {"Semantic Scholar": bool(providers.scholar_key), "OpenAlex": bool(providers.openalex_key)}}
    for name, supplied in run["keys_used"].items():
        print(f"{name}: {'key supplied' if supplied else 'anonymous'}", flush=True)
    request = sources.request
    hosts = {"export.arxiv.org": "arXiv", "api.semanticscholar.org": "Semantic Scholar",
             "api.openalex.org": "OpenAlex"}
    calls = {}

    def measured(url, *args, **kwargs):
        started = perf_counter()
        call = {"http": 200}
        try:
            response = request(url, *args, **kwargs)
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
            calls[hosts[urlsplit(url).hostname]].append(call)

    with patch.object(sources, "request", measured):
        for number, (wording, concepts) in enumerate(QUESTIONS, 1):
            attempt = {"number": 1, "wording": wording, "searches": []}
            question = {"id": f"Q{number}", "question": wording, "criteria": list(concepts),
                        "records": [], "searches": attempt["searches"]}
            run["questions"].append(question)

            calls = {name: [] for name in providers.sources}

            def log(agent, action, message):
                if action in ("tell", "failure"):
                    print(question["id"], message, flush=True)

            started = perf_counter()
            queries = {name: comparison_query(name, concepts) for name in providers.sources}
            retriever.search(question, attempt, LIMIT, log, queries=queries)
            question["retrieval_seconds"] = round(perf_counter() - started, 3)
            for search in attempt["searches"]:
                search["http_calls"] = calls[search["source"]]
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
    parser = argparse.ArgumentParser(description="Repeat five practice questions across three sources.")
    parser.add_argument("--prompt-keys", action="store_true", help="Enter search keys privately for this run.")
    parser.add_argument("--prompt-missing", action="store_true", help="Ask only for keys that are not configured.")
    parser.add_argument("--check-keys", action="store_true", help="Test each supplied search key once without running the comparison.")
    args = parser.parse_args()
    try:
        keys = {}
        if args.prompt_keys or args.prompt_missing or args.check_keys:
            keys = prompt_keys(only_missing=not args.prompt_keys)
        if args.check_keys:
            sys.exit(0 if check_keys(**keys) else 1)
        run = collect(**keys)
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
    run["summary"] = summarize(run)
    output = Path(__file__).with_name("reports") / ("source-comparison-" + run["started"][:19].replace(":", "-"))
    output.mkdir(parents=True)
    (output / "data.json").write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    print(output, flush=True)
    print(f'{run["summary"]["total_records"]} records, {run["summary"]["unique"]} distinct papers')
    for name, source in run["summary"]["by_source"].items():
        print(f'{name}: {source["successes"]}/{len(QUESTIONS)} completed, {source["unique"]} distinct, '
              f'{source["http_429"]} HTTP 429 responses, {source["total_seconds"]:.2f}s total')
