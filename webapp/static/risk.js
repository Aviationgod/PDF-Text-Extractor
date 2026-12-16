"use strict";

// The Risk Analysis page: two files in, one row per topic out.

const $ = (id) => document.getElementById(id);
const METHOD_NAMES = { shortlist: "Shortlist", all: "All clauses" };
const TONES = { MATCHES: "CONTRACT_TERM", DEVIATES: "IRRELEVANT" };

// The contract beside the findings.
const viewer = { page: 1, zoom: 1, marks: {}, selected: null };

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
  const root = document.documentElement;
  root.classList.add("theme-fade");
  setTimeout(function () { root.classList.remove("theme-fade"); }, 160);
  root.dataset.theme = next;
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

const pagesOf = () => $("pages").value.trim();

function showEstimate() {
  if (!plan) return;
  const cost = plan.estimates[method()];
  const minutes = Math.max(1, Math.round(cost.seconds / 60));
  const most = method() === "all" ? "Up to " : "";  // the second reading depends on what the first finds
  $("estimate").textContent = most + cost.requests + " requests, about " + cost.tokens.toLocaleString("en-US") + " tokens";
  const where = plan.range ? " on pages " + plan.range + " of " + plan.pages : "";
  $("estimateSub").textContent = plan.topics + " topics, " + (plan.range ? plan.shown : plan.clauses) + " clauses" +
    where + " in " + plan.contract + ". About " + minutes + " min on the free plan.";
}

// A change of pages gives a new estimate; results for other pages no longer apply.
let asking = 0;
async function setPages() {
  if (!plan) return;
  const mine = ++asking;
  const text = pagesOf();
  Object.keys(results).forEach((key) => delete results[key]);
  view = null;
  render();
  try {
    const found = await call("/api/risk/estimate", { plan_id: plan.plan_id, pages: text });
    if (mine !== asking) return;
    plan.estimates = found.estimates;
    plan.shown = found.clauses;
    plan.range = found.pages;
    $("pagesNote").textContent = found.pages ? "Only clauses starting on these pages are read. The whole PDF stays visible." : "";
    $("pagesNote").classList.remove("error");
    $("start").disabled = false;
    showEstimate();
  } catch (error) {
    if (mine !== asking) return;
    $("pagesNote").textContent = error.message;
    $("pagesNote").classList.add("error");
    $("start").disabled = true;
  }
}
let typing = null;
$("pages").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(setPages, 400);
});

async function prepare() {
  const sheet = $("sheet").files[0];
  const contract = $("contract").files[0];
  plan = null;
  view = null;
  Object.keys(results).forEach((key) => delete results[key]);
  $("choice").hidden = true;
  $("pages").value = "";
  $("pagesNote").textContent = "";
  $("start").disabled = false;
  closeViewer();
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
  openViewer();
}

$("sheet").addEventListener("change", prepare);
$("contract").addEventListener("change", prepare);

