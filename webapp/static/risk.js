"use strict";

// The Risk Analysis page: two files in, one row per topic out.

const $ = (id) => document.getElementById(id);
const METHOD_NAMES = { shortlist: "Shortlist", all: "All clauses" };
const TONES = { MATCHES: "CONTRACT_TERM", DEVIATES: "IRRELEVANT" };

let plan = null;
let job = null;
let view = null; // a method, or "differences"
const results = {}; // method -> result

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function showTheme() {
  $("themeName").textContent = document.documentElement.dataset.theme === "dark" ? "Dark" : "Light";
}
$("theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch (error) { /* private window */ }
  showTheme();
});
showTheme();

function say(message, isError) {
  $("status").textContent = message;
  $("status").classList.toggle("error", !!isError);
}

async function call(url, body) {
  const response = await fetch(url, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "the request failed");
  return data;
}

function read(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, data: reader.result.split(",")[1] });
    reader.onerror = () => reject(new Error("could not read " + file.name));
    reader.readAsDataURL(file);
  });
}

const method = () => document.querySelector('input[name="method"]:checked').value;

function showEstimate() {
  if (!plan) return;
  const cost = plan.estimates[method()];
  const minutes = Math.max(1, Math.round(cost.seconds / 60));
  $("estimate").textContent = cost.requests + " requests, about " + cost.tokens.toLocaleString("en-US") + " tokens";
  $("estimateSub").textContent = plan.topics + " topics, " + plan.clauses + " clauses in " +
    plan.contract + ". About " + minutes + " min on the free plan.";
}

async function prepare() {
  const sheet = $("sheet").files[0];
  const contract = $("contract").files[0];
  plan = null;
  view = null;
  Object.keys(results).forEach((key) => delete results[key]);
  $("choice").hidden = true;
  render();
  if (!sheet || !contract) return;
  say("Reading the files on this computer…");
  try {
    plan = await call("/api/risk/plan", { sheet: await read(sheet), contract: await read(contract) });
  } catch (error) {
    say(error.message, true);
    return;
  }
  say(plan.providers.length ? "" : "No API key found: add GROQ_API_KEY to the .env file.", !plan.providers.length);
  $("choice").hidden = false;
  showEstimate();
}

$("sheet").addEventListener("change", prepare);
$("contract").addEventListener("change", prepare);
document.querySelectorAll('input[name="method"]').forEach((input) => input.addEventListener("change", showEstimate));

function running(on) {
  $("start").hidden = on;
  $("stop").hidden = !on;
  $("bar").hidden = !on;
  $("sheet").disabled = on;
  $("contract").disabled = on;
}

async function start() {
  const chosen = method();
  running(true);
  say("Starting…");
  try {
    job = await call("/api/risk/analyse", { plan_id: plan.plan_id, method: chosen });
    while (job.state === "running") {
      await new Promise((resolve) => setTimeout(resolve, 800));
      job = await call("/api/job?id=" + encodeURIComponent(job.job_id));
      $("bar").max = job.total || 1;
      $("bar").value = job.done;
      if (job.state === "running") say(job.message || "Working…");
    }
    if (job.state !== "finished") throw new Error(job.error || "The analysis was stopped.");
    results[chosen] = job.result;
    view = chosen;
    say(METHOD_NAMES[chosen] + ": " + job.result.requests + " requests, about " +
      job.result.tokens.toLocaleString("en-US") + " tokens" +
      (job.result.saved ? ", " + job.result.saved + " answers reused" : "") +
      (job.result.stopped ? ". Stopped early." : "."));
    $("problems").hidden = !job.result.problems.length;
    $("problems").textContent = job.result.problems.join(" · ");
  } catch (error) {
    say(error.message, true);
  }
  running(false);
  render();
}

$("start").addEventListener("click", start);
$("stop").addEventListener("click", () => job && call("/api/cancel", { job_id: job.job_id }).catch(() => {}));

const clauseIds = (row) => row.clauses.map((c) => c.page + ":" + c.text).join("|");

// Topics the two methods disagree on, by status or by the clauses found.
function differences() {
  return results.all.rows.map((row, i) => [results.shortlist.rows[i], row])
    .filter(([a, b]) => a.status !== b.status || clauseIds(a) !== clauseIds(b));
}

function found(row) {
  return row.clauses.map((clause) =>
    '<p class="where">' + escapeHtml([clause.number && "Clause " + clause.number, clause.heading,
      "page " + clause.page].filter(Boolean).join(" · ")) + '</p><p class="wording">' + escapeHtml(clause.text) + "</p>").join("");
}

function verdict(row) {
  return '<span class="pill ' + (TONES[row.status] || "UNCERTAIN") + '">' + escapeHtml(row.label) + "</span>" +
    (row.reason ? '<p class="says">' + escapeHtml(row.reason) + "</p>" : "");
}

function article(row, body) {
  return '<article class="clause"><div class="rail"><strong>' + escapeHtml(row.number) + "</strong></div><div>" +
    "<h2>" + escapeHtml(row.category) + "</h2>" +
    '<p class="lead-in"><b>Your position</b>' + escapeHtml(row.position) + "</p>" + body + "</div></article>";
}

function render() {
  const both = results.shortlist && results.all;
  $("tools").hidden = !view;
  $("csv").hidden = view === "differences";
  if (!view) {
    $("results").innerHTML = "";
    $("problems").hidden = true;
    return;
  }
  const views = Object.keys(METHOD_NAMES).filter((m) => results[m]).concat(both ? ["differences"] : []);
  $("views").innerHTML = views.map((name) =>
    '<button type="button" class="chip' + (name === view ? " active" : "") + '" data-view="' + name + '">' +
    (METHOD_NAMES[name] || "Differences <b>" + differences().length + "</b>") + "</button>").join("");

  let html;
  if (view === "differences") {
    html = differences().map(([a, b]) => article(a,
      '<p class="where">Shortlist</p>' + verdict(a) + found(a) +
      '<p class="where">All clauses</p>' + verdict(b) + found(b))).join("") ||
      '<p class="sheet-note">Both methods found the same clauses and gave the same status.</p>';
  } else {
    html = results[view].rows.map((row) => article(row,
      '<div class="meta" style="margin-top:10px">' + verdict(row) + "</div>" + found(row))).join("");
  }
  $("results").innerHTML = '<div class="sheet">' + html + "</div>";
}

$("views").addEventListener("click", (event) => {
  const chip = event.target.closest("[data-view]");
  if (!chip) return;
  view = chip.dataset.view;
  render();
});

// A cell starting like a formula would be run by Excel, so it is quoted as text.
function cell(value) {
  let text = String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = "'" + text;
  return '"' + text.replace(/"/g, '""') + '"';
}

$("csv").addEventListener("click", () => {
  const csv = "﻿" + results[view].table.map((row) => row.map(cell).join(",")).join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  link.download = "risk-analysis-" + view + ".csv";
  link.click();
  URL.revokeObjectURL(link.href);
});
