"use strict";

// Page flow, themes, file and keyword input, and the Manual Mode results.
// ai.js (topic filter) and contract.js (AI Mode) build on what is here.

const $ = (id) => document.getElementById(id);
const files = [];
const keywords = [];
let lastReport = null;
let activeKeyword = null;
let step = 1;

// A bullet drawn from a PDF's symbol font has no character of its own and would show as a box.
const SYMBOL_BULLET = new RegExp(String.fromCharCode(0xf0b7), "g");

function escapeHtml(value) {
  return String(value).replace(SYMBOL_BULLET, "•").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function plural(count, word) {
  return count.toLocaleString("en-US") + " " + word + (count === 1 ? "" : "s");
}

/* --- theme ---------------------------------------------------------- */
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

// Keep the pressed shrink long enough to be seen after a quick click.
document.addEventListener("click", (event) => {
  const button = event.target.closest(".btn, .theme");
  if (!button) return;
  button.classList.add("pressed");
  setTimeout(() => button.classList.remove("pressed"), 180);
});

/* --- steps ---------------------------------------------------------- */
function canOpen(number) {
  if (number === 1) return true;
  if (number === 2) return files.length > 0;
  return lastReport !== null;
}

function updateSteps() {
  document.querySelectorAll(".step").forEach((button) => {
    const number = Number(button.dataset.step);
    button.disabled = !canOpen(number);
    if (number === step) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  $("toKeywords").disabled = !files.length;
  $("run").disabled = running || !files.length || !(keywords.length || $("keywordInput").value.trim());
}

// A step's name appears once it has been reached, growing into the row so the
// earlier names slide aside to make room.
function reveal(number) {
  document.querySelectorAll(".step.ahead").forEach((button) => {
    if (Number(button.dataset.step) > number) return;
    button.classList.remove("ahead");
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    button.animate(
      [{ width: "0px", opacity: 0 }, { width: button.offsetWidth + "px", opacity: 1 }],
      { duration: 500, easing: "cubic-bezier(.32, .72, 0, 1)" });
  });
}

// Put the line under the current step's name.
function moveLine() {
  const label = $("steps").querySelector('.step[data-step="' + step + '"] span');
  const pad = parseFloat(getComputedStyle(label).paddingLeft);
  const line = $("steps").querySelector(".step-line");
  line.style.setProperty("--from", label.offsetLeft + pad + "px");
  line.style.setProperty("--to", label.offsetLeft + label.offsetWidth - pad + "px");
}

function showStep(number) {
  if (!canOpen(number)) return;
  if (number !== step) $("steps").classList.toggle("back", number < step);
  step = number;
  [1, 2, 3].forEach((n) => ($("screen" + n).hidden = n !== number));
  reveal(number);
  updateSteps();
  moveLine();
  window.scrollTo({ top: 0 });
  if (number === 2) $("keywordInput").focus();
}

document.querySelectorAll(".step").forEach((button) =>
  button.addEventListener("click", () => showStep(Number(button.dataset.step))));
$("toKeywords").addEventListener("click", () => showStep(2));
$("backToFile").addEventListener("click", () => showStep(1));
$("newSearch").addEventListener("click", () => showStep(2));
new ResizeObserver(moveLine).observe($("steps"));
if (document.fonts) document.fonts.ready.then(moveLine);
moveLine();
// Only animate after the line has been placed the first time.
requestAnimationFrame(() => requestAnimationFrame(() => $("steps").classList.add("ready")));

/* --- files ---------------------------------------------------------- */
function formatSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function renderFiles() {
  const list = $("files");
  list.innerHTML = "";
  files.forEach((file, index) => {
    const item = document.createElement("li");
    item.innerHTML =
      '<span class="name">' + escapeHtml(file.name) + "</span>" +
      '<span class="size">' + formatSize(file.size) + "</span>";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "link";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => {
      files.splice(index, 1);
      renderFiles();
    });
    item.appendChild(remove);
    list.appendChild(item);
  });
  updateSteps();
}

function addFiles(incoming) {
  let skipped = 0;
  for (const file of incoming) {
    if (!/\.pdf$/i.test(file.name)) { skipped += 1; continue; }
    if (files.some((other) => other.name === file.name && other.size === file.size)) continue;
    files.push(file);
  }
  $("fileStatus").textContent = skipped ? "Only PDF files can be added." : "";
  $("fileStatus").className = "status" + (skipped ? " error" : "");
  renderFiles();
}

const drop = $("drop");
$("pick").addEventListener("click", () => $("picker").click());
$("picker").addEventListener("change", (event) => {
  addFiles(event.target.files);
  event.target.value = "";
});
["dragenter", "dragover"].forEach((type) =>
  drop.addEventListener(type, (event) => {
    event.preventDefault();
    drop.classList.add("over");
  }));
["dragleave", "drop"].forEach((type) =>
  drop.addEventListener(type, (event) => {
    event.preventDefault();
    drop.classList.remove("over");
  }));
drop.addEventListener("drop", (event) => {
  if (event.dataTransfer) addFiles(event.dataTransfer.files);
});
// A file dropped beside the box must not make the browser leave the page.
["dragover", "drop"].forEach((type) =>
  window.addEventListener(type, (event) => event.preventDefault()));

/* --- keywords ------------------------------------------------------- */
function renderKeywords() {
  const box = $("tokens");
  box.querySelectorAll(".token").forEach((token) => token.remove());
  keywords.forEach((word, index) => {
    const token = document.createElement("span");
    token.className = "token";
    token.innerHTML = escapeHtml(word);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove " + word);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      keywords.splice(index, 1);
      renderKeywords();
      $("keywordInput").focus();
    });
    token.appendChild(remove);
    box.insertBefore(token, $("keywordInput"));
  });
  $("keywordInput").placeholder = keywords.length ? "Add another" : "payment, termination, liability";
  updateSteps();
}

