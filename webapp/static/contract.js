"use strict";

// AI Mode. Uses $, escapeHtml, renderResults and lastReport from the page,
// and api, csvCell, saveCsv and problemText from ai.js.

const TYPE_NAMES = {
  OBLIGATION: "Obligation", RIGHT: "Right", PROHIBITION: "Prohibition",
  CONDITION: "Condition", DEFINITION: "Definition", PAYMENT: "Payment",
  LIABILITY: "Liability", OTHER: "Other term",
};
const VERDICT_NAMES = {
  CONTRACT_TERM: "Contract term", UNCERTAIN: "Uncertain, please check",
  PASSING_MENTION: "Passing mention", NOT_ANALYSED: "Not yet analysed",
};
const REASONS = [
  ["PASSING_MENTION", "Passing mention (AI)"],
  ["contents", "Table of contents (rule)"],
  ["heading", "Heading (rule)"],
  ["moved", "Set aside by you"],
];

const con = {};

function clearContract(runId) {
  Object.assign(con, {
    runId, plan: null, loading: false, verdicts: {}, analysed: false, jobId: null, busy: false,
    moved: new Map(), keyword: null, type: null,
    open: { results: true, aside: false, pending: false },
  });
}
clearContract(null);

function currentMode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

function contractStatus(text, isError) {
  const status = $("contractStatus");
  status.textContent = text || "";
  status.className = "status" + (isError ? " error" : "");
}

function contractReset(report) {
  if (con.jobId) api("/api/cancel", { job_id: con.jobId }).catch(() => {});
  clearContract(report.run_id);
  contractStatus("");
  $("bar").hidden = true;
  updatePanel();
}

// Show the panels for the chosen mode. Switching never sends anything.
function applyMode() {
  const aiMode = currentMode() === "ai";
  const hits = lastReport && (lastReport.totals || {}).matches;
  $("contractPanel").hidden = !(aiMode && lastReport);
  $("aiPanel").hidden = !(!aiMode && hits);
  if (aiMode && lastReport && !con.plan) loadPlan();
  renderResults();
}

async function loadPlan() {
  const runId = con.runId;
  if (!runId || con.loading) return;
  con.loading = true;
  try {
    const plan = await api("/api/contract/plan", { run_id: runId });
    if (runId !== con.runId) return;
    con.plan = plan;
    updatePanel();
    if (currentMode() === "ai") renderResults();
  } catch (error) {
    if (runId === con.runId) contractStatus(error.message || String(error), true);
  } finally {
    if (runId === con.runId) con.loading = false;
  }
}

function duration(seconds) {
  if (seconds < 60) return "under a minute";
  return "about " + Math.round(seconds / 60) + " minute(s)";
}

function pendingIds() {
  return con.plan.clauses
    .filter((clause) => !clause.rule && statusOf(clause) === "NOT_ANALYSED")
    .map((clause) => clause.id);
}

function updatePanel() {
  const plan = con.plan;
  const button = $("analyse");
  button.disabled = con.busy || !plan;
  $("stop").hidden = !con.busy;
  $("contractNote").hidden = true;
  if (!plan) {
    $("estimate").textContent = "";
    return;
  }
  $("contractProviders").textContent = plan.providers.length
    ? "Using: " + plan.providers.join(", then ")
    : "No API key found yet. Add one to the .env file.";

  const cost = plan.estimate;
  const pending = pendingIds().length;
  button.hidden = !pending;
  button.textContent = con.analysed
    ? "Analyse the remaining " + pending
    : cost.to_analyse ? "Start analysis" : "Show saved results";
  $("estimate").textContent = !cost.clauses
    ? "No keyword was found, so there is nothing to analyse."
    : cost.clauses + " clause(s) contain your keywords: " + cost.set_aside_by_rule +
      " set aside by rules, " + cost.saved + " already saved, " + cost.to_analyse + " to analyse" +
      (cost.to_analyse
        ? " (about " + cost.requests + " request(s), " + cost.tokens.toLocaleString("en-US") +
          " tokens, " + duration(cost.seconds) + ")."
        : ". Nothing needs to be sent.");

  const notes = [];
  if (cost.tokens > cost.tokens_per_day) {
    notes.push("This is more than the daily allowance of about " +
      cost.tokens_per_day.toLocaleString("en-US") + " tokens. The analysis will stop when it runs out. " +
      "Finished clauses are saved: run the same PDF and keywords again later to continue.");
  }
  const unread = (lastReport.documents || []).filter((doc) => doc.error ||
    (doc.warnings || []).some((w) => w.includes("native text") || w.includes("stopped after")));
  if (unread.length) {
    notes.push("Some pages or hits may be missing in: " +
      unread.map((doc) => doc.file || doc.doc_id).join(", ") + ". Check the notes in Manual Mode.");
  }
  $("contractNote").textContent = notes.join(" ");
  $("contractNote").hidden = !notes.length;
}

