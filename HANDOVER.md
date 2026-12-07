# Handover: keyword and contract-term extraction (MVP)

State at 7 December 2026, branch `mvp`. Setup and details are in [README.md](README.md).

## What it does

Takes PDFs and keywords, finds every use of each keyword, and for long contracts
and specifications separates the clauses where a keyword is part of a requirement
from passing mentions. Each clause is shown with its page, headings, type, who is
bound and a one-line summary, and can be exported to CSV.

It is a review aid. A person must check the results.

## Run it

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
copy .env.example .env     # then add GROQ_API_KEY
.venv/Scripts/python.exe run_web.py --open
.venv/Scripts/python.exe -m unittest discover -s tests
```

Restart the server after changing Python code. A restart clears the results on
screen; saved AI answers in `output/cache/` are reused.

## Modes

| Mode | Offered | What it does |
|---|---|---|
| Hybrid | Yes, default | Language rules decide the easy cases; the AI does the rest |
| Manual | Yes | Every keyword hit, no AI needed |
| AI | Hidden | The AI judges every clause |
| NLP | Hidden | Language rules only, nothing sent anywhere |

To offer a hidden mode again, remove it from `HIDDEN_MODES` in
`webapp/static/contract.js`.

## Where things are

| Path | Contents |
|---|---|
| `src/contract/` | Cutting a document into clauses; asking the AI |
| `src/nlp/rules.py` | The language rules |
| `src/hybrid/plan.py` | What the rules decide, what is sent, how answers are merged |
| `src/classify/` | AI providers, rate limits, saved answers |
| `webapp/` | Local web server and page |

## Known limits

- Accuracy has not been measured against a person's judgement, only spot-checked.
- The AI can set a real requirement aside. Skim the **Set aside** tab.
- "Who is bound" is sometimes wrong.
- Lists and notes laid out inside tables can be read wrongly.
- Dash ("-") lists are recognised as lists only under a numbered or lettered item
  that introduces them.
- A keyword search cannot find wording that avoids the keywords.
- Scanned PDFs need OCR, which is off by default.
- The free AI plan may keep what it is sent. Do not use confidential documents on it.

## Not done

- Measure accuracy on clauses a person has labelled. Do this before tuning further.
- Compare Hybrid with AI Mode on the same document since the list handling changed.
- Try the real AI on more than one real document.
- Gemini is supported by `src/classify/` but has not been tried with Hybrid.
