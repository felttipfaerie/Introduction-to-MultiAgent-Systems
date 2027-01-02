"use strict";

let reportData;
let records;
let visible = [];
let assessment = new Map();
let activeClaim = "";
let directionFilter = "";
let selectedQuestion = "";
let selectedCluster = null;

const directions = {
  support: "Supports", challenge: "Challenges", mixed: "Mixed",
  insufficient: "Insufficient evidence", pending: "Awaiting review"
};
function option(select, value, text) {
  node("option", text, select).value = value;
}

function coverageHelp(view) {
  const clean = "Keep one usable copy per paper. Match by DOI, arXiv ID, PubMed ID, URL or normalised title across sources and questions. Exclude records with a missing title or abstract, invalid link or restricted access.";
  const help = {
    "Records": "All results returned, including repeats and records without abstracts.",
    "Cleaned": clean,
    "Duplicates": "Distinct papers with at least two usable records, even within one source. One paper found 30 times counts as 1 duplicate. Thirty papers found twice each count as 30 duplicates. " +
      view.shared + " cleaned papers appeared across multiple sources.",
    "Extra copies": "Usable records beyond the first copy of each paper. One paper found 30 times adds 29 extra copies. Thirty papers found twice each add 30 extra copies.",
    "Missing Abstract": "Records with no abstract. Another copy with an abstract can still qualify for the cleaned list.",
    "Unique to Source": "Cleaned papers found by only this source in this run.",
    "Failed": "Searches that failed or were deferred.",
    "Rate limited": "Searches that hit a rate limit, including those that succeeded on retry."
  };
  for (const [label, count] of [
    ["Records", view.records], ["Cleaned", view.papers.length],
    ["Duplicates", view.duplicated_papers], ["Extra copies", view.duplicates], ["Missing Abstract", view.missing]
  ]) {
    const stat = node("button", "", el("metrics"));
    node("strong", count, stat);
    node("small", label, stat);
    stat.setAttribute("aria-label", label + " · " + count);
    stat.setAttribute("aria-describedby", "metric-help");
    stat.onmouseenter = stat.onfocus = stat.onclick = () => {
      el("metric-help").textContent = help[label];
      el("metric-help").hidden = false;
    };
    stat.onmouseleave = stat.onblur = () => { el("metric-help").hidden = true; };
    stat.onkeydown = event => {
      if (event.key === "Escape") el("metric-help").hidden = true;
    };
  }
  for (const heading of el("coverage").tHead.rows[0].cells) {
    const label = heading.textContent;
    if (help[label]) heading.title = label === "Cleaned" ? clean + " Count each matching source once." : help[label];
  }
}

function render(report) {
  reportData = report;
  records = new Map(report.questions.flatMap(q => q.records.map(row => [row.id, row])));
  const view = report.dashboard;
  const folder = "reports/" + report.run_id + "/";
  el("saved").textContent = (report.demo ? "Offline sample" : "Live search") +
    " · " + report.approved_at.slice(0, 10) + " · " + report.limit + " records per source and question";
  el("report-title").textContent = report.topic;
  if (report.questions.some(q => q.attempts.length > 1)) {
    el("saved").textContent += " · Earlier search with multiple attempts";
  }
  el("md").href = folder + "report.md";
  el("json").href = folder + "report.json";
  coverageHelp(view);
  for (const [source, stats] of Object.entries(view.coverage)) {
    const row = node("tr", "", el("coverage").tBodies[0]);
    node("th", source, row).scope = "row";
    for (const key of ["records", "papers", "exclusive", "missing", "failed", "limited"]) {
      node("td", stats[key], row);
    }
  }
  const issues = view.searches.filter(call => call.error || call.limited);
  const note = el("coverage-note");
  note.textContent = issues.length
    ? "Check search details for errors and retries."
    : "Counts cover this run. Papers found by several sources count once in the list.";
  if (view.excluded > view.missing) {
    note.textContent += " " + (view.excluded - view.missing) + " other records lacked a title, an accessible link or open access.";
  }
  for (const call of view.searches) {
    const item = node("div", "", el("searches"));
    const status = call.error || (call.status === "reused" ? "Reused" : call.count + " records");
    node("strong", [call.question, "Attempt " + call.attempt, call.source, status, call.limited ? "Rate limited" : ""].filter(Boolean).join(" · "), item);
    node("small", call.query, item);
    if (call.error || call.limited) item.className = "gap";
  }
  if (issues.length) {
    const affected = issues.map(call => call.question + " " + call.source);
    note.textContent += " Affected searches · " + [...new Set(affected)].join(" · ");
  }
  addQuestionChoice("", "All questions");
  for (const q of report.questions) addQuestionChoice(q.id, q.id + " · " + q.approved);
  el("explorer").hidden = !view.papers.length;
  if (!view.papers.length) node("p", "No papers with usable abstracts were returned.", el("report"));
  el("question-options").firstElementChild.click();
  el("progress").hidden = true;
}