// Each slot shows a Choose file button; once a file is chosen it shows the
// name, a click saves a copy, and the cross (on hover) removes the file.
document.querySelectorAll(".pick").forEach((pick) => {
  const input = $(pick.dataset.for);
  const main = pick.querySelector(".pick-main");
  const clear = pick.querySelector(".pick-clear");
  const label = pick.querySelector(".pick-name");
  const refresh = () => {
    const file = input.files[0];
    label.textContent = file ? file.name : "Choose file";
    pick.classList.toggle("has-file", !!file);
    pick.classList.toggle("locked", input.disabled);
    clear.hidden = !file;
  };
  main.addEventListener("click", () => {
    const file = input.files[0];
    if (!file) { input.click(); return; }
    const link = document.createElement("a");
    const url = URL.createObjectURL(file);
    link.href = url;
    link.download = file.name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  clear.addEventListener("click", () => {
    input.value = "";
    input.dispatchEvent(new Event("change"));
  });
  input.addEventListener("change", refresh);
  new MutationObserver(refresh).observe(input, { attributes: true, attributeFilter: ["disabled"] });
  refresh();
});
document.querySelectorAll('input[name="method"]').forEach((input) => input.addEventListener("change", showEstimate));

function running(on) {
  $("start").hidden = on;
  $("stop").hidden = !on;
  $("bar").hidden = !on;
  $("sheet").disabled = on;
  $("contract").disabled = on;
  $("pages").disabled = on;
}

async function start() {
  const chosen = method();
  running(true);
  say("Starting…");
  try {
    job = await call("/api/risk/analyse", { plan_id: plan.plan_id, method: chosen, pages: pagesOf() });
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
    say(METHOD_NAMES[chosen] + (job.result.pages ? " on pages " + job.result.pages : "") + ": " + job.result.requests + " requests, about " +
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
    '<div class="found' + (clause.id === viewer.selected ? " on" : "") + '" role="button" tabindex="0" data-clause="' +
    escapeHtml(clause.id) + '" title="Show in the contract">' +
    '<p class="where">' + escapeHtml([clause.number && "Clause " + clause.number, clause.heading,
      "page " + clause.page].filter(Boolean).join(" · ")) + '</p><p class="wording">' + escapeHtml(clause.text) + "</p></div>").join("");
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
  const range = results[view].pages;
  link.download = "risk-analysis-" + view + (range ? " (pages " + range.replace(/, /g, "+") + ")" : "") + ".csv";
  link.click();
  URL.revokeObjectURL(link.href);
});

// --- the contract panel ------------------------------------------------
// Every page sits one under the other, at its own shape, so the panel scrolls
// like any reader. A page's picture is fetched only when it comes near.

const GAP = 14; // the panel's padding

function openViewer() {
  viewer.page = 1;
  viewer.marks = {};
  viewer.selected = null;
  document.body.classList.add("split");
  $("viewer").hidden = false;
  $("viewerName").textContent = plan.contract;
  $("pageCount").textContent = "/ " + plan.pages;
  $("pageNo").max = plan.pages;
  note("");
  $("viewerBody").innerHTML = plan.sizes.map(([width, height], i) =>
    '<div class="page"><img alt="Page ' + (i + 1) + '" loading="lazy" style="aspect-ratio:' +
    Number(width) + " / " + Number(height) + '" /></div>').join("");
  layout();
  $("viewerBody").scrollTop = 0;
  showPageNumber(1);
}

function closeViewer() {
  document.body.classList.remove("split");
  $("viewer").hidden = true;
  $("viewerBody").innerHTML = "";
}

const pageBoxes = () => $("viewerBody").querySelectorAll(".page");

// Size every page for the panel and the zoom.
function layout() {
  if (!plan || $("viewer").hidden) return;
  const shown = Math.max(240, ($("viewerBody").clientWidth - 2 * GAP) * viewer.zoom);
  const pixels = Math.min(2000, Math.round(shown * (window.devicePixelRatio || 1)));
  pageBoxes().forEach((box, i) => {
    box.style.width = shown + "px";
    const source = "/api/risk/page?plan=" + encodeURIComponent(plan.plan_id) + "&n=" + (i + 1) + "&w=" + pixels;
    const image = box.querySelector("img");
    if (image.getAttribute("src") !== source) image.src = source;
  });
}

function zoom(factor) {
  const body = $("viewerBody");
  const place = body.scrollTop / Math.max(1, body.scrollHeight);
  viewer.zoom = Math.max(.6, Math.min(3, viewer.zoom * factor));
  layout();
  body.scrollTop = place * body.scrollHeight;
}

function note(message) {
  $("viewerNote").hidden = !message;
  $("viewerNote").textContent = message || "";
}

function showPageNumber(number) {
  viewer.page = number;
  if (document.activeElement !== $("pageNo")) $("pageNo").value = number;
  $("prevPage").disabled = number <= 1;
  $("nextPage").disabled = number >= plan.pages;
}

function goToPage(number) {
  if (!plan) return;
  const wanted = Math.max(1, Math.min(plan.pages, Math.round(number) || 1));
  $("viewerBody").scrollTo({ top: pageBoxes()[wanted - 1].offsetTop - GAP });
  $("pageNo").value = wanted;
  showPageNumber(wanted);
}

function drawMarks() {
  $("viewerBody").querySelectorAll(".mark").forEach((node) => node.remove());
  const boxes = pageBoxes();
  Object.entries(viewer.marks).forEach(([number, here]) => {
    here.rects.forEach(([x0, y0, x1, y1]) => {
      const node = document.createElement("div");
      node.className = "mark";
      node.style.left = (100 * x0 / here.width) + "%";
      node.style.top = (100 * y0 / here.height) + "%";
      node.style.width = (100 * (x1 - x0) / here.width) + "%";
      node.style.height = (100 * (y1 - y0) / here.height) + "%";
      boxes[number - 1].appendChild(node);
    });
  });
}

function select(id) {
  viewer.selected = id;
  viewer.marks = {};
  document.querySelectorAll(".found").forEach((node) => node.classList.toggle("on", node.dataset.clause === id));
  drawMarks();
  note("");
}

// Show a clause in the contract; choosing the shown one again clears it.
async function showClause(id) {
  if (!plan) return;
  if (viewer.selected === id) {
    select(null);
    return;
  }
  select(id);
  try {
    const data = await call("/api/risk/marks?plan=" + encodeURIComponent(plan.plan_id) + "&id=" + encodeURIComponent(id));
    if (viewer.selected !== id) return;
    viewer.marks = data.pages;
    drawMarks();
    const pages = Object.keys(data.pages).map(Number).sort((a, b) => a - b);
    if (!pages.length) {
      note("This wording could not be placed on the page; showing the page it starts on.");
      goToPage(data.page);
      return;
    }
    if (pages.length > 1) note("This clause continues over pages " + pages.join(", ") + ".");
    // Bring the first highlighted line a third of the way down the panel.
    const first = data.pages[pages[0]];
    const box = pageBoxes()[pages[0] - 1];
    const body = $("viewerBody");
    const line = Math.min(...first.rects.map((rect) => rect[1]));
    body.scrollTo({ top: box.offsetTop + box.offsetHeight * line / first.height - body.clientHeight / 3, behavior: "smooth" });
  } catch (error) {
    note(error.message);
  }
}

$("results").addEventListener("click", (event) => {
  const node = event.target.closest("[data-clause]");
  // Dragging to copy wording is not a click on the clause.
  if (node && !String(window.getSelection())) showClause(node.dataset.clause);
});
$("results").addEventListener("keydown", (event) => {
  const node = event.target.closest("[data-clause]");
  if (node && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    showClause(node.dataset.clause);
  }
});
$("viewerBody").addEventListener("scroll", () => {
  if (!plan) return;
  const body = $("viewerBody");
  const line = body.scrollTop + body.clientHeight / 3;
  let number = 1;
  pageBoxes().forEach((box, i) => { if (box.offsetTop <= line) number = i + 1; });
  showPageNumber(number);
});
window.addEventListener("resize", layout);
$("prevPage").addEventListener("click", () => goToPage(viewer.page - 1));
$("nextPage").addEventListener("click", () => goToPage(viewer.page + 1));
$("pageNo").addEventListener("change", () => goToPage(Number($("pageNo").value)));
$("zoomIn").addEventListener("click", () => zoom(1.25));
$("zoomOut").addEventListener("click", () => zoom(.8));
