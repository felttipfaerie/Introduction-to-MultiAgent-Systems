import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4
import providers

TOPIC = "Transformer models for language understanding"
SAMPLE = ["How are transformers trained for language understanding?",
          "Which transformer studies evaluate low-resource clinical dialects?"]
PAPERS = [
    ("1810.04805", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
     "BERT learns from both directions of context before fine-tuning on downstream tasks."),
    ("1907.11692", "RoBERTa: A Robustly Optimized BERT Pretraining Approach",
     "The authors examine how training choices and additional data affect BERT performance."),
    ("1910.01108", "DistilBERT, a distilled version of BERT: smaller, faster, cheaper and lighter",
     "DistilBERT uses knowledge distillation to train a smaller language model."),
    ("1706.03762", "Attention Is All You Need",
     "The Transformer uses attention for sequence transduction and is evaluated on translation.")
]


def now():
    return datetime.now(timezone.utc).isoformat()


def plan(topic, model):
    if model is None:
        return SAMPLE.copy()
    items = model.ask('Propose three distinct, focused English literature review questions for this topic. '
                      'Use {"questions":["..."]}.', topic)["questions"]
    if not isinstance(items, list) or not items or not all(isinstance(s, str) and s.strip() for s in items):
        raise ValueError("Invalid questions")
    return items[:3]


def terms_for(question, previous, model):
    if model is None:
        return [question, "transformer training", "language representation"][len(previous)].split()
    try:
        terms = model.ask('Generate 2 or 3 compact search terms or short phrases in {"terms":["..."]}. '
                          'Use synonyms to broaden previous searches while preserving the original scope. '
                          'Do not include operators.', dict(question=question, previous=previous))["terms"]
        clean = [re.sub(r'[^\w +.-]', '', t).strip() for t in terms[:3]] if isinstance(terms, list) else []
        if any(clean) and list(filter(bool, clean)) not in previous:
            return list(filter(bool, clean))
    except (RuntimeError, ValueError, KeyError, TypeError):
        pass
    model.log.append(dict(warning="Keyword fallback used"))
    words = re.findall(r"[\w-]+", question.lower())
    words = [w for w in words if w not in "how what why when which where are the does can and for in to of is do".split()] or words
    return words[:max(1, 4-len(previous))]


class Retriever:
    def search(self, msg, demo):
        if demo:
            rows = [dict(title=t, abstract=a, year="20"+code[:2], arxiv_id=code,
                         url="https://arxiv.org/abs/"+code, oa=True)
                    for code, t, a in PAPERS]
            msg["sources"].append(dict(name="Offline sample", count=len(rows)))
            return rows
        for name, adapter in [("arXiv", providers.arxiv), ("Semantic Scholar", providers.scholar)]:
            query = " AND ".join('all:"' + t + '"' for t in msg["terms"]) if name == "arXiv" else " ".join(msg["terms"])
            entry = dict(name=name, query=query, errors=[], time=now())
            msg["sources"].append(entry)
            try:
                query, rows = adapter(msg["terms"], entry["errors"])
                entry.update(query=query, count=len(rows))
                if rows:
                    return rows
            except (RuntimeError, ValueError, providers.ET.ParseError, KeyError, TypeError) as e:
                entry["failure"] = type(e).__name__
        return []


def identities(p):
    keys = set()
    if p.get("doi"):
        keys.add("doi:" + p["doi"].lower())
    if p.get("arxiv_id"):
        keys.add("arxiv:" + re.sub(r"v\d+$", "", p["arxiv_id"]))
    title = re.sub(r"\W", "", p["title"].casefold())
    if title:
        keys.add("title:" + title)
    return keys


class Processor:
    def process(self, msg, rows, accepted, threshold, demo):
        if demo:
            values = [.89, .78, .68, .32] if msg["id"] == "Q1" else [.31, .29, .22, .17]
        else:
            values = providers.scores(msg["question"], rows) if rows else []
        for rank, (paper, score) in enumerate(zip(rows, values, strict=True), 1):
            paper.update(score=score, source_rank=rank, source=msg["sources"][-1]["name"],
                         attempt=msg["attempt"], question_id=msg["id"])
            if not paper["oa"]:
                reason = "open access unconfirmed"
            elif not paper["abstract"] or not paper["title"]:
                reason = "missing metadata"
            elif urlparse(paper["url"]).scheme != "https" or not urlparse(paper["url"]).hostname:
                reason = "missing source"
            elif any(identities(paper) & identities(other) for other in accepted):
                reason = "duplicate"
            elif score < threshold:
                reason = "below threshold"
            else:
                reason = "included"
                accepted.append(paper.copy())
            paper["decision"] = reason
        msg.update(candidates=rows, unique_matches=len(accepted), reply="inform")


