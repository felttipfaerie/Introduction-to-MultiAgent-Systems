"""Sequential agent handovers and the evidence retained for each approved question."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

import ranking
from dashboard import catalogue, exclusion, group_records
from queries import question_query
from sources import RateLimited
from storage import Storage


@dataclass(frozen=True)
class Plan:
    topic: str
    questions: tuple
    limit: int
    demo: bool
    sources: tuple = ()


class Retriever:
    def __init__(self, providers):
        self.providers = providers

    def search(self, question, attempt, limit, log, *, queries=None):
        calls = attempt["searches"]
        for name in self.providers.sources:
            query = queries[name] if queries is not None else question_query(name, attempt["wording"])
            calls.append({"source": name, "query": query, "status": "ok", "count": 0, "notices": []})

        def fetch(call):
            name = call["source"]
            log("Retriever", "ask", f'{name} · {call["query"]}')

            def inform(message):
                call["notices"].append(message)
                log("Retriever", "inform", f"{name} · {message}")

            started = perf_counter()
            try:
                rows = self.providers.search(name, call["query"], limit, inform)
            except RuntimeError as error:
                status = "deferred" if isinstance(error, RateLimited) else "error"
                call.update(status=status, error=str(error))
                call["notices"].append(str(error))
                log("Retriever", "failure", f"{name} · {error}")
                return []
            finally:
                call["elapsed_seconds"] = round(perf_counter() - started, 3)
            call["count"] = len(rows)
            log("Retriever", "tell", f"{name} returned {len(rows)} records")
            return rows

        # Only the independent requests overlap. Preserve source precedence for deduplication.
        if len(calls) == 1:
            batches = [fetch(calls[0])]
        else:
            with ThreadPoolExecutor(max_workers=len(calls)) as pool:
                batches = list(pool.map(fetch, calls))
        for call, rows in zip(calls, batches, strict=True):
            for row in rows:
                row.update(source=call["source"], question_id=question["id"], attempt=attempt["number"])
                question["records"].append(row)


class Processor:
    def __init__(self, providers):
        self.providers = providers

    def rank(self, question, log):
        for number, row in enumerate(question["records"], 1):
            row["id"] = f'{question["id"]}-P{number}'
            row["title"] = " ".join((row.get("title") or "").split())
            row["abstract"] = " ".join((row.get("abstract") or "").split())
            row["score"] = None
            row["decision"] = exclusion(row) or "Included"

        candidates = []
        for group in group_records(question["records"]):
            valid = [row for row in group if row["decision"] == "Included"]
            if not valid:
                continue
            candidates.append(valid[0])
            for duplicate in valid[1:]:
                duplicate.update(decision="Duplicate", duplicate_of=valid[0]["id"])

        scores = ranking.rank(question["approved"], candidates)
        for row, score in zip(candidates, scores, strict=True):
            row["score"] = score
            log("Processor", "tell", f'{row["id"]} · {score:.3f}')
        originals = {row["id"]: row for row in candidates}
        for row in question["records"]:
            if row.get("duplicate_of"):
                row["score"] = originals[row["duplicate_of"]]["score"]
        papers = sorted(candidates, key=lambda row: row["score"], reverse=True)
        log("Processor", "tell", f"{len(papers)} distinct papers ranked")
        return papers

    def summarize(self, paper, question, log):
        log("Processor", "request", "Summarising " + paper["title"])
        paper["summary"], paper["method"] = self.providers.summarize(
            paper, lambda msg: log("Processor", "inform", msg), question=question)


class Planner:
    def __init__(self, providers, output):
        self.providers = providers
        self.retriever = Retriever(providers)
        self.processor = Processor(providers)
        self.storage = Storage(output)

    def run(self, plan, progress=lambda message: None):
        if not isinstance(plan, Plan) or not plan.questions:
            raise ValueError("Approve a plan first.")
        if plan.sources:
            self.providers.sources = {name: self.providers.sources[name] for name in plan.sources}
        report = {"sources": list(self.providers.sources), "run_id": uuid4().hex[:12], "approved_at": datetime.now(timezone.utc).isoformat(),
                  "topic": plan.topic, "demo": plan.demo, "cutoff": None, "limit": plan.limit,
                  "ranking": "all-MiniLM-L6-v2 · cosine similarity · approved question vs title and abstract",
                  "questions": [], "messages": []}
        for index, wording in enumerate(plan.questions, 1):
            qid = f"Q{index}"

            def log(agent, action, detail, receiver="Planner"):
                event = {"question_id": qid, "sender": agent, "receiver": receiver, "performative": action,
                         "detail": detail, "time": datetime.now(timezone.utc).isoformat()}
                report["messages"].append(event)
                progress(event)

            question = {"id": qid, "approved": wording, "attempts": [], "records": []}
            report["questions"].append(question)
            log("Planner", "request", "Approved · " + wording, "Retriever")
            attempt = {"number": 1, "wording": wording, "searches": []}
            question["attempts"].append(attempt)
            self.retriever.search(question, attempt, plan.limit, log)
            log("Retriever", "tell", "Records ready for ranking", "Processor")
            papers = self.processor.rank(question, log)
            attempt["included_total"] = len(papers)
            question["ranked_ids"] = [p["id"] for p in papers]
        report["dashboard"] = catalogue(report)
        rows = {r["id"]: r for q in report["questions"] for r in q["records"]}
        wording_by_id = {q["id"]: q["approved"] for q in report["questions"]}
        for paper in report["dashboard"]["papers"]:
            row = rows[paper["id"]]
            qid = row["question_id"]
            self.processor.summarize(row, wording_by_id[qid], log)
        log("Planner", "request", "Prepare verified report", "Storage")
        self.storage.save(report)
        return report
