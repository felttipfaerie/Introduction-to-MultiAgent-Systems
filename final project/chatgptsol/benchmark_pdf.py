"""Print paired screening decisions and summaries with links to the original papers."""
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from benchmark import measures


INK = "#133349"
TEAL = "#00665E"
MUTED = "#456075"
LINE = "#CFDDE2"
PAPER = "#F0F6F6"


def write_pdf(report, path):
    fonts = Path("C:/Windows/Fonts")
    if (fonts / "segoeui.ttf").is_file() and (fonts / "segoeuib.ttf").is_file():
        pdfmetrics.registerFont(TTFont("Body", str(fonts / "segoeui.ttf")))
        pdfmetrics.registerFont(TTFont("Heading", str(fonts / "segoeuib.ttf")))
        regular, bold = "Body", "Heading"
    else:
        regular, bold = "Helvetica", "Helvetica-Bold"
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=38, rightMargin=38,
                            topMargin=56, bottomMargin=49, title="Research assistant - model comparison")
    models = list(report["labels"])
    names = list(report["labels"].values())
    story = []

    def frame(canvas, document):
        canvas.saveState()
        canvas.setFont(bold, 9)
        canvas.setFillColor(TEAL)
        canvas.drawString(38, A4[1] - 33, "RESEARCH ASSISTANT     /     MODEL COMPARISON")
        canvas.setFont(regular, 9)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(A4[0] - 38, A4[1] - 33, report["started"][:10] + " UTC")
        canvas.setStrokeColor(LINE)
        canvas.line(38, 37, A4[0] - 38, 37)
        canvas.drawString(38, 22, "Run " + report["run_id"])
        canvas.drawRightString(A4[0] - 38, 22, "Page " + str(document.page))
        canvas.restoreState()

    def paragraph(text, size=10, color=INK, heading=False, markup=False):
        style = ParagraphStyle("text", fontName=bold if heading else regular, fontSize=size,
                               leading=size * 1.36, textColor=colors.HexColor(color), splitLongWords=True)
        return Paragraph(text if markup else escape(str(text)), style)

    def title(text):
        story.extend([paragraph(text, 20, INK, True), Spacer(1, 8)])

    def note(text):
        story.extend([paragraph(text, 9.5, MUTED), Spacer(1, 9)])

    def table(rows, widths, header=True):
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LINEBELOW", (0, 0), (-1, -1), .4, LINE),
                 ("ROWBACKGROUNDS", (0, 0), (-1, -1), ["#FFFFFF", PAPER])]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), INK))
        return Table(rows, colWidths=[doc.width * w for w in widths], repeatRows=int(header),
                     style=TableStyle(style), hAlign="LEFT", splitInRow=1)

    def header(labels):
        return [paragraph(label, 9, "#FFFFFF", True) for label in labels]

    def metrics(data, overview=False):
        entries = [data["models"][model] for model in models]
        rows = [header(["Measure", *names])]
        for field, label in (("included", "Qualifying papers"), ("distinct", "Distinct papers across questions"),
                             ("screened", "Model-screened papers"), ("review", "Needs review"),
                             ("unverified_quotes", "Missing or unverified quotes"), ("summaries", "Summaries"),
                             ("screen_seconds", "Screening time"), ("summary_seconds", "Summary time")):
            if field == "distinct" and not overview:
                continue
            values = [f"{entry[field]:.2f} s" if field.endswith("_seconds") else str(entry[field])
                      for entry in entries]
            rows.append([paragraph(label, 9), *[paragraph(value, 9.5, INK, True) for value in values]])
        rows.append([paragraph("Total model time", 9, TEAL, True), *[
            paragraph(f'{e["screen_seconds"] + e["summary_seconds"]:.2f} s', 10, TEAL, True)
            for e in entries]])
        story.extend([table(rows, [.36, .32, .32]), Spacer(1, 10)])
        note(f'{data["retrieved"]} records retrieved · {data["candidates"]} unique scorable candidates by question. '
             f'Shared search {data["search_seconds"]:.2f} s · MiniLM preparation {data["ranking_seconds"]:.2f} s.')
        if data["paired"]:
            note(f'Both models included {data["both"]} papers. Decisions matched on {data["agreed"]} of '
                 f'{data["paired"]} papers assessed by both models. Shared rules excluded '
                 f'{data["shared_exclusions"]} additional papers before model screening.')
        else:
            note("No paired screening decisions. This search cannot establish a quality comparison.")

    data = report["metrics"]
    title("Model comparison" if not report["incomplete"] else "Incomplete comparison")
    story.extend([paragraph(report["topic"], 13, TEAL, True), Spacer(1, 7)])
    note(f'Questions processed {len(report["questions"])} / {report["planned_questions"]} · '
         f'{report["wall_seconds"]:.2f} s elapsed after approval checks · Cutoff {report["cutoff"]:.2f} · '
         f'Limit {report["limit"]} per source per attempt')
    for error in data["failures"]:
        story.extend([paragraph(error, 10, "#933F0B", True), Spacer(1, 6)])
    metrics(data, overview=True)
    story.extend([paragraph("How to read this comparison", 12, INK, True), Spacer(1, 5)])
    note("Each screening or summary batch starts both models together. Model times include "
         "waiting, retries and validation. Shared search and ranking times are separate. Planning, readiness "
         "checks and report writing are outside the timed run.")
    note("Each model summarised the papers accepted by either model. A summary can therefore appear beside "
         "an exclusion. The count of qualifying papers includes each question separately. Distinct papers "
         "are matched using titles and identifiers across questions.")
    note("Agreement measures consistency. Click a title to check each decision and summary against the source before "
         "judging accuracy. The JSON includes the abstracts, evidence quotations and reasons for each decision.")

    for question in report["questions"]:
        story.append(PageBreak())
        title(question["id"] + "   " + question["approved"])
        note("Required concepts   " + "   /   ".join(question["criteria"]))
        metrics(measures([question]))
        records = {row["id"]: row for row in question["records"]}
        if question["selected"]:
            story.extend([paragraph("Papers accepted by either model", 13, TEAL, True), Spacer(1, 8)])
        for pid in question["selected"]:
            paper = records[pid]
            link = "<link href=" + quoteattr(paper["url"]) + ">" + escape(paper["title"]) + "</link>"
            meta = f'{pid}   /   {paper["source"]}   /   {paper.get("year") or "Undated"}   /   Score {paper["score"]:.3f}'
            decisions = [paper["results"][model] for model in models]
            cells = [[paragraph(item.get("decision", "Not assessed"), 10, TEAL, True) for item in decisions],
                     [paragraph(item.get("summary", "Summary unavailable"), 10) for item in decisions]]
            story.append(KeepTogether([paragraph(link, 12, INK, True, markup=True),
                                      paragraph(meta, 9, MUTED), Spacer(1, 4),
                                      table([header(names), *cells], [.5, .5]), Spacer(1, 14)]))
        others = [p for p in records.values() if p["id"] not in question["selected"] and "duplicate_of" not in p]
        if others:
            rows = [header(["Other retrieved papers", *names])]
            for paper in others:
                title_link = escape(paper["title"] or "Untitled")
                if paper.get("url") and paper.get("decision") != "Invalid source link":
                    title_link = "<link href=" + quoteattr(paper["url"]) + ">" + title_link + "</link>"
                outcomes = paper.get("results", {})
                decisions = [outcomes.get(model, {}).get("decision", paper.get("decision", "Not assessed"))
                             for model in models]
                rows.append([paragraph(title_link, 9, TEAL, markup=True),
                             *[paragraph(decision, 9) for decision in decisions]])
            story.extend([table(rows, [.46, .27, .27]), Spacer(1, 12)])
        story.extend([paragraph("Shared search queries", 12, INK, True), Spacer(1, 5)])
        for attempt in question["attempts"]:
            for call in attempt["searches"]:
                result = call.get("error", f'{call["count"]} records')
                if call["status"] == "reused":
                    result = f'Reused attempt {call["reused_from"]}'
                note(f'Attempt {attempt["number"]} · {call["source"]} · {result} · {call["query"]}')
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