async function analyse() {
  if (con.busy || !con.plan) return;
  const runId = con.runId;
  const body = { run_id: runId };
  if (con.analysed) body.only = pendingIds();
  const seconds = con.plan.estimate.seconds;
  con.busy = true;
  updatePanel();
  contractStatus("Starting…");
  const bar = $("bar");
  bar.hidden = false;
  bar.value = 0;
  try {
    let job = await api("/api/contract/analyse", body);
    if (runId !== con.runId) {
      api("/api/cancel", { job_id: job.job_id }).catch(() => {});
      return;
    }
    con.jobId = job.job_id;
    let first = null;
    while (job.state === "running") {
      if (job.total) {
        if (first === null) first = job.done;
        bar.value = job.done / job.total;
        const share = (job.total - job.done) / Math.max(1, job.total - first);
        contractStatus("Analysed " + job.done + " of " + job.total + " clause(s), " +
          duration(seconds * share) + " left" + (job.message ? " (" + job.message + ")" : ""));
      }
      await new Promise((resolve) => setTimeout(resolve, 1000));
      job = await api("/api/job?id=" + encodeURIComponent(job.job_id));
      if (runId !== con.runId) return;
    }
    if (job.state === "cancelled") return contractStatus("Stopped.");
    if (job.state !== "finished") throw new Error(job.error || "the request failed");
    await refreshEstimate(runId);
    if (runId === con.runId) finishAnalysis(job.result);
  } catch (error) {
    if (runId === con.runId) contractStatus(error.message || String(error), true);
  } finally {
    // Panel, button and results are all updated together, here.
    if (runId === con.runId) {
      con.busy = false;
      con.jobId = null;
      bar.hidden = true;
      updatePanel();
      if (currentMode() === "ai") renderResults();
    }
  }
}

function finishAnalysis(result) {
  Object.entries(result.verdicts).forEach(([id, verdict]) => {
    const earlier = con.verdicts[id];
    if (verdict.verdict !== "NOT_ANALYSED" || !earlier) con.verdicts[id] = verdict;
  });
  con.analysed = true;
  const all = Object.values(result.verdicts);
  const missed = all.filter((v) => v.verdict === "NOT_ANALYSED").length;
  const saved = all.filter((v) => v.cached).length;
  contractStatus(
    (result.stopped ? "Stopped. " : "") + (all.length - missed) + " of " + all.length +
    " clause(s) analysed using " + result.requests + " request(s) this time, " + saved +
    " from saved answers." + (missed ? " " + missed + " not yet analysed." : "") +
    problemText(result), missed > 0 && !result.stopped);
  if (missed) con.open.pending = true;
}

async function refreshEstimate(runId) {
  const plan = await api("/api/contract/plan", { run_id: runId });
  if (runId === con.runId) con.plan = plan;
}

function statusOf(clause) {
  if (clause.rule) return clause.rule;
  const verdict = con.verdicts[clause.id];
  return verdict ? verdict.verdict : "NOT_ANALYSED";
}

