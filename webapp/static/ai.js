"use strict";

// The AI relevance filter. Uses $, escapeHtml, renderResults and lastReport
// from the page's main script.

const LABELS = {
  DIRECTLY_RELEVANT: "Directly relevant",
  INDIRECTLY_RELEVANT: "Indirectly relevant",
  UNCERTAIN: "Uncertain",
  IRRELEVANT: "Irrelevant",
  NOT_CLASSIFIED: "Not classified",
};

const ai = {
  verdicts: null,
  shown: new Set(["DIRECTLY_RELEVANT", "INDIRECTLY_RELEVANT", "UNCERTAIN", "NOT_CLASSIFIED"]),
  suggestions: [],
  jobId: null,
  runId: null,
  used: null,   // the exact request behind the verdicts on screen
  busy: false,
};

function aiStatus(text, isError) {
  const status = $("aiStatus");
  status.textContent = text || "";
  status.className = "status" + (isError ? " error" : "");
}

function aiPasses(match) {
  if (!ai.verdicts) return true;
  const verdict = ai.verdicts[match.id];
  return !verdict || ai.shown.has(verdict.classification);
}

function aiCell(match) {
  if (!ai.verdicts) return "";
  const verdict = ai.verdicts[match.id];
  if (!verdict) return "<td></td>";
  const confidence = verdict.confidence === null ? "" : " &middot; " + verdict.confidence.toFixed(2);
  return (
    '<td class="verdict"><span class="tag ' + verdict.classification + '">' +
    LABELS[verdict.classification] + "</span>" + confidence +
    '<div class="ctx">' + escapeHtml(verdict.reason) + "</div>" +
    '<div class="ctx small">' + escapeHtml(verdict.model) + "</div></td>"
  );
}

function aiBar() {
  const counts = {};
  Object.keys(LABELS).forEach((label) => (counts[label] = 0));
  (lastReport.documents || []).forEach((doc) =>
    (doc.matches || []).forEach((match) => {
      if (activeKeyword !== null && match.keyword !== activeKeyword) return;
      const verdict = ai.verdicts[match.id];
      if (verdict) counts[verdict.classification] += 1;
    })
  );

  const bar = document.createElement("div");
  bar.className = "filters";
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
  bar.innerHTML = "<span><b>" + total + "</b> original hit(s). Show:</span>";
  Object.keys(LABELS).forEach((label) => {
    const wrap = document.createElement("label");
    wrap.innerHTML =
      '<input type="checkbox"' + (ai.shown.has(label) ? " checked" : "") + "> " +
      LABELS[label] + " <b>" + counts[label] + "</b>";
    wrap.querySelector("input").addEventListener("change", (event) => {
      if (event.target.checked) ai.shown.add(label);
      else ai.shown.delete(label);
      renderResults();
    });
    bar.appendChild(wrap);
  });
  const missed = unjudgedIds().length;
  if (missed) {
    const retry = barButton("Retry " + missed + " unjudged hit(s)", retryUnjudged);
    retry.id = "retry";
    retry.disabled = ai.busy;
    bar.appendChild(retry);
  }
  const download = barButton("Export all hits (CSV)", exportCsv);
  download.id = "export";
  bar.appendChild(download);

  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "link";
  clear.textContent = "remove AI filter";
  clear.addEventListener("click", () => {
    ai.verdicts = null;
    renderResults();
  });
  bar.appendChild(clear);
  bar.appendChild(settingsUsed());
  return bar;
}

function barButton(text, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  button.addEventListener("click", onClick);
  return button;
}

function settingsLines() {
  const used = ai.used;
  const lines = [["Topic", used.topic]];
  if (used.details.trim()) lines.push(["Extra instructions", used.details.trim()]);
  used.meanings.forEach((entry) => {
    if (!entry.wanted.length && !entry.unwanted.length) return;
    lines.push([
      entry.keyword,
      "ticked: " + (entry.wanted.join("; ") || "none") +
      (entry.unwanted.length ? " | not ticked: " + entry.unwanted.join("; ") : ""),
    ]);
  });
  if (!used.meanings.some((entry) => entry.wanted.length || entry.unwanted.length)) {
    lines.push(["Meanings", "none chosen; judged against the topic line"]);
  }
  return lines;
}

