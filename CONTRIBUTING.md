# Contributing

```bash
git clone https://github.com/tiwaker9404/stmtflow && cd stmtflow
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest tests -q
```

## Good places to start

- **A layout it gets wrong.** Add the layout to `stmtflow/synth.py` so it can be tested without a real statement, then fix it.
- **A clearer reason.** The wording shown to reviewers is the `PLAIN` table in `stmtflow/dashboard.py`.
- **Keyboard shortcuts** on the review screen in `stmtflow/webapp.py`.

## Rules for changes

- Never accept a wrong amount. If `bench/run_bench.py` shows one silent error, the change doesn't go in.
- Never edit a value to make a check pass. Report it.
- **Never attach or commit a real bank statement**, not even a redacted one. Describe the layout or generate a synthetic copy.