function sectionOf(clause) {
  const moved = con.moved.get(clause.id);
  if (moved) return moved;
  const status = statusOf(clause);
  if (status === "CONTRACT_TERM" || status === "UNCERTAIN") return "results";
  return status === "NOT_ANALYSED" ? "pending" : "aside";
}

function fileName(docId) {
  const doc = (lastReport.documents || []).find((d) => d.doc_id === docId);
  return doc ? doc.file || doc.doc_id : docId;
}

function keywordsOf(clause) {
  return Array.from(new Set(clause.hits.map((hit) => hit.keyword)));
}

// The clause exactly as extracted, with the keyword hits marked.
function marked(clause) {
  let html = "";
  let at = 0;
  clause.hits.slice().sort((a, b) => a.start - b.start).forEach((hit) => {
    if (hit.end <= at) return;
    const start = Math.max(at, hit.start);
    html += escapeHtml(clause.text.slice(at, start)) +
      "<mark>" + escapeHtml(clause.text.slice(start, hit.end)) + "</mark>";
    at = hit.end;
  });
  return html + escapeHtml(clause.text.slice(at));
}

function clauseCard(clause) {
  const section = sectionOf(clause);
  const verdict = con.verdicts[clause.id];
  const status = statusOf(clause);
  const card = document.createElement("div");
  card.className = "clause";

  const where = [];
  where.push('<span class="tag ' + status + '">' + (VERDICT_NAMES[status] ||
    (status === "contents" ? "Table of contents" : "Heading")) + "</span>");
  if (verdict && TYPE_NAMES[verdict.type]) where.push("<b>" + TYPE_NAMES[verdict.type] + "</b>");
  if (verdict && verdict.binds) where.push("Binds: <b>" + escapeHtml(verdict.binds) + "</b>");
  where.push("Page <b>" + clause.page + "</b>");
  if (clause.number) where.push("Clause <b>" + escapeHtml(clause.number) + "</b>");
  if (clause.heading) where.push(escapeHtml(clause.heading));
  if ((lastReport.documents || []).length > 1) where.push(escapeHtml(fileName(clause.doc_id)));
  where.push("Keyword: " + escapeHtml(keywordsOf(clause).join(", ")));
  if (con.moved.has(clause.id)) where.push("moved by you");
  card.innerHTML =
    '<div class="where">' + where.map((part) => "<span>" + part + "</span>").join("") + "</div>" +
    "<blockquote>" + marked(clause) + "</blockquote>" +
    (verdict && verdict.summary ? '<p class="says">AI: ' + escapeHtml(verdict.summary) + "</p>" : "") +
    (verdict && clause.trimmed ? '<p class="says">Long clause: the AI saw only parts of it.</p>' : "");

  if (section !== "pending") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "move";
    button.textContent = con.moved.has(clause.id)
      ? "Undo move"
      : section === "aside" ? "Move to results" : "Set aside";
    button.addEventListener("click", () => {
      if (con.moved.has(clause.id)) con.moved.delete(clause.id);
      else con.moved.set(clause.id, section === "aside" ? "results" : "aside");
      renderResults();
    });
    card.querySelector(".where").appendChild(button);
  }
  return card;
}

function group(name, title, clauses) {
  const box = document.createElement("details");
  box.className = "group";
  box.id = "group-" + name;
  box.open = con.open[name];
  box.innerHTML = "<summary>" + title + " (" + clauses.length + ")</summary>";
  box.addEventListener("toggle", () => (con.open[name] = box.open));
  if (name === "aside") {
    REASONS.forEach(([reason, label]) => {
      const some = clauses.filter((c) => (con.moved.has(c.id) ? "moved" : statusOf(c)) === reason);
      if (!some.length) return;
      const head = document.createElement("h4");
      head.textContent = label + " (" + some.length + ")";
      box.appendChild(head);
      some.forEach((clause) => box.appendChild(clauseCard(clause)));
    });
  } else {
    clauses.forEach((clause) => box.appendChild(clauseCard(clause)));
  }
  return box;
}

