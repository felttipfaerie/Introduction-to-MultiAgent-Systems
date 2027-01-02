"""Verify the structured report and the human-readable rendering before publishing."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory


def escape(value):
    return str(value).replace("\\", "\\\\").replace("<", "&lt;").replace(">", "&gt;").replace("[", "\\[").replace("]", "\\]").replace("\n", " ")


def markdown(report):
    mode = "Offline sample" if report["demo"] else "Live search"
    lines = [f'# {escape(report["topic"])}', "", f'{mode} · {report["approved_at"]}',
             "", f'{report["ranking"]}. Limit {report["limit"]} per source and question.']
    if report["demo"]:
        lines += ["", "A fixed arXiv sample is used for every question. Summaries are abstract excerpts."]
    view = report["dashboard"]
    lines += ["", "## Search coverage", "",
              f'{view["records"]} records · {len(view["papers"])} cleaned · {view["missing"]} missing abstracts',
              f'{view["duplicated_papers"]} papers found more than once · {view["duplicates"]} extra copies',
              f'{view["shared"]} papers found across multiple sources', "",
              "| Source | Records | Cleaned | Unique to Source | Missing Abstract | Failed | Rate limited |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for source, stats in view["coverage"].items():
        lines.append("| " + source + " | " + " | ".join(str(v) for v in stats.values()) + " |")
    for q in report["questions"]:
        lines += ["", f'## {q["id"]} · {escape(q["approved"])}']
        for call in q["attempts"][0]["searches"]:
            result = call.get("error", str(call["count"]) + " records")
            lines.append(f'- {call["source"]} · {escape(call["query"])} · {result} · {call["elapsed_seconds"]} s')
    rows = {r["id"]: r for q in report["questions"] for r in q["records"]}
    lines.extend(["", "## Papers"])
    for paper in sorted(view["papers"], key=lambda p: max(m["score"] for m in p["matches"].values()), reverse=True):
        row = rows[paper["id"]]
        scores = " · ".join(f'{qid} {match["score"]:.4f}' for qid, match in paper["matches"].items())
        citations = " · ".join(f"{source} {count}" for source, count in paper["citations"].items())
        lines += ["", f'### [{escape(row["title"])}](<{row["url"]}>)', "",
                  f'Citations · {citations}' if citations else "Citations unavailable",
                  f'{", ".join(paper["sources"])} · {paper["date"] or paper["year"] or "Undated"} · {scores}',
                  "", escape(row["summary"])]
    return "\n".join(lines) + "\n"


class Storage:
    def __init__(self, output):
        self.output = Path(output)

    def save(self, report):
        self.output.mkdir(parents=True, exist_ok=True)
        target = self.output / report["run_id"]
        with TemporaryDirectory(dir=self.output) as temp:
            path = Path(temp)
            structured = path / "report.json"
            readable = path / "report.md"
            structured.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            readable.write_text(markdown(report), encoding="utf-8")
            saved = json.loads(structured.read_text(encoding="utf-8"))
            text = readable.read_text(encoding="utf-8")
            if saved != report or text != markdown(saved):
                raise ValueError("Report verification failed.")
            for q in saved["questions"]:
                if any(row["question_id"] != q["id"] for row in q["records"]):
                    raise ValueError("Mismatched question identifier.")
            rows = {r["id"]: r for q in saved["questions"] for r in q["records"]}
            for paper in saved["dashboard"]["papers"]:
                row = rows[paper["id"]]
                if f'(<{row["url"]}>)' not in text:
                    raise ValueError("Missing source link.")
                if not row.get("summary"):
                    raise ValueError("Missing summary.")
            path.rename(target)
