"""Verify the structured report and the human-readable rendering before publishing."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory


def escape(value):
    return str(value).replace("\\", "\\\\").replace("<", "&lt;").replace(">", "&gt;").replace("[", "\\[").replace("]", "\\]").replace("\n", " ")


def markdown(report):
    mode = "Offline sample" if report["demo"] else "Live search"
    cutoff = f'Cutoff {report["cutoff"]}.' if report["demo"] else "Scores determine order only."
    lines = [f'# {escape(report["topic"])}', "", f'{mode} · {report["approved_at"]}',
             "", f'{report["ranking"]}. {cutoff} Limit {report["limit"]} per source per attempt.',
             "", "Scores estimate relevance. Review each summary against its source."]
    if report["demo"]:
        lines += ["", "A fixed arXiv sample is replayed for every attempt. Summaries are abstract excerpts."]
    for q in report["questions"]:
        rows = {r["id"]: r for r in q["records"]}
        lines += ["", f'## {q["id"]} · {escape(q["approved"])}', ""]
        if q["gap"]:
            lines.append("**Evidence gap** · Fewer than three distinct papers were ranked in this search. Other literature may exist.")
        for a in q["attempts"]:
            lines += ["", f'Attempt {a["number"]} · {escape(a["wording"])}']
            for call in a["searches"]:
                result = call.get("error", str(call["count"]) + " records")
                if "reused_from" in call:
                    result = f'Reused attempt {call["reused_from"]} · {result}'
                elapsed = call.get("elapsed_seconds", "—")
                lines.append(f'- {call["source"]} · {escape(call["query"])} · {result} · {elapsed} s')
        for pid in q["ranked_ids"]:
            row = rows[pid]
            lines += ["", f'### [{escape(row["title"])}](<{row["url"]}>)', "",
                      f'{pid} · {row["source"]} · {row.get("year") or "Undated"} · {row["score"]:.4f} · {row["method"]}']
            lines.extend(["", escape(row["summary"])])
        lines += ["", "#### Retrieval records", ""]
        for row in rows.values():
            score = "Unscored" if row["score"] is None else f'{row["score"]:.4f}'
            lines.append(f'- {row["id"]} · {row["source"]} · {score} · {row["decision"]} · {escape(row["title"])}')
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
                for row in q["records"]:
                    if row["question_id"] != q["id"]:
                        raise ValueError("Mismatched question identifier.")
                    if row["id"] not in q["ranked_ids"]:
                        continue
                    if f'(<{row["url"]}>)' not in text:
                        raise ValueError("Missing source link.")
                    if not row.get("summary"):
                        raise ValueError("Missing summary.")
            path.rename(target)
