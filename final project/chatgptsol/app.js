"use strict";
const el = id => document.getElementById(id);
const token = document.querySelector('meta[name="session"]').content;
const demo = () => document.querySelector('[name="mode"]:checked').value === "demo";
let sampleTopic;

const services = ["scholar", "openalex"];
const keyStatus = {};
let updatingKeys = false;

function showKeyStatus(states, enteringLive) {
  Object.assign(keyStatus, states);
  const configured = services.every(name => keyStatus[name]?.saved || keyStatus[name]?.environment);
  const panel = el("credential");
  panel.querySelector("summary").hidden = !configured;
  if (!configured || enteringLive) panel.open = !configured;
  const count = services.filter(name => keyStatus[name]?.saved).length;
  el("key-count").textContent = count ? " · " + count + " saved" : "";
  for (const [name, state] of Object.entries(states)) {
    const saved = state.saved === null ? "Saved key unavailable." :
      state.saved ? "Saved on this computer." : "No saved key.";
    el(name + "-status").textContent = saved + (state.environment ? " Environment key takes priority." : "");
    el(name + "-forget").hidden = state.saved === false;
  }
}

async function updateKeys(action, service, enteringLive = false) {
  if (updatingKeys) return;
  updatingKeys = true;
  el("key-error").textContent = "";
  const data = {action, service};
  if (action === "save") data.key = el(service + "-key").value;
  if (service) el(service + "-key").readOnly = true;
  const buttons = el("credential").querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  try {
    showKeyStatus(await request("/keys", data), enteringLive);
    if (service) {
      el(service + "-key").value = "";
      el(service + "-key").focus();
    }
  } catch (error) {
    el("credential").open = true;
    el("credential").querySelector("summary").hidden = true;
    el("key-error").textContent = error.message;
  } finally {
    updatingKeys = false;
    if (service) el(service + "-key").readOnly = false;
    for (const name of services) {
      el(name + "-forget").disabled = false;
      el(name + "-save").disabled = !el(name + "-key").value.trim();
    }
  }
}

for (const name of services) {
  const field = el(name + "-key");
  field.oninput = () => {
    el(name + "-save").disabled = updatingKeys || !field.value.trim();
  };
  el(name + "-save").onclick = () => updateKeys("save", name);
  el(name + "-forget").onclick = () => updateKeys("forget", name);
}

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
  if (!demo()) updateKeys("status", undefined, true);
  el("notice").textContent = demo()
    ? "Try a fixed set of 12 arXiv papers. The demo uses local MiniLM scores, prepared questions and abstract excerpts. Each attempt reuses the sample."
    : "Llama 3.2 runs locally through Ollama. Only the selected sources receive search terms after approval.";
}

function addQuestion(text = "") {
  const row = node("div", "", el("questions"));
  row.className = "question";
  const label = node("label", "", row);
  const title = node("span", "", label);
  const field = node("textarea", "", label);
  field.rows = 2;
  field.maxLength = 600;
  field.value = text;
  field.required = true;
  if (demo()) {
    const remove = node("button", "Remove", row);
    remove.type = "button";
    remove.className = "secondary";
    remove.onclick = () => {
      row.remove();
      renumber();
      el("add").focus();
    };
  }
  renumber();
  if (!text) field.focus();
}

function renumber() {
  const rows = document.querySelectorAll(".question");
  rows.forEach((row, i) => {
    row.querySelector("span").textContent = "Question " + (i + 1);
    row.querySelector("button")?.setAttribute("aria-label", "Remove question " + (i + 1));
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
        topic: el("topic").value.trim(), demo: demo(),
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
  if (updatingKeys && path === "/approve") {
    showError("Wait for the API key update to finish, then approve the search.");
    return;
  }
  const result = await run(path, details);
  if (!result) return;
  if (path === "/plan") {
    reviewPlan(result);
    return;
  }
  el("setup").hidden = el("plan").hidden = true;
  el("scholar-key").value = "";
  el("openalex-key").value = "";
  el("results").hidden = false;
  render(result);
  el("results").querySelector("h2").focus();
}

function reviewPlan(questions) {
  el("questions").replaceChildren();
  questions.forEach(addQuestion);
  el("sources").hidden = demo();
  el("add").hidden = el("demo-cutoff").hidden = el("cutoff").disabled = !demo();
  el("ranking-note").textContent = demo()
    ? "Papers must reach the demo cutoff."
    : "All distinct papers with a title and abstract are ranked by similarity to the question.";
  el("plan").hidden = false;
  el("plan").querySelector("h2").focus();
}

el("manual").onclick = () => {
  if (!el("topic").value.trim()) {
    showError("Enter a research topic first.");
    return;
  }
  el("error").textContent = "";
  reviewPlan(["", "", ""]);
  el("questions").querySelector("textarea").focus();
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
    approved: true,
    questions: Array.from(document.querySelectorAll(".question textarea"), f => f.value),
    sources: demo() ? [] : Array.from(document.querySelectorAll("#source-options input:checked"), input => input.value),
    ...(demo() ? {cutoff: Number(el("cutoff").value)} : {}),
    limit: Number(el("limit").value)
  });
};

function render(report) {
  const folder = "reports/" + report.run_id + "/";
  el("saved").textContent = (report.demo ? "Offline sample" : "Live search") +
    (report.demo ? " · Cutoff " + report.cutoff : " · Ranked by similarity") + " · Verified files saved in " + folder;
  el("md").href = folder + "report.md";
  el("json").href = folder + "report.json";
  node("h3", report.topic, el("report"));
  for (const q of report.questions) {
    const section = node("article", "", el("report"));
    node("h3", q.id + " · " + q.approved, section);
    const count = q.ranked_ids.length;
    const status = node("p", count + (count === 1 ? " ranked paper" : " ranked papers") +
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
    const audit = node("details", "", section);
    node("summary", "All retrieval records (" + q.records.length + ")", audit);
    for (const r of q.records) {
      const score = r.score === null ? "Unscored" : r.score.toFixed(4);
      node("p", [r.id, r.source, score, r.decision, r.title].join(" · "), audit);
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
  if (excerpts) warnings.push("Some summaries use abstract excerpts because local Llama could not produce a summary.");
  if (warnings.length) node("p", warnings.join(" "), el("saved").parentElement).className = "gap";
  el("status").textContent = "Storage verified both files.";
}

el("restart").onclick = () => location.reload();
el("credential").ontoggle = () => {
  if (el("credential").open && !el("credential").querySelector("summary").hidden) updateKeys("status");
};
el("inputs").oninput = event => {
  if (!el("credential").contains(event.target)) el("plan").hidden = true;
};
document.querySelectorAll('[name="mode"]').forEach(radio => radio.onchange = changeMode);
el("inputs").disabled = true;
request("/config").then(config => {
  sampleTopic = config.topic;
  el("scholar-key").disabled = !config.scholar_key_supported;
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
  if (!config.questions_only || !config.local_model || !config.sources || !config.saved_keys) {
    el("inputs").disabled = true;
    showError("This tab is connected to an older server. Run Start.cmd, keep its console open and use the new window or the address shown in the console.");
  }
}).catch(error => showError("Loading the workspace · " + error.message));