function addQuestionChoice(id, text) {
  const button = node("button", text, el("question-options"));
  button.className = "secondary";
  button.dataset.question = id;
  button.onclick = () => {
    selectedQuestion = id;
    el("scope").textContent = text;
    el("question-picker").open = false;
    el("scope").focus({preventScroll: true});
    for (const choice of el("question-options").children) {
      choice.hidden = choice === button;
    }
    selectedCluster = null;
    el("citation-filter").value = "";
    directionFilter = "";
    renderGroups();
    refresh();
    suggestClaims();
  };
}

function renderGroups() {
  const view = reportData.dashboard;
  const ids = new Set(view.papers.filter(p => !selectedQuestion || p.matches[selectedQuestion]).map(p => p.id));
  const groups = el("groups");
  groups.replaceChildren();
  view.clusters.forEach((group, index) => {
    const count = group.ids.filter(id => ids.has(id)).length;
    if (!count) return;
    const label = group.terms.join(" · ") + " (" + count + ")";
    const button = node("button", label, groups);
    button.className = "secondary";
    button.setAttribute("aria-pressed", "false");
    button.onclick = () => {
      selectedCluster = selectedCluster === index ? null : index;
      for (const item of groups.children) {
        item.setAttribute("aria-pressed", item === button && selectedCluster !== null);
      }
      directionFilter = "";
      refresh();
      suggestClaims();
    };
  });
}

function suggestClaims() {
  const choice = el("claim-choice");
  const previous = choice.value;
  choice.replaceChildren();
  option(choice, "", "Select a claim");
  const suggestions = new Set();
  const ranked = visible.slice().sort((a, b) => (score(b) ?? -2) - (score(a) ?? -2));
  const outcomes = /\b(outperforms?|improves?|improved|reduces?|reduced|increases?|increased|achieves?|achieved|exceeds?|surpasses?|performs?|yields?|faster|slower|higher|lower|better|worse|significantly|accuracy|precision|recall)\b/i;
  const comparison = /\b(compared|outperforms?|surpasses?|than|significantly|higher|lower|faster|slower|better|worse)\b|%/i;
  const context = /^(this|these|it|they|in this (paper|study)|we (propose|introduce|present))\b|\b(to improve|to reduce|aims? to|we propose)\b/i;
  const candidates = [];
  for (const paper of ranked) {
    const sentences = records.get(paper.id).abstract.split(/(?<=[.!?])\s+/);
    const results = sentences.filter(s => s.length >= 30 && s.length <= 240 &&
      !s.endsWith("?") && outcomes.test(s) && !context.test(s));
    const sentence = results.find(s => comparison.test(s)) || results[0];
    if (sentence) candidates.push(sentence);
  }
  for (const text of [...candidates.filter(s => comparison.test(s)), ...candidates]) {
    suggestions.add(text);
    if (suggestions.size === 3) break;
  }
  if (activeClaim && previous !== "custom") suggestions.add(activeClaim);
  for (const text of suggestions) option(choice, text, text);
  option(choice, "custom", "Choose your own");
  if (previous === "custom" || suggestions.has(previous)) choice.value = previous;
  updateClaim();
}

function updateClaim() {
  const choice = el("claim-choice").value;
  const custom = choice === "custom";
  el("claim").hidden = !custom;
  const claim = custom ? el("claim").value.trim() : choice;
  el("analyse").disabled = !claim || !visible.length;
  if (claim !== activeClaim && activeClaim) {
    activeClaim = "";
    assessment.clear();
    directionFilter = "";
    el("assessment").hidden = true;
    el("finding-status").textContent = "";
    drawPapers();
  }
}