function chipRow(values, active, onPick) {
  const row = document.createElement("div");
  row.className = "chips";
  values.forEach(([value, label, count]) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip" + (value === active ? " active" : "");
    chip.innerHTML = "<b>" + escapeHtml(label) + "</b> " + count;
    chip.addEventListener("click", () => onPick(value === active ? null : value));
    row.appendChild(chip);
  });
  return row;
}

function renderContract(results) {
  if (!con.plan) {
    results.innerHTML = '<div class="summary">Finding clauses…</div>';
    return;
  }
  const clauses = con.plan.clauses;
  if (!clauses.length) return;

  const bar = document.createElement("div");
  bar.className = "filters";
  bar.innerHTML = "<span>" + (con.analysed
    ? "Filter by keyword or type:"
    : "Not analysed yet. Switch to Manual Mode to see every raw hit.") + "</span>";
  const exportButton = document.createElement("button");
  exportButton.type = "button";
  exportButton.id = "exportClauses";
  exportButton.textContent = "Export all clauses (CSV)";
  exportButton.addEventListener("click", exportClauses);
  bar.appendChild(exportButton);

  const keywords = Array.from(new Set(clauses.flatMap(keywordsOf)));
  const keywordRow = chipRow(
    keywords.map((k) => [k, k, clauses.filter((c) => keywordsOf(c).includes(k)).length]),
    con.keyword, (value) => { con.keyword = value; renderResults(); });
  const typeOf = (c) => (con.verdicts[c.id] || {}).type;
  const typeRow = chipRow(
    Object.keys(TYPE_NAMES)
      .map((t) => [t, TYPE_NAMES[t],
        clauses.filter((c) => sectionOf(c) === "results" && typeOf(c) === t).length])
      .filter((entry) => entry[2]),
    con.type, (value) => { con.type = value; renderResults(); });
  [keywordRow, typeRow].forEach((row) => {
    row.style.flexBasis = "100%";
    bar.appendChild(row);
  });
  results.appendChild(bar);

  const shown = clauses.filter((c) => !con.keyword || keywordsOf(c).includes(con.keyword));
  const inSection = (name) => shown.filter((c) => sectionOf(c) === name);
  if (con.analysed || con.moved.size) {
    results.appendChild(group("results", "Contract terms and uncertain clauses",
      inSection("results").filter((c) => !con.type || typeOf(c) === con.type)));
  }
  if (inSection("pending").length) {
    results.appendChild(group("pending", "Not yet analysed", inSection("pending")));
  }
  results.appendChild(group("aside", "Set aside, please spot-check", inSection("aside")));
}

function exportClauses() {
  const places = { results: "results", aside: "set aside", pending: "not yet analysed" };
  const rows = [["file", "page", "clause", "heading", "keywords", "section", "verdict", "type",
    "binds", "ai_summary", "moved_by_user", "clause_text", "model"]];
  con.plan.clauses.forEach((clause) => {
    const verdict = con.verdicts[clause.id] || {};
    const status = statusOf(clause);
    rows.push([fileName(clause.doc_id), clause.page, clause.number, clause.heading,
      keywordsOf(clause).join("; "), places[sectionOf(clause)],
      VERDICT_NAMES[status] || status, TYPE_NAMES[verdict.type] || "", verdict.binds,
      verdict.summary, con.moved.has(clause.id) ? "yes" : "", clause.text, verdict.model]);
  });
  saveCsv(rows, "contract-clauses.csv");
}

$("analyse").addEventListener("click", analyse);
$("stop").addEventListener("click", () => {
  if (con.jobId) api("/api/cancel", { job_id: con.jobId }).catch(() => {});
});
document.querySelectorAll('input[name="mode"]').forEach((input) =>
  input.addEventListener("change", applyMode));
