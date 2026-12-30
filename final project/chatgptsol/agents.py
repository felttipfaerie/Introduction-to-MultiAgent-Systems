"""Sequential agent handovers and the evidence retained for each approved question."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
from uuid import uuid4

import ranking
from sources import RateLimited
from storage import Storage


@dataclass(frozen=True)
class Plan:
    topic: str
    questions: tuple
    cutoff: float
    limit: int
    demo: bool


def keywords(question):
    words = re.findall(r"[a-zA-Z0-9]+", question.lower())
    skip = set("how what which where when why are does do can is the of a an for to and in with on by".split())
    return list(dict.fromkeys(w for w in words if w not in skip))[:10] or words[:1]


class Retriever:
    def __init__(self, providers):
        self.providers = providers

    def search(self, question, attempt, limit, log):
        terms = keywords(attempt["wording"])
        for name in self.providers.sources:
            query = " ".join(terms)
            if name == "arXiv":
                query = " OR ".join("all:" + word for word in terms)
            if self.providers.demo:
                query = "Fixed sample"
            call = {"source": name, "query": query, "status": "ok", "count": 0}
            attempt["searches"].append(call)
            log("Retriever", "ask", f"{name} · {query}")
            try:
                rows = self.providers.search(name, query, limit,
                                             lambda msg: log("Retriever", "inform", msg))
            except RuntimeError as error:
                status = "deferred" if isinstance(error, RateLimited) else "error"
                call.update(status=status, error=str(error))
                log("Retriever", "failure", f"{name} · {error}")
                continue
            call["count"] = len(rows)
            for row in rows:
                row.update(source=name, question_id=question["id"], attempt=attempt["number"])
                question["records"].append(row)
            log("Retriever", "tell", f"{name} returned {len(rows)} records")


def identifiers(row):
    title = re.sub(r"\W+", "", row["title"].casefold())
    keys = {"title:" + title, "url:" + row["url"]}
    if row.get("doi"):
        keys.add("doi:" + row["doi"].lower().strip())
    if row.get("arxiv"):
        keys.add("arxiv:" + re.sub(r"v\d+$", "", row["arxiv"]))
    return keys


class Processor:
    def __init__(self, providers):
        self.providers = providers

    def filter(self, question, cutoff, log):
        seen = {}
        candidates = []
        for number, row in enumerate(question["records"], 1):
            row["id"] = f'{question["id"]}-P{number}'
            row["title"] = " ".join((row.get("title") or "").split())
            row["abstract"] = " ".join((row.get("abstract") or "").split())
            row["score"] = None
            url = urlsplit(row.get("url") or "")
            if url.scheme != "https" or url.hostname not in ("arxiv.org", "www.semanticscholar.org", "semanticscholar.org"):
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

        if candidates:
            scores = ranking.rank(question["approved"], candidates)
            for row, score in zip(candidates, scores, strict=True):
                row.update(score=score, decision="Included" if score >= cutoff else "Below cutoff")
        originals = {row["id"]: row for row in candidates}
        for row in question["records"]:
            if row.get("duplicate_of"):
                row["score"] = originals[row["duplicate_of"]]["score"]
        papers = sorted((r for r in candidates if r["decision"] == "Included"),
                        key=lambda r: r["score"], reverse=True)
        log("Processor", "tell", f"{len(papers)} distinct papers meet the cutoff")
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
        report = {"run_id": uuid4().hex[:12], "approved_at": datetime.now(timezone.utc).isoformat(),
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

            question = {"id": qid, "approved": wording, "attempts": [], "records": []}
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
                        break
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
