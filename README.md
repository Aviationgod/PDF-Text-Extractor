# PDF Text Extractor

Read the text of every PDF in a folder, match a list of keywords, and report
**where** each one appears: document, page, character offset, the text as the
PDF shows it, and a context window.

Two ways to use it: a **local web UI** where you drop in PDFs and type the
keywords, or the **command line** for a whole folder.

## Setup

Everything is installed into this project's own `.venv` -- never globally,
because the global `python` here resolves to an unrelated environment.

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

Then put your PDFs in `input/pdfs/` and your keywords in `input/keywords.txt`.

## Web UI (upload + keywords)

```bash
.venv/Scripts/python.exe run_web.py
```

Open <http://127.0.0.1:8000>, drop in your PDFs, type the keywords, press
**Find keywords**. Results show per document: page, keyword, score, the text
found and a context window. No build step, no front-end dependencies: the page
is plain HTML, CSS and JavaScript, with light and dark themes, and the server
uses only the Python standard library.

```bash
.venv/Scripts/python.exe run_web.py --port 8080 --open
```

The server listens on `127.0.0.1` only. Uploaded files go to a temporary
folder that is deleted before the reply is sent. Extraction happens entirely on
this computer; only the optional AI filter below sends text out.

## Modes

The web UI offers **Hybrid Mode** (the default) and **Manual Mode**, which shows
every keyword hit with no AI. You can switch at any time, and switching sends
nothing. AI Mode and NLP Mode are built but hidden: remove them from
`HIDDEN_MODES` in `webapp/static/contract.js` to offer them again.

Hybrid and AI Modes need a Groq API key: copy `.env.example` to `.env` and add it.

## AI Mode: contract analysis

AI Mode finds the places where your keywords are used as contract terms. Hybrid
Mode works the same way on screen.

1. Add the contract PDF, type keywords and press **Find keywords**. This
   happens on your computer.
2. The page shows how many clauses contain your keywords and the estimated
   requests, tokens and time. Nothing has been sent yet.
3. Press **Start analysis**. Only the clauses containing keywords are sent,
   each one once.

Results show the original wording, page, clause number, the headings above it
(section, subsection and list item), plus the
AI's view of the type (obligation, right, prohibition, condition, definition,
payment, liability), who is bound and a one-line summary. Contents lines and
headings are set aside by rule, and passing mentions by the AI. **Spot-check the
"Set aside" section**; any clause can be moved either way, and CSV export
includes all of them.

Headings are found from the document itself: its bookmarks or contents list,
lines set in bold or larger type and, only where a document marks nothing that
way, the shape of the line. A heading is shown only where the numbering allows
it.

Finished clauses are saved in `output/cache/`. If a limit runs out or you press
Stop, run the same PDF and keywords again later to continue. Provider limits are
set in `.env` (see `.env.example`).

Limitations: clause and heading detection is most reliable in documents with
numbered, bold headings or a contents list; check unusual layouts and tables
against the page shown. Also, scanned PDFs are
not supported in AI Mode's intended use, a keyword search cannot find wording
that avoids your keywords, accuracy has not been measured, and this is not legal
advice.

## NLP Mode (experimental)

Choose **NLP Mode** to have the clauses judged by language rules on your own
computer: no key, no quota, nothing sent anywhere, and instant. Each result says
which words decided it ("shall provide applies to Package Supplier"). The rules
look at drafting words (shall, must not, may, means), whether the keyword is only
part of a referenced document's title or an example, and lists and tables.

It is less discerning than AI Mode. Doubtful cases, including most table and
list entries, are marked **Please check** and not set aside. Its accuracy has not
been measured against human judgement.

## Lists

A list entry often has no "shall" of its own: its effect comes from the words
introducing the list, which may be pages earlier. Those words travel with the
entry to the AI and the rules, and are shown on its card as **Listed under** (CSV
column `listed_under`). Lists laid out inside tables can still be read wrongly.

## Hybrid Mode (experimental)

**Hybrid Mode** gives the easy work to the language rules and the rest to the AI:

- Clauses with no binding wording are set aside by the rules. The AI is not asked.
- Clauses the rules read as clear terms are still sent, so the AI can say who is
  bound and summarise them. If the AI disagrees that it is a term, the clause is
  shown as **Please check** rather than trusted either way.
- Clauses the rules are unsure about are left to the AI to decide.
- A requirement whose only keyword is in the name of a document it points to
  ("shall match the Piping Material Specification") is shown without asking the AI.

Where a keyword's own sentence says "shall", "must" or similar, the AI sees only
that sentence; otherwise it sees the whole clause (up to 4,000 characters, where
AI Mode cuts at 1,200). It also gets the heading, what
the rules made of the clause, and the parties the contract names most often, so
it is sent less text than in AI Mode. Its saved
answers are kept apart from AI Mode's, so running a contract in both uses the
quota twice.

## Topic filter (in Manual Mode, optional)