el("claim-choice").onchange = () => {
  updateClaim();
  if (!el("claim").hidden) el("claim").focus();
};
el("claim").oninput = updateClaim;

function score(paper) {
  const matches = selectedQuestion ? [paper.matches[selectedQuestion]] : Object.values(paper.matches);
  const scores = matches.map(m => m.score).filter(Number.isFinite);
  return scores.length ? Math.max(...scores) : null;
}

function filterCitations(papers) {
  const filter = el("citation-filter");
  const counts = papers.map(p => p.citation_count).filter(Number.isFinite);
  const minimum = Math.min(...counts);
  const maximum = Math.max(...counts);
  filter.disabled = !counts.length;
  if (!counts.length) filter.value = "";
  filter.options[1].textContent = "Most cited" + (counts.length ? " · " + maximum : "");
  filter.options[2].textContent = "Least cited" + (counts.length ? " · " + minimum : "");
  el("citation-note").textContent = counts.length
    ? "Uses the highest available source count. Missing counts sort last and are excluded from both filters."
    : "No citation counts available in this selection.";
  if (!filter.value) return papers;
  const target = filter.value === "most" ? maximum : minimum;
  return papers.filter(p => p.citation_count === target);
}

function compare(a, b) {
  const sort = el("sort").value;
  const byDate = sort === "recent" || sort === "oldest";
  const byCitation = sort === "most" || sort === "least";
  const value = paper => byDate ? paper.date || String(paper.year) : byCitation ? paper.citation_count : score(paper);
  const x = value(a);
  const y = value(b);
  if (x === y) return a.title.localeCompare(b.title);
  if (x === null || x === "") return 1;
  if (y === null || y === "") return -1;
  const order = x < y ? -1 : 1;
  return sort === "recent" || sort === "high" || sort === "most" ? -order : order;
}

function refresh() {
  const view = reportData.dashboard;
  const scope = selectedQuestion;
  const cluster = view.clusters[selectedCluster];
  visible = view.papers.filter(p => (!scope || p.matches[scope]) && (!cluster || cluster.ids.includes(p.id)));
  visible = filterCitations(visible);
  visible.sort(compare);
  if (activeClaim) drawFindings();
  drawPapers();
}