function addKeyword(text) {
  const word = text.trim();
  if (word && !keywords.includes(word)) keywords.push(word);
}

function takeInput() {
  addKeyword($("keywordInput").value);
  $("keywordInput").value = "";
  renderKeywords();
}

// A comma ends a keyword, except inside a regex or an open quotation.
function commaEnds(text) {
  const start = text.trim();
  return !start.startsWith("/") && (start.split('"').length - 1) % 2 === 0;
}

$("keywordInput").addEventListener("keydown", (event) => {
  const input = event.target;
  if (event.key === "Enter") {
    event.preventDefault();
    if (input.value.trim()) takeInput();
    else if (keywords.length) run();
  } else if (event.key === "," && commaEnds(input.value)) {
    event.preventDefault();
    takeInput();
  } else if (event.key === "Backspace" && !input.value && keywords.length) {
    keywords.pop();
    renderKeywords();
  }
});
$("keywordInput").addEventListener("input", updateSteps);
$("keywordInput").addEventListener("paste", (event) => {
  const text = event.clipboardData.getData("text");
  if (!/[\r\n]/.test(text)) return;
  event.preventDefault();
  (event.target.value + text).split(/\r?\n/).forEach(addKeyword);
  event.target.value = "";
  renderKeywords();
});
$("tokens").addEventListener("click", (event) => {
  if (event.target === $("tokens")) $("keywordInput").focus();
});

/* --- extraction ----------------------------------------------------- */
let running = false;

function setStatus(text, isError) {
  const status = $("status");
  status.textContent = text || "";
  status.className = "status" + (isError ? " error" : "");
}

function toBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const bytes = new Uint8Array(reader.result);
      let binary = "";
      const chunk = 0x8000;
      for (let offset = 0; offset < bytes.length; offset += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(offset, offset + chunk));
      }
      resolve(btoa(binary));
    };
    reader.onerror = () => reject(reader.error || new Error("could not read " + file.name));
    reader.readAsArrayBuffer(file);
  });
}

function numberField(id, fallback, minimum, maximum) {
  const value = Number.parseInt($(id).value, 10);
  if (!Number.isFinite(value)) return fallback;
  return Math.max(minimum, Math.min(maximum, value));
}

async function run() {
  if (running) return;
  if ($("keywordInput").value.trim()) takeInput();
  if (!keywords.length) return setStatus("Type at least one keyword.", true);
  if (!files.length) return setStatus("Add at least one PDF.", true);

  running = true;
  updateSteps();
  try {
    const payloadFiles = [];
    for (let index = 0; index < files.length; index += 1) {
      setStatus("Reading " + files[index].name + "…");
      payloadFiles.push({ name: files[index].name, data: await toBase64(files[index]) });
    }
    setStatus("Searching…");
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        keywords: keywords.join("\n"),
        files: payloadFiles,
        fuzzy_threshold: numberField("threshold", 85, 0, 100),
        // AI Mode must not lose occurrences to the per-page cap.
        max_hits_per_page: currentMode() !== "manual" ? 500 : numberField("maxHits", 50, 1, 500),
        context_chars: numberField("context", 60, 0, 400),
      }),
    });
    const report = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error((report && report.error) || "the server answered " + response.status);
    }
    if (!report) throw new Error("the server returned something that is not JSON");
    setStatus("");
    render(report);
  } catch (error) {
    setStatus(error.message || String(error), true);
  } finally {
    running = false;
    updateSteps();
  }
}
$("run").addEventListener("click", run);

