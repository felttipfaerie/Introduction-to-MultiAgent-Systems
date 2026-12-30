"use strict";
const el = id => document.getElementById(id);
const token = document.querySelector('meta[name="session"]').content;
const demo = () => document.querySelector('[name="mode"]:checked').value === "demo";
let sampleTopic;

function node(tag, text, parent) {
  const item = document.createElement(tag);
  item.textContent = text;
  parent.append(item);
  return item;
}

function changeMode() {
  el("topic").readOnly = demo();
  el("topic").value = demo() ? sampleTopic : "";
  el("credential").hidden = el("manual").hidden = demo();
  el("compare").checked = false;
  el("approve").textContent = "Approve plan and search";
  el("notice").textContent = demo()
    ? "Try a fixed set of 12 arXiv papers. The demo uses local MiniLM scores, prepared questions and abstract excerpts. Each attempt reuses the sample."
    : "Groq receives the topic and candidate abstracts for screening when a key is available. Ollama can run locally. Only the sources you select receive search terms after approval.";
}

function addQuestion(item = "") {
  const text = typeof item === "string" ? item : item.question;
  const row = node("div", "", el("questions"));
  row.className = "question";
  const label = node("label", "", row);
  const title = node("span", "", label);
  const field = node("textarea", "", label);
  field.rows = 2;
  field.maxLength = 600;
  field.value = text;
  field.required = true;
  const remove = node("button", "Remove", row);
  remove.type = "button";
  remove.className = "secondary";
  remove.onclick = () => {
    row.remove();
    renumber();
    el("add").focus();
  };
  if (!demo()) {
    const criteria = node("div", "", row);
    criteria.className = "criteria";
    ["Population or setting", "Exposure or method", "Outcome"].forEach((name, i) => {
      const label = node("label", name, criteria);
      const input = node("input", "", label);
      input.type = "text";
      input.maxLength = 250;
      input.required = true;
      input.value = item.criteria?.[i] || "";
      input.placeholder = "Required concept";
    });
  }
  renumber();
  if (!text) field.focus();
}

function renumber() {
  const rows = document.querySelectorAll(".question");
  rows.forEach((row, i) => {
    row.querySelector("span").textContent = "Question " + (i + 1);
    row.querySelector("button").setAttribute("aria-label", "Remove question " + (i + 1));
  });
  el("approve").disabled = !rows.length;
}

const recovery = "Check that the Start.cmd window is still open. If it closed, run Start.cmd and use the new window.";
let pending = null;

async function request(path, data) {
  const options = {signal: AbortSignal.timeout(15000)};
  if (data) {
    options.method = "POST";
    options.headers = {"Content-Type": "application/json", "X-Session": token};
    options.body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    const message = error.name === "TimeoutError"
      ? "The local app took more than 15 seconds to respond."
      : "The browser lost its connection to the local app.";
    throw new Error(message + " " + recovery, {cause: error});
  }
  if (response.status === 403) {
    throw new Error("This window belongs to an earlier session. Reload the page to connect to the current session.");
  }
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error("The local app returned an unreadable response (HTTP " + response.status + "). " + recovery);
  }
  if (result.error) throw new Error(result.error);
  if (!response.ok) throw new Error("The local app returned HTTP " + response.status + ". " + recovery);
  return result;
}

function showError(message) {
  el("error").textContent = message;
  el("error").focus();
}

async function run(path, details) {
  el("error").textContent = "";
  el("reconnect").hidden = true;
  el("inputs").disabled = el("review").disabled = true;
  el("progress").hidden = false;
  const planning = path === "/plan";
  const stage = planning ? "Preparing questions" : "Starting the approved search";
  const resume = pending !== null;
  if (!resume) {
    el("log").replaceChildren();
    el("status").textContent = stage + "…";
  }
  el("progress").querySelector("h2").focus();
  try {
    if (!resume) {
      const {id} = await request(path, {
        topic: el("topic").value.trim(), demo: demo(), key: demo() ? "" : el("key").value,
        scholar_key: path === "/approve" && !demo() ? el("scholar-key").value : "",
        openalex_key: path === "/approve" && !demo() ? el("openalex-key").value : "", ...details
      });
      pending = {id, path, count: 0};
    }
    while (true) {
      const job = await request("/status", {id: pending.id});
      for (const event of job.events.slice(pending.count)) {
        const description = typeof event === "string" ? event :
          [event.question_id, event.sender + " → " + event.receiver, event.detail].join(" · ");
        el("status").textContent = description;
        node("li", description, el("log"));
      }
      pending.count = job.events.length;
      if (job.done) {
        pending = null;
        if (job.error) throw new Error(job.error);
        el("progress").hidden = true;
        return job.result;
      }
      await new Promise(resolve => setTimeout(resolve, 600));
    }
  } catch (error) {
    const interrupted = pending && error.cause;
    if (interrupted) {
      el("reconnect").hidden = false;
      showError((planning ? "Checking the question plan" : "Checking search progress") +
        " · " + error.message + " If the server is still running, choose Reconnect to check the same run.");
    } else {
      pending = null;
      showError(stage + " · " + error.message);
    }
    el("progress").querySelector("details").open = true;
  } finally {
    el("review").disabled = el("inputs").disabled = pending !== null;
  }
}