After extracting, the web UI can judge **each hit** against your topic as
directly relevant, indirectly relevant, uncertain or irrelevant.

1. Copy `.env.example` to `.env` and add a free API key: `GROQ_API_KEY`. `.env` is ignored by Git.
2. Type your topic in one short line.
3. Optionally press **Suggest meanings** and tick the uses you want.
4. Press **Filter hits**.

Above the results you can then:

- **Retry unjudged hits**: send only the hits that got no answer, with the same
  topic, ticks and instructions as before.
- **Export all hits (CSV)**: save every hit with its label, confidence and
  reason. The web page does not keep results after a reload.
- **Show all settings**: see what was used for the labels on screen.

The text around each hit is sent to the provider, and free plans may keep or
use it: **do not use this on confidential documents**. Hits that no provider
answers are shown as "Not classified", never as irrelevant. Verdicts are saved
in `output/cache/` so a rerun does not spend quota. Confidence scores come from
the model and are not measured accuracy.

Known limitations: the accuracy of the labels has not been measured, and the
current token pacing for Groq's free plan has only had a small live test, not a
full run on large documents.

## Command line

```bash
.venv/Scripts/python.exe -m src.cli
.venv/Scripts/python.exe -m src.cli --input input/pdfs --keywords input/keywords.txt
.venv/Scripts/python.exe -m src.cli --formats json csv --no-recursive --output out
```

Exit codes: `0` every document was read, `1` at least one document failed
(the rest were still reported), `2` the run could not start (bad settings,
missing keywords file, bad folder).

## Keywords: the four modes