function settingsUsed() {
  const box = document.createElement("div");
  box.className = "used";
  const lines = settingsLines().map(([name, value]) =>
    "<li><b>" + escapeHtml(name) + "</b> " + escapeHtml(value) + "</li>");
  box.innerHTML =
    "Settings used for these labels: <b>" + escapeHtml(ai.used.topic) + "</b>" +
    "<details" + (ai.showUsed ? " open" : "") + "><summary>show all settings</summary><ul>" +
    lines.join("") + "</ul></details>";
  box.querySelector("details").addEventListener("toggle", (event) => {
    ai.showUsed = event.target.open;
  });
  return box;
}

function unjudgedIds() {
  return Object.keys(ai.verdicts || {}).filter(
    (id) => ai.verdicts[id].classification === "NOT_CLASSIFIED");
}

function csvCell(value) {
  let text = value === null || value === undefined ? "" : String(value);
  // Text from a PDF must not run as a spreadsheet formula.
  if (typeof value === "string" && /^[=+\-@\t\r]/.test(text)) text = "'" + text;
  return '"' + text.replace(/"/g, '""') + '"';
}

function buildCsv() {
  const rows = [["file", "page", "keyword", "found", "score", "context",
    "ai_label", "confidence", "reason", "model", "topic"]];
  (lastReport.documents || []).forEach((doc) =>
    (doc.matches || []).forEach((match) => {
      const verdict = ai.verdicts[match.id] || {};
      rows.push([doc.file || doc.doc_id, match.page, match.keyword, match.matched_form,
        match.score, match.context, verdict.classification, verdict.confidence,
        verdict.reason, verdict.model, ai.used.topic]);
    })
  );
  return rows;
}

function exportCsv() {
  saveCsv(buildCsv(), "keyword-hits-ai.csv");
}

function saveCsv(rows, name) {
  const text = rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
  // The leading mark makes Excel read the file as UTF-8.
  const blob = new Blob(["\ufeff" + text], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function aiReset(report) {
  ai.verdicts = null;
  ai.suggestions = [];
  ai.runId = report.run_id;
  $("meanings").innerHTML = "";
  $("topicFilter").open = false;
  aiStatus("");
  if (ai.jobId) cancelJob();
  const capped = (report.documents || []).some((doc) =>
    (doc.warnings || []).some((warning) => warning.includes("stopped after"))
  );
  $("capNote").hidden = !capped;
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    throw new Error((data && data.error) || "the server answered " + response.status);
  }
  return data;
}

function setBusy(busy) {
  ai.busy = busy;
  const retry = $("retry");
  if (retry) retry.disabled = busy;
  $("suggest").disabled = busy;
  $("classify").disabled = busy;
  $("cancel").hidden = !busy;
}

function cancelJob() {
  if (ai.jobId) api("/api/cancel", { job_id: ai.jobId }).catch(() => {});
}

// Start a background request and wait for it; null if it was abandoned.
async function runJob(path, body, describe) {
  const runId = ai.runId;
  setBusy(true);
  aiStatus("Starting…");
  try {
    let job = await api(path, body);
    ai.jobId = job.job_id;
    while (job.state === "running") {
      aiStatus(describe(job) + (job.message ? " (" + job.message + ")" : ""));
      await new Promise((resolve) => setTimeout(resolve, 1000));
      job = await api("/api/job?id=" + encodeURIComponent(job.job_id));
    }
    if (runId !== ai.runId) return null;
    if (job.state === "cancelled") {
      aiStatus("Cancelled. Hits already judged are saved for next time.");
      return null;
    }
    if (job.state !== "finished") throw new Error(job.error || "the request failed");
    return job.result;
  } catch (error) {
    aiStatus(error.message || String(error), true);
    return null;
  } finally {
    ai.jobId = null;
    setBusy(false);
  }
}

function renderMeanings() {
  const box = $("meanings");
  box.innerHTML = "";
  ai.suggestions.forEach((entry, index) => {
    const group = document.createElement("fieldset");
    group.innerHTML =
      "<legend>How is <b>" + escapeHtml(entry.keyword) + "</b> used? (" + entry.hits + " hits)</legend>" +
      (entry.meanings.length
        ? entry.meanings
            .map((meaning, number) =>
              '<label><input type="checkbox" data-keyword="' + index + '" data-meaning="' + number + '"' +
              (meaning.matches_topic ? " checked" : "") + "> <span>" + escapeHtml(meaning.label) +
              '<span class="ctx">' + escapeHtml(meaning.example) + "</span></span></label>")
            .join("")
        : '<p class="ctx">No suggestions; these hits will be judged against your topic line.</p>');
    box.appendChild(group);
  });
}

function chosenMeanings() {
  return ai.suggestions.map((entry, index) => {
    const wanted = [];
    const unwanted = [];
    entry.meanings.forEach((meaning, number) => {
      const input = $("meanings").querySelector(
        'input[data-keyword="' + index + '"][data-meaning="' + number + '"]');
      (input.checked ? wanted : unwanted).push(meaning.label);
    });
    return { keyword: entry.keyword, wanted, unwanted };
  });
}

function requestBody() {
  const topic = $("topic").value.trim();
  if (!topic) {
    aiStatus("Type a short line about your topic.", true);
    return null;
  }
  return { run_id: ai.runId, topic };
}

function problemText(result) {
  return result.problems.length ? " Problems: " + result.problems.join(" | ") : "";
}

$("suggest").addEventListener("click", async () => {
  const body = requestBody();
  if (!body) return;
  const result = await runJob("/api/suggest", body,
    (job) => "Looking for meanings: " + job.done + " of " + job.total + " keyword(s)");
  if (!result) return;
  ai.suggestions = result.keywords;
  renderMeanings();
  const empty = result.keywords.every((entry) => !entry.meanings.length);
  aiStatus(
    (empty ? "No meanings came back." : "Tick the meanings you want, then press Filter hits.") +
    problemText(result), empty);
});

$("classify").addEventListener("click", async () => {
  const body = requestBody();
  if (!body) return;
  body.details = $("details").value;
  body.meanings = chosenMeanings();
  const result = await runJob("/api/classify", body,
    (job) => "Judging hits: " + job.done + " of " + job.total);
  if (!result) return;
  ai.used = body;
  ai.verdicts = result.verdicts;
  report(result);
});

// Send only the hits that got no answer, with the same settings as before.
async function retryUnjudged() {
  const only = unjudgedIds();
  const used = ai.used;
  const before = ai.verdicts;
  if (!only.length || ai.busy) return;
  const result = await runJob("/api/classify", { ...used, only },
    (job) => "Retrying unjudged hits: " + job.done + " of " + job.total);
  // Ignore the answer if the results on screen were replaced or removed.
  if (!result || ai.verdicts !== before) return;
  ai.verdicts = { ...before, ...result.verdicts };
  report(result);
}

function report(result) {
  const all = Object.values(ai.verdicts);
  const missed = all.filter((verdict) => verdict.classification === "NOT_CLASSIFIED").length;
  const saved = Object.values(result.verdicts).filter((verdict) => verdict.cached).length;
  aiStatus(
    (all.length - missed) + " of " + all.length + " hit(s) judged using " + result.requests +
    " request(s) this time, " + saved + " from saved answers." + problemText(result), missed > 0);
  renderResults();
}

$("cancel").addEventListener("click", cancelJob);

api("/api/ai")
  .then((data) => {
    $("providers").textContent = data.providers.length
      ? "Using: " + data.providers.join(", then ")
      : "No API key found yet. Add one to the .env file.";
  })
  .catch(() => {});