async function submit(path, details) {
  const result = await run(path, details);
  if (!result) return;
  if (path === "/plan") {
    review(result);
    return;
  }
  el("setup").hidden = el("plan").hidden = true;
  el("key").value = "";
  el("scholar-key").value = "";
  el("openalex-key").value = "";
  el("results").hidden = false;
  render(result);
  el("results").querySelector("h2").focus();
}

function review(questions) {
  el("questions").replaceChildren();
  questions.forEach(addQuestion);
  el("criteria-help").hidden = el("sources").hidden = el("comparison").hidden = demo();
  el("plan").hidden = false;
  el("plan").querySelector("h2").focus();
}

el("manual").onclick = () => {
  if (!el("topic").value.trim()) {
    el("topic").focus();
    showError("Enter a research topic first.");
    return;
  }
  el("error").textContent = "";
  review([el("topic").value.trim()]);
};
el("compare").onchange = () => {
  el("approve").textContent = el("compare").checked ? "Approve and compare models" : "Approve plan and search";
};
el("reconnect").onclick = () => submit(pending.path);
el("setup").onsubmit = event => {
  event.preventDefault();
  submit("/plan", {});
};
el("add").onclick = () => addQuestion();
el("plan").onsubmit = event => {
  event.preventDefault();
  submit("/approve", {
    approved: true, compare: !demo() && el("compare").checked, questions: Array.from(document.querySelectorAll(".question textarea"), f => f.value),
    sources: demo() ? [] : Array.from(document.querySelectorAll("#source-options input:checked"), input => input.value),
    criteria: Array.from(document.querySelectorAll(".criteria"), group =>
      Array.from(group.querySelectorAll("input"), input => input.value)),
    cutoff: Number(el("cutoff").value), limit: Number(el("limit").value)
  });
};

function showChecks(paper, question, parent) {
  if (!paper.checks) return;
  const list = node("ul", "", parent);
  for (const [i, check] of paper.checks.entries()) {
    const quote = check.quote ? "“" + check.quote + "”" : "No supporting quote";
    node("li", [question.criteria[i], check.status, quote, check.reason].join(" · "), list);
  }
  node("small", "Screening · " + paper.screening_method, parent);
}

function renderComparison(report, folder) {
  const metrics = report.metrics;
  el("results").querySelector("h2").textContent = report.incomplete ? "Incomplete comparison" : "Model comparison";
  el("saved").textContent = "Verified files saved in " + folder;
  el("md").hidden = el("report-note").hidden = true;
  el("pdf").hidden = false;
  el("pdf").href = folder + "comparison.pdf";
  el("json").href = folder + "comparison.json";
  const section = el("report");
  node("h3", report.topic, section);
  node("p", metrics.retrieved + " records retrieved · " + metrics.candidates + " scorable candidates · " +
    report.wall_seconds.toFixed(2) + " s elapsed", section);
  for (const [model, label] of Object.entries(report.labels)) {
    const stats = metrics.models[model];
    node("h3", label, section);
    node("p", stats.distinct + " distinct qualifying papers · " + stats.summaries + " summaries · " +
      (stats.screen_seconds + stats.summary_seconds).toFixed(2) + " s model time", section);
  }
  for (const failure of metrics.failures) node("p", failure, section).className = "gap";
  if (!metrics.paired) node("p", "No paired decisions. Check the paper searches in the PDF.", section).className = "gap";
  else node("p", metrics.agreed + " of " + metrics.paired + " model decisions matched. Both included " +
    metrics.both + " papers across questions.", section);
  el("progress").hidden = false;
  el("progress").querySelector("h2").textContent = "Run log";
  el("status").textContent = "Storage verified both files.";
}

