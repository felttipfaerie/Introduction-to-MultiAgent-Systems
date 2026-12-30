"""Sequential agent handovers and the evidence retained for each approved question."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import ranking
import screening
from sources import RateLimited
from storage import Storage


@dataclass(frozen=True)
class Plan:
    topic: str
    questions: tuple
    cutoff: float
    limit: int
    demo: bool
    criteria: tuple = ()
    sources: tuple = ()


class Retriever:
    def __init__(self, providers):
        self.providers = providers

    def search(self, question, attempt, limit, log):
        calls = attempt["searches"]
        for name in self.providers.sources:
            query = screening.query_for(name, question.get("criteria") or (attempt["wording"],),
                                        attempt["number"], attempt["wording"])
            calls.append({"source": name, "query": query, "status": "ok", "count": 0, "notices": []})

        def fetch(call):
            name = call["source"]
            log("Retriever", "ask", f'{name} · {call["query"]}')

            def inform(message):
                call["notices"].append(message)
                log("Retriever", "inform", f"{name} · {message}")

            # A rephrased question can still produce the same provider query.
            # Reuse its successful result, including an empty page, only within this question.
            for previous in question.get("attempts", []) if name != "arXiv sample" else ():
                if previous is attempt:
                    break
                for earlier in previous["searches"]:
                    if (earlier["source"] == name and earlier["query"] == call["query"]
                            and earlier["status"] == "ok"):
                        number = previous["number"]
                        call.update(status="reused", reused_from=number, count=earlier["count"],
                                    elapsed_seconds=0)
                        inform(f"Reused attempt {number} ({earlier['count']} records). No new request.")
                        return []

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

def identifiers(row):
    title = re.sub(r"\W+", "", (row.get("title") or "").casefold())
    keys = {"url:" + row["url"]}
    if title:
        keys.add("title:" + title)
    doi = (row.get("doi") or "").lower().strip().removeprefix("https://doi.org/")
    if doi:
        keys.add("doi:" + doi)
    if row.get("pmid"):
        keys.add("pmid:" + str(row["pmid"]))
    arxiv_id = row.get("arxiv")
    if not arxiv_id and doi.startswith("10.48550/arxiv."):
        arxiv_id = doi.removeprefix("10.48550/arxiv.")
    if arxiv_id:
        keys.add("arxiv:" + re.sub(r"v\d+$", "", arxiv_id.lower()))
    return keys


class Processor:
    def __init__(self, providers):
        self.providers = providers

    def prepare(self, question):
        seen = {}
        candidates = []
        for number, row in enumerate(question["records"], 1):
            row["id"] = f'{question["id"]}-P{number}'
            row["title"] = " ".join((row.get("title") or "").split())
            row["abstract"] = " ".join((row.get("abstract") or "").split())
            row.setdefault("score", None)
            url = urlsplit(row.get("url") or "")
            if url.scheme != "https" or url.hostname not in (
                "arxiv.org", "www.semanticscholar.org", "semanticscholar.org",
                "openalex.org"
            ):
                row["decision"] = "Invalid source link"
            elif row.get("open_access") is False:
                row["decision"] = "Access restricted"
            elif not row["title"] or not row["abstract"]:
                row["decision"] = "Missing title or abstract"
            else:
                keys = identifiers(row)
                original = next((seen[k] for k in sorted(keys) if k in seen), None)
                if original:
                    row.update(decision="Duplicate", duplicate_of=original["id"], score=original["score"])
                    continue
                for key in keys:
                    seen[key] = row
                candidates.append(row)

        # The approved question and earlier records are unchanged on a rephrase.
        fresh = [row for row in candidates if row["score"] is None]
        if fresh:
            scores = ranking.rank(question["approved"], fresh)
            for row, score in zip(fresh, scores, strict=True):
                row["score"] = score
        originals = {row["id"]: row for row in candidates}
        for row in question["records"]:
            if row.get("duplicate_of"):
                row["score"] = originals[row["duplicate_of"]]["score"]
        return candidates, fresh

    def evaluate(self, question, row, cutoff, log):
        criteria = question["criteria"]
        if criteria:
            log("Processor", "request", "Checking eligibility · " + row["title"])
            row["checks"], row["screening_method"] = self.providers.screen(
                row, criteria, lambda msg: log("Processor", "inform", msg), question["approved"])
        statuses = {c["status"] for c in row.get("checks", [])}
        if screening.EXCLUDED in statuses:
            row["decision"] = "Excluded by criteria"
        elif screening.UNCLEAR in statuses:
            row["decision"] = "Needs review"
        else:
            row["decision"] = "Included" if row["score"] >= cutoff else "Below cutoff"
        log("Processor", "tell", f'{row["id"]} · {row["decision"]} · {row["score"]:.3f}')

    def filter(self, question, cutoff, log):
        candidates, fresh = self.prepare(question)
        for row in fresh:
            self.evaluate(question, row, cutoff, log)
        papers = sorted((r for r in candidates if r["decision"] == "Included"),
                        key=lambda r: r["score"], reverse=True)
        log("Processor", "tell", f"{len(papers)} distinct papers meet the search requirements")
        return papers

    def summarize(self, papers, log):
        for paper in papers:
            log("Processor", "request", "Summarising " + paper["title"])
            paper["summary"], paper["method"] = self.providers.summarize(
                paper, lambda msg: log("Processor", "inform", msg))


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
                  "topic": plan.topic, "demo": plan.demo, "cutoff": plan.cutoff, "limit": plan.limit,
                  "ranking": "all-MiniLM-L6-v2 · cosine similarity · approved question vs title and abstract",
                  "questions": [], "messages": []}
        for index, wording in enumerate(plan.questions, 1):
            qid = f"Q{index}"

            def log(agent, action, detail, receiver="Planner"):
                event = {"question_id": qid, "sender": agent, "receiver": receiver, "performative": action,
                         "detail": detail, "time": datetime.now(timezone.utc).isoformat()}
                report["messages"].append(event)
                progress(event)

            criteria = plan.criteria[index - 1] if plan.criteria else (() if plan.demo else screening.suggestions(wording))
            question = {"id": qid, "approved": wording, "criteria": list(criteria), "attempts": [], "records": []}
            report["questions"].append(question)
            log("Planner", "request", "Approved · " + wording, "Retriever")
            for number in range(1, 4):
                if number > 1:
                    try:
                        wording = self.providers.rephrase(question["approved"],
                            [a["wording"] for a in question["attempts"]],
                            lambda msg: log("Planner", "inform", msg))
                    except RuntimeError as error:
                        log("Planner", "failure", str(error))
                        if not criteria:
                            break
                        wording = " AND ".join(" OR ".join(screening.terms(c)[:number * 2]) for c in criteria)
                        log("Planner", "inform", "Using approved search alternatives without the LLM.")
                    log("Planner", "request", "Rephrased · " + wording, "Retriever")
                attempt = {"number": number, "wording": wording, "searches": []}
                question["attempts"].append(attempt)
                self.retriever.search(question, attempt, plan.limit, log)
                log("Retriever", "tell", "Records ready for screening", "Processor")
                papers = self.processor.filter(question, plan.cutoff, log)
                attempt["included_total"] = len(papers)
                if len(papers) >= 3:
                    break
            question["gap"] = len(papers) < 3
            if question["gap"]:
                log("Planner", "inform", "Evidence gap in this search")
            self.processor.summarize(papers, log)
            question["ranked_ids"] = [p["id"] for p in papers]
            log("Planner", "request", "Prepare verified report", "Storage")
        self.storage.save(report)
        return report