One rule per line in `input/keywords.txt` (or in the web UI's box). Blank lines
and lines starting with `#` are comments.

| Form | Mode | Matches |
| --- | --- | --- |
| `hydrogen` | exact | the whole word, any case: not `hydrogenated`, not `biohydrogen` |
| `"fuel cell"` | phrase | the words in this order, any whitespace between them |
| `%hydrogen` | substring | anywhere, edges included: `biohydrogen`, `hydrogenated` |
| `~hydrogn` | fuzzy | a close miss (typo), score at or above the fuzzy threshold |
| `/hydro[a-z]+/` | regex | a Python regex, matched against the **normalized (lowercase)** page text |
| `hydrogen ~5 storage` | proximity | both terms with at most 5 words between them, in either order |
| `hydrogen \| H2 \| "fuel cell"` | alternatives | whichever spelling is on the page, reported once per line |
| `!hydrogenated` | exclusion | drops every page this rule matches from the whole run |

Notes:

- Only double quotes (straight or curly) make a phrase, so `don't` is an exact
  keyword.
- A trailing ` # note` is a comment on every form except a regex.
- Write regexes in lowercase: the page text is normalized before matching, so
  `/Hydrogen/` never matches but `/hydrogen/` does.
- `a | b | c` is alternatives (spaces around the `|`): whichever part is on
  the page is reported once, under the line you typed -- not one row per
  spelling.
- `hydrogen ~5 storage` finds the two terms with at most 5 words between
  them, in either order; a term is a word or a `"phrase"`, and the hit's text
  runs from the first term to the second.
- `%` and `~` match without word edges, so `%hydrogen` is the form to use
  when `hydrogenated` and `biohydrogen` should count too.
- A line starting with `!` is an **exclusion**: any page that matches it
  reports no hits from any other rule, and the document's notes name the rule
  that dropped the page. An exclusion never adds a hit itself, so a file of
  only exclusions finds nothing.
- Exclusions are checked first, on the same normalized text as everything
  else, so `!hydrogenated` and `hydrogen` never disagree about a page.
- A malformed rule is a config error and stops the run with its line number;
  a bad **PDF** never stops a run.

## What "normalized" means

Both the page text and the keywords go through the **same** function
(`src/keywords/normalize.py`): ligatures and accents expanded (`ﬁ` -> `fi`,
`Café` -> `cafe`), NBSP and soft hyphens removed, `co-\noperate` joined,
whitespace collapsed and lowercased. That is why a keyword with an accent
matches either spelling, and why a phrase matches across a line break.

Hits are reported at an offset in the **original** page text (before
normalization), so you can find them in the PDF itself.

## Headers, footers and page numbers

Before matching, repeated page furniture is removed, and what was removed is
listed in the warnings of each document:

- **page numbers** (`Page 12 of 40`, `12 / 40`, a bare `12`) are removed on any
  document once they repeat at a page edge on two pages;
- **plain repeated text** (a running title, a letterhead, a stamp) is removed
  only on documents with **3 or more pages**, repeating at an edge on at least
  half of them.

So on a 1- or 2-page document a repeated heading is kept -- it is content --
while page numbers still go.

## Output

```
output/
  extracted/<doc_id>.txt     cleaned, normalized page text (check a hit here)
  results/results.json       the whole run, one object
  results/results.xlsx       Summary sheet + one sheet per document
  results/csv/<doc_id>.csv   one row per hit, per document
```

`doc_id` comes from the path inside the input folder:
`input/pdfs/finance/q3.pdf` -> `finance-q3`.

The JSON has `totals`, the parsed `keywords` (mode and normalized form), and
per document: `page_count`, `page_char_counts`, `warnings`, `error`, and every
`match` with `page`, `offset`, `matched_form`, `score` and `context`.

## Settings

`config/settings.yaml` (every key is optional; defaults live in
`src/config.py`).

| Key | Default | Meaning |
| --- | --- | --- |
| `paths.input_dir` | `input/pdfs` | folder searched for PDFs |
| `paths.keywords_file` | `input/keywords.txt` | keyword list |
| `paths.output_dir` | `output` | where reports go |
| `ingest.recursive` | `true` | search sub-folders |
| `extract.min_native_chars` | `20` | below this a page is treated as a scan |
| `extract.ocr_enabled` | `false` | try OCR on pages without text |
| `extract.aggressive_rejoin` | `false` | join broken lines without a hyphen |
| `extract.boilerplate_edge_lines` | `3` | lines checked at each page edge |
| `extract.boilerplate_min_page_ratio` | `0.5` | share of pages a repeated line needs |
| `keywords.fuzzy_threshold` | `85` | score a `~keyword` must reach (0-100) |
| `match.max_hits_per_page` | `50` | cap per keyword per page |
| `match.context_chars` | `60` | characters of context around a hit |
| `report.formats` | `[json, csv, xlsx]` | reports to write |
| `report.summary_sheet` | `true` | add the XLSX Summary sheet |

Paths are relative to the project root (the folder with `src/`), not to your
shell's current directory.

## OCR (off by default)

A page with no text layer is a scan. With `extract.ocr_enabled: true` those
pages are rendered and OCR'd; the packages are optional and not installed by
default:

```bash
.venv/Scripts/python.exe -m pip install pytesseract pdf2image pillow
```

and the tesseract binary plus poppler must be on `PATH`. If any of that is
missing while OCR is on, the run says so in the warnings and keeps the native
text -- it never fails.

## How it fits together

```
src/ingest/discovery.py   find the PDFs (skips lock/hidden files, folders)
src/ingest/loader.py      open one PDF -> raw page text, or a clean error
src/extract/cleaner.py    strip repeated headers/footers/page numbers
src/extract/text.py       clean + normalize + route pages to OCR
src/extract/ocr.py        optional OCR for scanned pages
src/keywords/parser.py    keywords.txt -> rules
src/keywords/normalize.py the one normalization used on both sides
src/match/scoring.py      build a matcher per mode, score fuzzy windows
src/match/engine.py       run the rules over pages, map hits to real offsets
src/report/json_writer.py the JSON report (and the web reply)
src/report/tabular.py     CSV and XLSX reports
src/pipeline.py           the one place the stages are chained
src/cli.py                arguments, printing, exit codes
src/classify/             AI providers, pacing and the topic filter
src/contract/             AI Mode: clause detection and review
webapp/                   the local upload UI
```

Each stage passes dataclasses from `src/models.py` and never reaches into
another stage's internals; `src/pipeline.py` is the only place that connects
them.

## Risk Analysis

Open `/risk` (there is a link at the top of the main page). Choose your parameter
sheet (`.xlsx`) and a contract (`.pdf`). For each topic in the sheet the page
shows the contract's own wording, and whether it matches or deviates from your
position. It is a review aid: a person must check every row.

The sheet needs a visible tab with columns titled **Category** and **Position**.
A number, a clause number and **Risk if Deviated** are used if present. Other
columns and hidden tabs are not read. No positions are stored in this project.

Two methods can be compared:

- **Shortlist:** a word search picks likely clauses, then the AI reads those.
  Cheaper, but it can miss wording the search does not expect.
- **All clauses:** the AI reads the whole contract, then looks again at the
  topics left open, using the clauses a word search picks for them. A topic
  found only this second time is marked unclear, and an unclear one can become
  a deviation but never a match. Deviations from the first reading are not
  judged again. Each match is checked once more, strictly, part by part: a match
  that is not confirmed becomes a deviation or is marked unclear. Costs more.

**Pages to analyse** (optional) limits the analysis to some pages, for example
`1-3, 15-36, 40`, which leaves out annexes and forms and lowers the cost. The
estimate updates, and the result and the file name say which pages were read.

The contract is shown beside the results. Select a clause to open its page with
the wording highlighted.

Every call to an AI service is recorded in `output/usage/usage.jsonl` (time, provider,
model, thinking level, outcome and token counts, never any text). Run
`python -m src.usage` for totals per day: requests sent, ok, failed, answers reused
from the saved ones, calls stopped by a limit, and tokens.

Contract wording, your positions and their "risk if deviated" notes are sent to the
AI service.

To test with invented data:

```bash
python -m samples.make_sample
python -m samples.score output/sample/answer_key.json risk-analysis-all.csv
```