class Planner:
    def run(self, topic, questions, approved, threshold, model, log, original=None):
        if approved is not True:
            raise PermissionError("Approval required")
        if not 0 <= threshold <= 1 or not 1 <= len(questions) <= 5 or any(
                not q.strip() or len(q) > 400 for q in questions):
            raise ValueError("Check questions and threshold")
        demo = model is None
        report = dict(schema=1, topic=topic, approved_at=now(), proposed=original, demo=demo,
                      threshold=threshold, candidate_limit=10, target=3, models=log,
                      ranking="Simulated scores and short sample notes" if demo else providers.MODEL,
                      questions=[], papers=[])
        retriever, processor = Retriever(), Processor()
        for n, question in enumerate(questions, 1):
            qid = f"Q{n}"
            matches, attempts, previous = [], [], []
            for i in range(3):
                log_start = len(log)
                terms = terms_for(question, previous, model)
                for event in log[log_start:]:
                    event.update(question_id=qid, attempt=i+1, task="query")
                previous.append(terms)
                msg = dict(id=qid, question=question, attempt=i+1, terms=terms,
                           sender="Planner", receiver="Retriever", performative="request", sources=[])
                attempts.append(msg)
                rows = retriever.search(msg, demo)
                processor.process(msg, rows, matches, threshold, demo)
                if len(matches) >= 3:
                    break
            matches.sort(key=lambda p: -p["score"])
            for p in matches:
                existing = next((x for x in report["papers"] if identities(x) & identities(p)), None)
                if existing is None:
                    summary, method = p["abstract"], "sample note" if demo else "abstract excerpt"
                    if not demo:
                        summary = re.split(r"(?<=\.)\s+", p["abstract"])[0]
                        log_start = len(log)
                        try:
                            result = model.ask('Summarise this abstract in two sentences in English. '
                                               'Use only stated findings. Return {"summary":"..."}.',
                                               dict(title=p["title"], abstract=p["abstract"]))["summary"]
                            if isinstance(result, str) and result.strip():
                                summary, method = result.strip(), "LLM"
                        except (RuntimeError, ValueError, KeyError, TypeError):
                            pass
                        for event in log[log_start:]:
                            event.update(question_id=qid, task="summary", paper_id=f"P{len(report['papers'])+1}")
                    existing = dict(id=f"P{len(report['papers'])+1}", title=p["title"], url=p["url"],
                                    summary=summary, method=method, doi=p.get("doi"), arxiv_id=p.get("arxiv_id"))
                    report["papers"].append(existing)
                p["paper_id"] = existing["id"]
            incomplete = any(all("failure" in s for s in a["sources"]) for a in attempts)
            status = "Target met" if len(matches) >= 3 else "Search incomplete" if incomplete else "Evidence gap"
            report["questions"].append(dict(id=qid, question=question, attempts=attempts, status=status,
                                            matches=[dict(id=p["paper_id"], score=p["score"]) for p in matches]))
        return report


class Storage:
    def save(self, report, root=Path(__file__).parent / "reports"):
        folder = root / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
        folder.mkdir(parents=True)
        lines = ["# " + report["topic"], report["ranking"], f"Threshold {report['threshold']}",
                 "Review summaries against the originals. A search gap does not establish a gap in the literature."]
        if report["demo"]:
            lines.insert(0, "**OFFLINE DEMO · Fixed records and simulated relevance.**")
        for q in report["questions"]:
            lines.extend(["## " + q["question"], q["status"] + f" · {len(q['attempts'])} searches"])
            lines.extend(f"- [{m['id']}](#{m['id'].lower()}) · {m['score']:.3f}" for m in q["matches"])
        for p in report["papers"]:
            lines.extend(["### " + p["id"], f"[{p['title']}]({p['url']})", p["summary"], "_" + p["method"] + "_"])
        md, js = folder / "report.md", folder / "report.json"
        body = "\n\n".join(lines)
        md.write_text(body, encoding="utf8")
        js.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf8")
        check = md.read_text(encoding="utf8")
        if check != body or json.loads(js.read_text(encoding="utf8")) != report or any(
                not p["summary"] or not p["url"] or p["url"] not in check for p in report["papers"]):
            raise IOError("Output verification failed")
        return folder