function paperDetails(paper, parent) {
  const card = node("div", "", parent);
  card.className = "paper";
  card.id = "paper-" + paper.id;
  const title = node("a", paper.title, card);
  title.href = paper.url;
  title.target = "_blank";
  title.rel = "noopener noreferrer";
  const scores = Object.entries(paper.matches).map(([id, match]) =>
    id + " " + (Number.isFinite(match.score) ? match.score.toFixed(3) : "Unscored"));
  node("small", [paper.date || paper.year || "Undated", ...paper.sources, ...scores].join(" · "), card);
  const counts = Object.entries(paper.citations).map(([source, count]) => source + " " + count);
  node("small", counts.length ? "Citations · " + counts.join(" · ") : "Citations unavailable", card);
  const match = paper.matches[selectedQuestion] || paper.matches[Object.keys(paper.matches)[0]];
  const row = records.get(match.id);
  const summary = row.summary ? row : records.get(paper.id);
  if (summary.summary) {
    node("p", summary.summary, card);
    node("small", summary.method + " · " + summary.question_id, card);
  }
  const abstract = node("details", "", card);
  node("summary", "Original abstract", abstract);
  node("p", records.get(paper.id).abstract, abstract);
  if (paper.sources.length > 1) {
    for (const [name, url] of Object.entries(paper.links)) {
      const link = node("a", name, abstract);
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
  }
  if (activeClaim) reviewControl(paper, card);
}

function drawPapers() {
  const papers = el("papers");
  papers.replaceChildren();
  const shown = visible.filter(p => !directionFilter || direction(p) === directionFilter);
  el("paper-count").textContent = shown.length + (shown.length === 1 ? " paper" : " papers") +
    (directionFilter ? " · " + directions[directionFilter] : "");
  el("clear-filter").hidden = !directionFilter;
  for (const paper of shown) paperDetails(paper, papers);
}

el("sort").onchange = refresh;
el("citation-filter").onchange = () => {
  directionFilter = "";
  refresh();
  suggestClaims();
};
el("clear-filter").onclick = () => {
  directionFilter = "";
  refresh();
};

function direction(paper) {
  return assessment.get(paper.id)?.direction || "pending";
}

function reviewControl(paper, card) {
  const result = assessment.get(paper.id);
  if (result?.direction) {
    node("strong", findingText(result), card);
    if (result.quote) node("blockquote", result.quote, card);
  } else {
    node("small", result?.error || "Awaiting review", card);
  }
}

function drawFindings() {
  const balance = el("balance");
  balance.replaceChildren();
  for (const [key, text] of Object.entries(directions)) {
    const count = visible.filter(p => direction(p) === key).length;
    const button = node("button", text + " · " + count, balance);
    button.className = "secondary " + key;
    button.disabled = !count;
    button.setAttribute("aria-pressed", directionFilter === key);
    button.onclick = () => {
      directionFilter = directionFilter === key ? "" : key;
      refresh();
      el("paper-count").scrollIntoView({block: "start"});
    };
  }
  drawScatter();
}

function findingText(result) {
  if (result.position === null) return "Insufficient evidence";
  const value = result.position;
  return directions[result.direction] + " · " + (value > 0 ? "+" : "") + value;
}

function drawScatter() {
  const points = visible.filter(p => Number.isFinite(assessment.get(p.id)?.position));
  el("plot").hidden = !points.length;
  const graph = el("scatter");
  graph.replaceChildren();
  if (!points.length) return;

  const scores = points.map(score).filter(Number.isFinite);
  const low = scores.length ? Math.min(...scores) : 0;
  const high = scores.length ? Math.max(...scores) : 0;
  const unscored = scores.length < points.length;
  el("plot-range").textContent = scores.length
    ? "Relevance " + low.toFixed(3) + " to " + high.toFixed(3) + (unscored ? " · Unscored papers at the bottom" : "")
    : "Relevance unavailable";
  const plot = node("div", "", graph);
  plot.className = "plot-area";
  for (const paper of points) {
    const result = assessment.get(paper.id);
    const relevance = score(paper);
    const y = relevance === null ? 1 : high === low ? .5 : (high - relevance) / (high - low);
    const point = node("button", "", plot);
    point.className = "point " + result.direction;
    point.style.left = (50 + result.position * .45) + "%";
    point.style.top = (5 + y * (unscored && relevance !== null ? 78 : 90)) + "%";
    point.title = paper.title + " · " + findingText(result) + " · Relevance " + (relevance?.toFixed(3) ?? "unavailable");
    point.setAttribute("aria-label", point.title);
    point.onclick = () => {
      directionFilter = "";
      refresh();
      const card = el("paper-" + paper.id);
      card.querySelector("details").open = true;
      card.querySelector("a").focus({preventScroll: true});
      card.scrollIntoView({block: "center"});
    };
  }
  const axis = node("div", "", graph);
  axis.className = "axis";
  node("span", "−100 · Challenges", axis);
  node("span", "0 · Mixed", axis);
  node("span", "+100 · Supports", axis);
}

el("analyse").onclick = async () => {
  const choice = el("claim-choice").value;
  activeClaim = choice === "custom" ? el("claim").value.trim() : choice;
  if (!activeClaim) return;
  directionFilter = "";
  el("assessment").hidden = false;
  el("active-claim").textContent = activeClaim;
  refresh();
  const ids = visible.filter(p => direction(p) === "pending").map(p => p.id);
  if (!ids.length) {
    el("finding-status").textContent = "All visible papers have been reviewed.";
    return;
  }
  await submit("/assess", {run_id: reportData.run_id, claim: activeClaim, ids});
};

function applyFindings(result) {
  for (const [id, finding] of Object.entries(result.findings)) assessment.set(id, finding);
  const failures = Object.values(result.findings).filter(f => f.error).length;
  el("finding-status").textContent = result.error || (failures
    ? (failures === 1 ? "One finding" : failures + " findings") + " could not be verified. Check the affected abstracts or retry the analysis."
    : "Local analysis complete. Check the quoted sentences against the abstracts.");
  refresh();
}
