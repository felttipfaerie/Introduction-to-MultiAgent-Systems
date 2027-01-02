"""Build the same paper catalogue from new runs and existing local reports."""
import json
import re
from urllib.parse import urlsplit


def identifiers(row):
    title = re.sub(r"\W+", "", (row.get("title") or "").casefold())
    keys = {"url:" + row["url"]} if row.get("url") else set()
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


def group_records(records):
    """Match identifiers transitively even when one provider bridges two other records."""
    groups = []
    for row in records:
        keys = identifiers(row)
        matches = [group for group in groups if group["keys"] & keys]
        if not matches:
            groups.append({"keys": keys, "records": [row]})
            continue
        merged = matches[0]
        merged["keys"].update(keys)
        for group in matches[1:]:
            merged["keys"].update(group["keys"])
            merged["records"].extend(group["records"])
            groups.remove(group)
        merged["records"].append(row)
    return [group["records"] for group in groups]


def exclusion(row):
    if not (row.get("title") or "").strip() or not (row.get("abstract") or "").strip():
        return "Missing title or abstract"
    try:
        url = urlsplit(row.get("url") or "")
    except ValueError:
        return "Invalid source link"
    if url.scheme != "https" or url.hostname not in {
        "arxiv.org", "www.semanticscholar.org", "semanticscholar.org", "openalex.org"
    }:
        return "Invalid source link"
    if row.get("open_access") is False:
        return "Access restricted"
    return None


def topic_groups(papers, records):
    """Use shared technical vocabulary to group similar titles and abstracts."""
    if len(papers) < 2:
        return []
    import numpy as np
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.feature_extraction.text import TfidfVectorizer

    texts = [p["title"] + " " + p["title"] + " " + records[p["id"]]["abstract"] for p in papers]
    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), min_df=2,
                                 token_pattern=r"(?u)\b[a-zA-Z][\w+-]{1,}\b")
    try:
        vectors = vectorizer.fit_transform(texts)
    except ValueError:
        return []
    if not vectors.shape[1]:
        return []
    distances = 1 - (vectors @ vectors.T).toarray()
    labels = AgglomerativeClustering(n_clusters=None, distance_threshold=.72,
                                     metric="precomputed", linkage="average").fit_predict(distances)
    terms = vectorizer.get_feature_names_out()
    groups = []
    for label in sorted(set(labels)):
        members = np.flatnonzero(labels == label)
        if len(members) < 2:
            continue
        subset = vectors[members]
        common = np.asarray((subset > 0).sum(axis=0)).ravel() == len(members)
        weights = np.asarray(subset.mean(axis=0)).ravel() * common
        choices = []
        for i in np.argsort(-weights):
            if weights[i] <= 0 or len(choices) == 4:
                break
            term = str(terms[i])
            if not any(term in other or other in term for other in choices):
                choices.append(term)
        if choices:
            groups.append({"terms": choices, "ids": [papers[i]["id"] for i in members]})
    return sorted(groups, key=lambda group: -len(group["ids"]))


def catalogue(report):
    """Keep provenance even when only one copy of a paper is displayed."""
    records = [row for q in report["questions"] for row in q["records"]]
    searches = [dict(call, question=q["id"], attempt=a["number"])
                for q in report["questions"] for a in q["attempts"] for call in a["searches"]]
    sources = list(dict.fromkeys([*report.get("sources", []), *(c["source"] for c in searches),
                                  *(r["source"] for r in records)]))
    coverage = {name: dict(records=0, missing=0, papers=0, exclusive=0, failed=0, limited=0)
                for name in sources}
    for call in searches:
        stats = coverage[call["source"]]
        stats["failed"] += int(bool(call.get("error")) or call.get("status") in ("error", "deferred"))
        texts = [call.get("error", ""), *call.get("notices", [])]
        call["limited"] = any("429" in msg or "rate limit" in msg.lower() for msg in texts)
        stats["limited"] += int(call["limited"])
    for row in records:
        stats = coverage[row["source"]]
        stats["records"] += 1
        stats["missing"] += int(not (row.get("abstract") or "").strip())

    papers = []
    duplicates = 0
    duplicated_papers = 0
    for group in group_records(records):
        eligible = [r for r in group if not exclusion(r)]
        if not eligible:
            continue
        duplicates += len(eligible) - 1
        duplicated_papers += int(len(eligible) > 1)
        first = eligible[0]
        names = list(dict.fromkeys(r["source"] for r in group))
        for name in names:
            coverage[name]["papers"] += 1
            coverage[name]["exclusive"] += int(len(names) == 1)
        matches = {}
        for row in eligible:
            qid = row["question_id"]
            previous = matches.get(qid)
            if previous is None or (row.get("score") is not None and previous["score"] is None):
                matches[qid] = {"id": row["id"], "score": row.get("score")}
        dated = next((r for r in eligible if r.get("date")), next((r for r in eligible if r.get("year")), first))
        citations = {}
        for row in group:
            count = row.get("citations")
            if type(count) is int and count >= 0:
                name = row["source"]
                citations[name] = max(count, citations.get(name, 0))
        papers.append(dict(id=first["id"], title=first["title"], url=first["url"],
                           citations=citations, citation_count=max(citations.values(), default=None),
                           year=dated.get("year") or "", date=dated.get("date") or "",
                           sources=names, matches=matches,
                           links={r["source"]: r["url"] for r in eligible}))
    clusters = topic_groups(papers, {r["id"]: r for r in records})
    return dict(papers=papers, coverage=coverage, searches=searches, clusters=clusters,
                records=len(records), duplicates=duplicates, duplicated_papers=duplicated_papers,
                shared=sum(len(p["sources"]) > 1 for p in papers),
                missing=sum(s["missing"] for s in coverage.values()),
                excluded=len(records) - len(papers) - duplicates)


def library(root):
    """List only locally saved research runs, newest first."""
    if not root.is_dir():
        return []
    reports = []
    for path in root.glob("*/report.json"):
        if not re.fullmatch(r"[a-f0-9]{12}", path.parent.name):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            if report["run_id"] == path.parent.name:
                reports.append({key: report[key] for key in ("run_id", "topic", "approved_at")})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(reports, key=lambda report: report["approved_at"], reverse=True)


def open_report(root, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{12}", run_id):
        raise ValueError("Choose a saved report.")
    try:
        report = json.loads((root / run_id / "report.json").read_text(encoding="utf-8"))
        if report["run_id"] != run_id:
            raise ValueError()
        if "duplicated_papers" not in report.get("dashboard", {}):
            report["dashboard"] = catalogue(report)
        return report
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("This saved report is missing or unreadable.") from None
