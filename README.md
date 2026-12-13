# Campaign Compiler

Python 3.9+ only, no dependencies, no API keys. Run from the repository root:

    python3 code/main.py               # writes output.csv and code/traces/
    python3 code/evaluation/main.py    # independent checks, writes evaluation.md
    python3 code/evaluation/traps.py   # plants known problems and checks the reaction
    python3 code/ui/build.py           # writes dashboard.html (offline replay)
    python3 code/serve.py              # live interface at http://127.0.0.1:8000

`python3 code/compare.py` compares allocations with the 37 worked samples.

## Interface
`serve.py` runs the real engine on each request: change the decision date and it reruns with only the
evidence that existed then. The animation paces the display; the engine itself answers in milliseconds.
`dashboard.html` replays saved results and needs no server. Pillow and ffmpeg are used only to embed
thumbnails; without them the page works with no pictures. The server listens on this computer only.

## How it works
- `agent/data.py`: reads the databases; reports are filtered by `as_of`.
- `agent/engine.py`: eligibility, caps, pooled metrics, ranking, allocation. See RULES.md.
- `agent/writer.py`: output columns, completed comparisons, proposed tests, citations, rationale.
- `evaluation/main.py`: rechecks the output with its own SQL, importing nothing from `agent/`.

## Comparisons
Completed A/B records published by `as_of` are reported with each arm's pooled spend, outcomes and
secondary counts. Proposed tests change one element; their cost is filled in when the request gives a
price. Comparisons do not override the allocation rule.

## Known limitations
- Creative descriptions come from `agent/creative_index.json`, made once by a vision model during
  development. Videos are sampled at six frames; audio is not used; new media is not described.
- No language model: request wording is parsed with patterns written against the supplied requests.
  New phrasing could be missed.
- Rationales are templated and may not answer every "explain why" in a question.
- Free-text audit reconciliation is not implemented. Worst-case bounds handle only the checkout wording.
- Proposed tests do not check the delivery and reporting time against a result deadline.
- The 37/37 sample match was reached by deriving rules from those samples. It is not a held-out score.
- The dashboard "time machine" shows later reports for hindsight only; the agent never reads them.
