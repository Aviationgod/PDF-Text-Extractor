"use strict";

// AI Mode. Uses the helpers in app.js, and api, saveCsv and problemText from ai.js.

const TYPE_NAMES = {
  OBLIGATION: "Obligation", RIGHT: "Right", PROHIBITION: "Prohibition",
  CONDITION: "Condition", DEFINITION: "Definition", PAYMENT: "Payment",
  LIABILITY: "Liability", OTHER: "Other term",
};
const VERDICT_NAMES = {
  CONTRACT_TERM: "Contract term", UNCERTAIN: "Please check",
  PASSING_MENTION: "Passing mention", NOT_ANALYSED: "Not checked yet",
  contents: "Contents line", heading: "Heading",
};
const REASONS = [
  ["PASSING_MENTION", "Passing mentions, according to the AI"],
  ["contents", "Table of contents"],
  ["heading", "Headings"],
  ["moved", "Set aside by you"],
];
const TABS = [["results", "Contract terms"], ["aside", "Set aside"], ["pending", "Not checked"]];
const MODE_HELP = {
  ai: "Shows where your keywords are used as contract terms.",
  manual: "Shows every keyword hit. No AI is used.",
};

const con = {};

function clearContract(runId) {
  Object.assign(con, {
    runId, plan: null, loading: false, verdicts: {}, analysed: false, jobId: null, busy: false,
    moved: new Map(), keyword: null, type: null, tab: "results", lastRun: "",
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

function showProblems(text) {
  $("problems").hidden = !text;
  $("problemList").textContent = text;
}

function contractReset(report) {
  if (con.jobId) api("/api/cancel", { job_id: con.jobId }).catch(() => {});
  clearContract(report.run_id);
  contractStatus("");
  showProblems("");
  $("bar").hidden = true;
  updatePanel();
}

// Show the panels for the chosen mode. Switching never sends anything.
function applyMode() {
  const mode = currentMode();
  const hits = lastReport && (lastReport.totals || {}).matches;
  $("modeHelp").textContent = MODE_HELP[mode];
  document.querySelectorAll("#modeSwitch button").forEach((button) =>
    button.classList.toggle("on", button.dataset.mode === mode));
  $("contractPanel").hidden = !(mode === "ai" && lastReport);
  $("aiPanel").hidden = !(mode === "manual" && hits);
  if (mode === "ai" && lastReport && !con.plan) loadPlan();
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
    if (!plan.clauses.some((clause) => !clause.rule)) con.tab = "aside";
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
  return "about " + plural(Math.round(seconds / 60), "minute");
}

function pendingIds() {
  return con.plan.clauses
    .filter((clause) => !clause.rule && statusOf(clause) === "NOT_ANALYSED")
    .map((clause) => clause.id);
}

// The headline says where things stand; the button says what happens next.
function updatePanel() {
  const plan = con.plan;
  const button = $("analyse");
  $("stop").hidden = !con.busy;
  button.disabled = !plan;
  $("contractNote").hidden = true;
  $("technical").textContent = "";
  if (!plan) {
    button.hidden = false;
    $("estimate").textContent = "Reading the clauses…";
    $("estimateSub").textContent = "";
    return;
  }

  const cost = plan.estimate;
  const candidates = plan.clauses.filter((clause) => !clause.rule).length;
  const pending = pendingIds().length;
  button.hidden = con.busy || !pending;
  button.textContent = con.analysed
    ? "Check the remaining " + pending
    : cost.to_analyse ? "Start analysis" : "Show saved results";

  let title;
  let sub;
  if (!plan.clauses.length) {
    title = "No keyword found";
    sub = "Try different words with Edit search.";
  } else if (!candidates) {
    title = "Nothing to analyse";
    sub = "Your keywords appear only in headings or contents lines.";
  } else if (con.busy) {
    title = "Checking your clauses";
    sub = "You can stop at any time. Finished work is kept.";
  } else if (con.analysed) {
    const terms = plan.clauses.filter((clause) => sectionOf(clause) === "results").length;
    title = plural(terms, "clause") + " to read";
    sub = (candidates - pending) + " of " + candidates + " checked" +
      (pending ? ". " + pending + " still to check." : ".");
  } else if (cost.to_analyse) {
    title = plural(cost.to_analyse, "clause") + " to check";
    sub = "Takes " + duration(cost.seconds) + ". Nothing is sent until you start." +
      (cost.set_aside_by_rule ? " " + cost.set_aside_by_rule + " headings and contents lines are skipped." : "");
  } else {
    title = "Your results are saved";
    sub = "These clauses were checked before, so nothing needs to be sent.";
  }
  if (!plan.providers.length) sub = "No API key found. Add one to the .env file to run an analysis.";
  $("estimate").textContent = title;
  $("estimateSub").textContent = sub;

  $("technical").textContent =
    (plan.providers.length ? "Service: " + plan.providers.join(", then ") + ". " : "") +
    "Estimate: " + plural(cost.requests, "request") + ", " + cost.tokens.toLocaleString("en-US") +
    " tokens. " + con.lastRun;

  const notes = [];
  if (cost.tokens > cost.tokens_per_day) {
    notes.push("This is more than one day's free allowance. The analysis will stop when it runs out. " +
      "Run the same file and keywords later to continue.");
  }
  const unread = (lastReport.documents || []).filter((doc) => doc.error ||
    (doc.warnings || []).some((w) => w.includes("native text") || w.includes("stopped after")));
  if (unread.length) {
    notes.push("Some pages or hits may be missing in " +
      unread.map((doc) => doc.file || doc.doc_id).join(", ") + ". Switch to Manual to see the notes.");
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
  showProblems("");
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
        const pausing = /pacing|waiting/.test(job.message);
        contractStatus(job.done + " of " + job.total + " checked, " + duration(seconds * share) +
          " left." + (pausing ? " Pausing to stay within the free limit." : ""));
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
    // Headline, button and results are all updated together, here.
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
  con.tab = "results";
  const all = Object.values(result.verdicts);
  const missed = all.filter((v) => v.verdict === "NOT_ANALYSED").length;
  const saved = all.filter((v) => v.cached).length;
  con.lastRun = "Last run: " + plural(result.requests, "request") + ", " + saved + " answers reused.";
  // A passing error that a retry got past is only a technical detail.
  if (!missed && result.problems.length) {
    con.lastRun += " Recovered from: " + result.problems.join(" | ");
  }
  updatePanel();
  contractStatus(
    missed
      ? (result.stopped ? "Stopped. " : "") + plural(missed, "clause") + " not checked yet. You can try them again."
      : "",
    missed > 0 && !result.stopped);
  showProblems(missed ? problemText(result).trim() : "");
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

function clauseRow(clause) {
  const section = sectionOf(clause);
  const verdict = con.verdicts[clause.id];
  const status = statusOf(clause);
  const row = document.createElement("article");
  row.className = "clause";

  const type = verdict && TYPE_NAMES[verdict.type];
  const meta = ['<span class="pill ' + status + '">' +
    escapeHtml(status === "CONTRACT_TERM" && type ? type : VERDICT_NAMES[status]) + "</span>"];
  if (verdict && verdict.binds) meta.push("<span>" + escapeHtml(verdict.binds) + "</span>");
  if ((lastReport.documents || []).length > 1) {
    meta.push("<span>" + escapeHtml(fileName(clause.doc_id)) + "</span>");
  }
  if (con.moved.has(clause.id)) meta.push("<span>Moved by you</span>");

  // Long clauses start folded, unless that would hide the first keyword.
  const long = clause.text.length > 380 && Math.min(...clause.hits.map((h) => h.start)) < 220;
  // The big label is the clause or section number; without one, the page.
  const own = clause.number || clause.section;
  const number = /^\d/.test(own) ? own : "";
  const where = clause.path.map(escapeHtml);
  if (clause.items.length) {
    where.push((clause.items.length > 1 ? "items " : "item ") + escapeHtml(clause.items.join(", ")));
  }
  row.innerHTML =
    '<div class="rail"><strong>' + escapeHtml(number || String(clause.page)) + "</strong><span>" +
    (number ? "page " + clause.page : "page") + "</span></div><div>" +
    '<div class="meta">' + meta.join("") + "</div>" +
    (where.length ? '<p class="where">' + where.join(" <i>›</i> ") + "</p>" : "") +
    '<p class="wording' + (long ? " clamp" : "") + '">' + marked(clause) + "</p>" +
    (long ? '<button type="button" class="more">Show full clause</button>' : "") +
    (verdict && verdict.summary ? '<p class="says"><b>AI</b>' + escapeHtml(verdict.summary) + "</p>" : "") +
    (verdict && clause.trimmed ? '<p class="says">The AI saw only parts of this long clause.</p>' : "") +
    "</div>";

  const more = row.querySelector(".more");
  if (more) {
    more.addEventListener("click", () => {
      const folded = row.querySelector(".wording").classList.toggle("clamp");
      more.textContent = folded ? "Show full clause" : "Show less";
    });
  }
  if (section !== "pending") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn small move";
    button.textContent = con.moved.has(clause.id)
      ? "Undo move"
      : section === "aside" ? "Move to results" : "Set aside";
    button.addEventListener("click", () => {
      if (con.moved.has(clause.id)) con.moved.delete(clause.id);
      else con.moved.set(clause.id, section === "aside" ? "results" : "aside");
      updatePanel();
      renderResults();
    });
    row.querySelector(".meta").appendChild(button);
  }
  return row;
}

function sheet(clauses, emptyText) {
  const box = document.createElement("div");
  box.className = "sheet";
  if (!clauses.length) box.innerHTML = '<p class="sheet-note">' + escapeHtml(emptyText) + "</p>";
  clauses.forEach((clause) => box.appendChild(clauseRow(clause)));
  return box;
}

function renderContract(results) {
  if (!con.plan || !con.plan.clauses.length) return;
  const clauses = con.plan.clauses;
  const nothingToCheck = !clauses.some((clause) => !clause.rule);
  // Before an analysis there is only one thing to do, so show nothing else.
  if (!con.analysed && !con.moved.size && !nothingToCheck) return;

  const typeOf = (clause) => (con.verdicts[clause.id] || {}).type;
  const shown = clauses.filter((c) => !con.keyword || keywordsOf(c).includes(con.keyword));
  const inSection = (name) => shown.filter((c) => sectionOf(c) === name);
  if (con.tab === "pending" && !clauses.some((c) => sectionOf(c) === "pending")) con.tab = "results";

  const top = document.createElement("div");
  top.className = "toolbar";
  const tabs = document.createElement("div");
  tabs.className = "segmented";
  tabs.id = "resultTabs";
  TABS.forEach(([name, label]) => {
    if (name === "pending" && !clauses.some((c) => sectionOf(c) === "pending")) return;
    const tab = document.createElement("button");
    tab.type = "button";
    tab.id = "tab-" + name;
    tab.className = con.tab === name ? "on" : "";
    tab.innerHTML = label + "<b>" + inSection(name).length + "</b>";
    tab.addEventListener("click", () => { con.tab = name; renderResults(); });
    tabs.appendChild(tab);
  });
  const download = document.createElement("button");
  download.type = "button";
  download.className = "btn";
  download.id = "exportClauses";
  download.textContent = "Export CSV";
  download.addEventListener("click", exportClauses);
  top.append(tabs, download);
  results.appendChild(top);

  const filters = document.createElement("div");
  filters.className = "toolbar sub";
  const chips = document.createElement("div");
  chips.className = "chips";
  Array.from(new Set(clauses.flatMap(keywordsOf))).forEach((word) => {
    const count = clauses.filter((c) => sectionOf(c) === con.tab && keywordsOf(c).includes(word)).length;
    chips.appendChild(chip(word, count, word === con.keyword, () => {
      con.keyword = word === con.keyword ? null : word;
      renderResults();
    }));
  });
  filters.appendChild(chips);
  const types = Object.keys(TYPE_NAMES).filter((t) =>
    clauses.some((c) => sectionOf(c) === "results" && typeOf(c) === t));
  if (con.tab === "results" && types.length > 1) {
    const select = document.createElement("select");
    select.id = "typeFilter";
    select.setAttribute("aria-label", "Type of term");
    select.innerHTML = '<option value="">All types</option>' +
      types.map((t) => '<option value="' + t + '">' + TYPE_NAMES[t] + "</option>").join("");
    select.value = con.type || "";
    select.addEventListener("change", () => { con.type = select.value || null; renderResults(); });
    filters.appendChild(select);
  }
  results.appendChild(filters);

  if (con.tab === "aside") {
    const some = inSection("aside");
    if (!some.length) results.appendChild(sheet([], "Nothing has been set aside."));
    REASONS.forEach(([reason, label]) => {
      const group = some.filter((c) => (con.moved.has(c.id) ? "moved" : statusOf(c)) === reason);
      if (!group.length) return;
      const box = sheet(group, "");
      box.insertAdjacentHTML("afterbegin", '<h3 class="group-title">' + label + " (" + group.length + ")</h3>");
      results.appendChild(box);
    });
  } else if (con.tab === "pending") {
    results.appendChild(sheet(inSection("pending"), "Everything has been checked."));
  } else {
    results.appendChild(sheet(
      inSection("results").filter((c) => !con.type || typeOf(c) === con.type),
      "No contract terms here. Look under Set aside to double-check."));
  }
}

function exportClauses() {
  const places = { results: "contract terms", aside: "set aside", pending: "not checked" };
  const rows = [["file", "page", "clause", "location", "list_items", "keywords", "section", "verdict", "type",
    "binds", "ai_summary", "moved_by_user", "clause_text", "model"]];
  con.plan.clauses.forEach((clause) => {
    const verdict = con.verdicts[clause.id] || {};
    const status = statusOf(clause);
    rows.push([fileName(clause.doc_id), clause.page, clause.number || clause.section,
      clause.path.join(" > "), clause.items.join(" "),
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
document.querySelectorAll("#modeSwitch button").forEach((button) =>
  button.addEventListener("click", () => {
    document.querySelector('input[name="mode"][value="' + button.dataset.mode + '"]').checked = true;
    applyMode();
  }));
renderKeywords();
$("modeHelp").textContent = MODE_HELP[currentMode()];