function render(report) {
  lastReport = report;
  activeKeyword = null;
  aiReset(report);
  contractReset(report);
  const totals = report.totals || {};
  const names = (report.documents || []).map((doc) => doc.file || doc.doc_id);
  $("resultTitle").textContent = totals.matches
    ? plural(totals.matches, "keyword hit")
    : "No keyword found";
  $("resultSub").textContent =
    (names.length === 1 ? names[0] : plural(names.length, "document")) + " · " +
    plural(totals.pages || 0, "page") + (totals.failed ? " · " + totals.failed + " could not be read" : "");
  showStep(3);
  applyMode();
}

/* --- Manual Mode results -------------------------------------------- */
function highlight(context, form) {
  const text = escapeHtml(context || "");
  if (!form) return text;
  const needle = escapeHtml(form);
  const index = text.toLowerCase().indexOf(needle.toLowerCase());
  if (index === -1) return text;
  return text.slice(0, index) + "<mark>" + text.slice(index, index + needle.length) + "</mark>" + text.slice(index + needle.length);
}

function keywordHits(raw) {
  return (lastReport.documents || []).reduce(
    (total, doc) => total + (doc.matches || []).filter((match) => match.keyword === raw).length, 0);
}

function visibleMatches(doc) {
  return (doc.matches || []).filter((match) =>
    (activeKeyword === null || match.keyword === activeKeyword) && aiPasses(match));
}

function docCard(doc) {
  const card = document.createElement("section");
  card.className = "sheet doc" + (doc.error ? " failed" : "");
  const matches = visibleMatches(doc);
  card.innerHTML =
    '<div class="doc-head"><h2>' + escapeHtml(doc.file || doc.doc_id) + "</h2><span>" +
    (doc.error ? "Could not be read" : plural(doc.page_count, "page") + " · " + plural(matches.length, "hit")) +
    "</span></div>";

  if (doc.error || !matches.length) {
    const note = document.createElement("p");
    note.className = "sheet-note";
    note.textContent = doc.error ||
      ((doc.matches || []).length ? "No hit here passes the current filters." : "No keyword was found in this document.");
    card.appendChild(note);
  }
  matches.forEach((match) => {
    const row = document.createElement("div");
    row.className = "hit";
    row.innerHTML =
      '<div class="rail"><strong>' + match.page + "</strong><span>page</span></div><div>" +
      '<div class="meta"><span class="pill">' + escapeHtml(match.keyword) + "</span>" +
      (match.score < 100 ? "<span>" + match.score + "% match</span>" : "") + "</div>" +
      '<p class="snippet">' + highlight(match.context, match.matched_form) + "</p>" +
      aiCell(match) + "</div>";
    card.appendChild(row);
  });

  const warnings = doc.warnings || [];
  if (warnings.length) {
    const extra = document.createElement("div");
    extra.className = "doc-extra";
    extra.innerHTML =
      '<details class="quiet"><summary>' + plural(warnings.length, "note") + " about this file</summary><ul>" +
      warnings.map((warning) => "<li>" + escapeHtml(warning) + "</li>").join("") + "</ul></details>";
    card.appendChild(extra);
  }
  return card;
}

function chip(label, count, active, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "chip" + (active ? " active" : "");
  button.innerHTML = escapeHtml(label) + " <b>" + escapeHtml(count) + "</b>";
  button.addEventListener("click", onClick);
  return button;
}

function renderResults() {
  const results = $("results");
  results.innerHTML = "";
  if (!lastReport) return;
  if (currentMode() !== "manual") return renderContract(results);

  const toolbar = document.createElement("div");
  toolbar.className = "toolbar";
  const chips = document.createElement("div");
  chips.className = "chips";
  (lastReport.keywords || []).forEach((keyword) => {
    if (keyword.exclude) {
      const off = chip(keyword.raw, "skips pages", false, () => {});
      off.disabled = true;
      chips.appendChild(off);
      return;
    }
    chips.appendChild(chip(keyword.raw, keywordHits(keyword.raw), keyword.raw === activeKeyword, () => {
      activeKeyword = keyword.raw === activeKeyword ? null : keyword.raw;
      renderResults();
    }));
  });
  toolbar.appendChild(chips);
  results.appendChild(toolbar);

  if (ai.verdicts) results.appendChild(aiBar());

  let shown = 0;
  (lastReport.documents || []).forEach((doc) => {
    if (!doc.error && activeKeyword !== null && !visibleMatches(doc).length) return;
    results.appendChild(docCard(doc));
    shown += 1;
  });
  if (!shown) {
    results.insertAdjacentHTML("beforeend", '<div class="sheet sheet-note">Nothing to show.</div>');
  }
}
