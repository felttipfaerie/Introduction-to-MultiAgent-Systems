"""Run two independent model evaluations on one approved set of search results."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from uuid import uuid4

from agents import Plan, Processor, Retriever, identifiers
from providers import GROQ_MODEL, LOCAL_MODEL, Providers
import sources


LABELS = {GROQ_MODEL: "Groq / GPT-OSS 120B", LOCAL_MODEL: "Ollama / Llama 3.2 3B"}


def local_model():
    """Check availability before spending search or Groq quota."""
    try:
        models = json.loads(sources.request("http://127.0.0.1:11434/api/tags"))["models"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RuntimeError("Start Ollama before comparing models. Its local service is unavailable.") from error
    if not isinstance(models, list):
        raise RuntimeError("Ollama returned an unreadable model list.")
    for model in models:
        if model.get("name") in ("llama3.2:latest", "llama3.2"):
            size = model.get("details", {}).get("parameter_size", "")
            if size.startswith("3"):
                return model.get("digest")
    raise RuntimeError("Install the default 3B model with ollama pull llama3.2, then retry.")


def evaluate(processor, question, papers, cutoff, stage, ready, log):
    """Each worker owns its result dictionaries. Only the inputs are shared."""
    model = processor.providers.only_model
    stats = question["models"][model]
    ready.wait()
    start = perf_counter()
    timing = {"stage": stage, "started": datetime.now(timezone.utc).isoformat(),
              "papers": [p["id"] for p in papers]}
    stats.setdefault("batches", []).append(timing)
    try:
        for paper in papers:
            result = paper["results"][model]
            if stage == "screen":
                row = paper.copy()
                processor.evaluate(question, row, cutoff, log)
                result.update(decision=row["decision"], checks=row["checks"], method=row["screening_method"])
                if row["decision"] == "Included":
                    stats["included"].append(paper["id"])
            else:
                log("Processor", "request", "Summarising " + paper["title"])
                result["summary"], result["summary_model"] = processor.providers.summarize(
                    paper, lambda message: log("Processor", "inform", message))
    except RuntimeError as error:
        stats["error"] = str(error)
        log("Processor", "failure", str(error))
    finally:
        timing["seconds"] = perf_counter() - start
        stats[stage + "_seconds"] += timing["seconds"]


def measures(questions):
    """Count question-paper pairs and separately deduplicate titles across questions."""
    models = list(LABELS)
    totals = {model: {"screen_seconds": 0, "summary_seconds": 0, "included": 0, "review": 0,
                      "screened": 0, "summaries": 0, "unverified_quotes": 0, "distinct": 0}
              for model in models}
    seen = {model: set() for model in models}
    result = {"models": totals, "retrieved": 0, "candidates": 0, "paired": 0, "agreed": 0,
              "both": 0, "shared_exclusions": 0, "search_seconds": 0, "ranking_seconds": 0, "failures": []}
    for question in questions:
        result["retrieved"] += len(question["records"])
        for field in ("search_seconds", "ranking_seconds"):
            result[field] += question[field]
        for model, stats in question["models"].items():
            for field in ("screen_seconds", "summary_seconds"):
                totals[model][field] += stats[field]
            if "error" in stats:
                result["failures"].append(f'{question["id"]} · {LABELS[model]} · {stats["error"]}')
        for attempt in question["attempts"]:
            for call in attempt["searches"]:
                if "error" in call:
                    result["failures"].append(f'{question["id"]} · {call["source"]} · {call["error"]}')
        for paper in question["records"]:
            if "results" not in paper:
                continue
            result["candidates"] += 1
            decisions = []
            for model, outcome in paper["results"].items():
                counts = totals[model]
                decision = outcome.get("decision")
                decisions.append(decision)
                counts["screened"] += outcome.get("method") == model
                counts["summaries"] += "summary" in outcome
                counts["review"] += decision == "Needs review"
                counts["unverified_quotes"] += sum(
                    check["reason"] == "No verifiable abstract quotation." for check in outcome.get("checks", []))
                if decision == "Included":
                    counts["included"] += 1
                    keys = identifiers(paper)
                    if not keys.intersection(seen[model]):
                        counts["distinct"] += 1
                    seen[model].update(keys)
            if all(outcome.get("method") == "Local checks" for outcome in paper["results"].values()):
                result["shared_exclusions"] += 1
            elif all(paper["results"][model].get("method") == model for model in models):
                result["paired"] += 1
                result["agreed"] += decisions[0] == decisions[1]
                result["both"] += decisions.count("Included") == 2
    return result


def compare(plan, providers, output, progress=lambda message: None):
    if (not isinstance(plan, Plan) or plan.demo or not plan.questions
            or len(plan.criteria) != len(plan.questions) or any(len(c) != 3 for c in plan.criteria)):
        raise ValueError("Approve a live plan with criteria before comparing models.")
    if not providers.key:
        raise ValueError("Enter your Groq key before comparing models.")
    progress("Checking the local Llama 3.2 3B model")
    digest = local_model()
    if plan.sources:
        providers.sources = {name: providers.sources[name] for name in plan.sources}
    retriever = Retriever(providers)
    preparation = Processor(providers)
    workers = {model: Processor(Providers(False, providers.key if model == GROQ_MODEL else "",
                                         only_model=model)) for model in LABELS}
    report = {"run_id": uuid4().hex[:12], "started": datetime.now(timezone.utc).isoformat(),
              "topic": plan.topic, "cutoff": plan.cutoff, "limit": plan.limit,
              "sources": list(providers.sources), "labels": LABELS, "ollama_digest": digest,
              "questions": [], "messages": []}
    started = perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for index, wording in enumerate(plan.questions):
            qid = f"Q{index + 1}"
            question = {"id": qid, "approved": wording, "criteria": list(plan.criteria[index]),
                        "attempts": [], "records": [], "search_seconds": 0, "ranking_seconds": 0,
                        "models": {model: {"included": [], "screen_seconds": 0, "summary_seconds": 0}
                                   for model in LABELS}}
            report["questions"].append(question)

            def log(agent, action, detail, model=None):
                message = {"question_id": qid, "sender": agent, "receiver": "Planner",
                           "performative": action, "time": datetime.now(timezone.utc).isoformat(),
                           "detail": (LABELS[model] + " · " if model else "") + detail}
                report["messages"].append(message)
                progress(message)

            def paired(stage, papers):
                if not papers:
                    return
                barrier = Barrier(2)
                jobs = [pool.submit(evaluate, worker, question, papers, plan.cutoff, stage, barrier,
                                    lambda *args, model=model: log(*args, model=model))
                        for model, worker in workers.items()]
                for job in jobs:
                    job.result()

            log("Planner", "request", "Approved · " + wording)
            for number in range(1, 4):
                # The same approved concepts drive both arms, including any expansion.
                attempt = {"number": number, "wording": wording, "searches": []}
                question["attempts"].append(attempt)
                start = perf_counter()
                retriever.search(question, attempt, plan.limit, log)
                question["search_seconds"] += perf_counter() - start
                start = perf_counter()
                candidates, fresh = preparation.prepare(question)
                question["ranking_seconds"] += perf_counter() - start
                for paper in fresh:
                    paper["results"] = {model: {} for model in LABELS}
                paired("screen", fresh)
                stats = question["models"].values()
                if any("error" in s for s in stats) or all(len(s["included"]) >= 3 for s in stats):
                    break
            # Summarise the union so the same papers can be read side by side.
            selected = sorted((p for p in candidates if any(r.get("decision") == "Included"
                               for r in p["results"].values())), key=lambda p: p["score"], reverse=True)
            failed = any("error" in result for result in question["models"].values())
            if not failed:
                paired("summary", selected)
            question["selected"] = [paper["id"] for paper in selected]
            if any("error" in result for result in question["models"].values()):
                break

    report["wall_seconds"] = perf_counter() - started
    report["planned_questions"] = len(plan.questions)
    report["metrics"] = measures(report["questions"])
    report["incomplete"] = bool(report["metrics"]["failures"])
    progress("Verifying the comparison PDF and JSON")
    save(report, output)
    return report


def save(report, output):
    from benchmark_pdf import write_pdf
    from pypdf import PdfReader

    root = Path(output)
    root.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=root) as temp:
        folder = Path(temp)
        data = folder / "comparison.json"
        pdf = folder / "comparison.pdf"
        data.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        write_pdf(report, pdf)
        if json.loads(data.read_text(encoding="utf-8")) != report:
            raise ValueError("Comparison JSON verification failed.")
        with pdf.open("rb") as stream:
            pages = PdfReader(stream).pages
            if not pages or report["run_id"] not in pages[0].extract_text():
                raise ValueError("Comparison PDF verification failed.")
        folder.rename(root / report["run_id"])