function render(report) {
  const folder = "reports/" + report.run_id + "/";
  if (report.metrics) {
    renderComparison(report, folder);
    return;
  }
  el("saved").textContent = (report.demo ? "Offline sample" : "Live search") +
    " · Cutoff " + report.cutoff + " · Verified files saved in " + folder;
  el("md").href = folder + "report.md";
  el("json").href = folder + "report.json";
  node("h3", report.topic, el("report"));
  for (const q of report.questions) {
    const section = node("article", "", el("report"));
    node("h3", q.id + " · " + q.approved, section);
    if (q.criteria?.length) node("p", "Required · " + q.criteria.join(" · "), section);
    const status = node("p", q.ranked_ids.length + " qualifying papers" +
      (q.gap ? " · Evidence gap" : ""), section);
    if (q.gap) status.className = "gap";
    for (const attempt of q.attempts) {
      node("p", "Attempt " + attempt.number + " · " + attempt.wording, section);
      for (const call of attempt.searches) {
        const result = call.reused_from ? "Reused attempt " + call.reused_from + " · " + call.count + " records"
          : call.error || call.count + " records";
        const info = node("small", call.source + " · " + result +
          " · " + (call.elapsed_seconds ?? "—") + " s · " + call.query, section);
        if (call.error) info.className = "gap";
      }
    }
    for (const id of q.ranked_ids) {
      const paper = q.records.find(r => r.id === id);
      const card = node("div", "", section);
      card.className = "paper";
      const link = node("a", paper.title, card);
      link.href = paper.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      node("small", [paper.source, paper.year || "Undated", paper.score.toFixed(4), paper.method].join(" · "), card);
      node("p", paper.summary, card);
      const abstract = node("details", "", card);
      node("summary", "Original abstract", abstract);
      node("p", paper.abstract, abstract);
    }
    const review = q.records.filter(r => r.decision === "Needs review");
    if (review.length) {
      const list = node("details", "", section);
      node("summary", "Needs review (" + review.length + ") · excluded from the count", list);
      for (const paper of review) {
        const link = node("a", paper.title, node("p", "", list));
        link.href = paper.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        showChecks(paper, q, list);
      }
    }
    const audit = node("details", "", section);
    node("summary", "All scores and exclusions (" + q.records.length + ")", audit);
    for (const r of q.records) {
      const score = r.score === null ? "Unscored" : r.score.toFixed(4);
      node("p", [r.id, r.source, score, r.decision, r.title].join(" · "), audit);
      showChecks(r, q, audit);
    }
  }
  el("progress").hidden = false;
  el("progress").querySelector("h2").textContent = "Run log";
  const failed = report.questions.flatMap(q => q.attempts.flatMap(a => a.searches.filter(s => s.error)));
  const excerpts = report.questions.some(q => q.records.some(r => r.method?.includes("LLM unavailable")));
  const warnings = [];
  if (failed.length) {
    const names = [...new Set(failed.map(s => s.source))].join(", ");
    warnings.push("Search coverage was incomplete (" + names + "). Check the affected attempts below before interpreting gaps.");
    if (failed.some(s => s.source === "Semantic Scholar" && s.error.includes("429"))) {
      warnings.push("Semantic Scholar limited requests. Check the wait time on the affected search before retrying.");
    }
  }
  if (excerpts) warnings.push("Some summaries use abstract excerpts because the language models were unavailable.");
  if (warnings.length) node("p", warnings.join(" "), el("saved").parentElement).className = "gap";
  el("status").textContent = "Storage verified both files.";
}

el("restart").onclick = () => location.reload();
el("inputs").oninput = () => { el("plan").hidden = true; };
document.querySelectorAll('[name="mode"]').forEach(radio => radio.onchange = changeMode);
el("inputs").disabled = true;
request("/config").then(config => {
  sampleTopic = config.topic;
  el("scholar-key").disabled = !config.scholar_key_supported;
  el("scholar-note").hidden = !!config.scholar_key_supported;
  changeMode();
  el("inputs").disabled = false;
  for (const name of config.sources || []) {
    const label = node("label", "", el("source-options"));
    const box = node("input", "", label);
    box.type = "checkbox";
    box.checked = true;
    box.value = name;
    label.append(" " + name);
  }
  if (!config.screening_supported || !config.sources || !config.comparison_supported) {
    el("inputs").disabled = true;
    showError("This tab is connected to an older server. Run Start.cmd, keep its console open and use the new window or the address shown in the console.");
  }
}).catch(error => showError("Loading the workspace · " + error.message));
