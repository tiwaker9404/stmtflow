"""One page that says how the work is going: how much needed no one, what is waiting, why, and how long it takes."""
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Optional

from .store import FOLDERS

# What each check means to the person reading the queue.
PLAIN = {
    "sign_unresolved": "Money in or out isn't clear",
    "balance_mismatch": "Balance doesn't follow from the row before",
    "amount_mismatch": "Amount doesn't match the change in balance",
    "sign_conflict": "In and out look reversed on a row",
    "columns_swapped": "Debit and credit columns look swapped",
    "opening_closing_mismatch": "Rows don't add up from opening to closing",
    "closing_balance_mismatch": "Last balance isn't the closing balance",
    "declared_debits_mismatch": "Rows don't match the printed total out",
    "declared_credits_mismatch": "Rows don't match the printed total in",
    "first_row_amount_unverified": "First row can't be checked",
    "date_invalid": "A date can't be read",
    "date_without_amount": "A dated line has no amount",
    "unverifiable": "Nothing on the document to check against",
    "no_rows": "No transactions found",
}


def plain(code: str) -> str:
    return PLAIN.get(code, code.replace("_", " ").capitalize())


def _age(since: Optional[str], now: datetime) -> Optional[float]:
    return (now - datetime.fromisoformat(since)).total_seconds() / 3600 if since else None


def measure(out_dir, manual_minutes: Optional[float] = None, now: Optional[datetime] = None) -> dict:
    """Counts documents as they stand now. Times come only from recorded review sessions, never from a guess."""
    out, now = Path(out_dir), now or datetime.now(timezone.utc)
    docs = {f: [json.loads(p.read_text(encoding="utf-8")) for p in (out / f).glob("*.json")] for f in FOLDERS}
    decided = [r for f in ("accepted", "rejected") for r in docs[f] if "decision" in r]
    total = sum(map(len, docs.values()))
    alone = sum("decision" not in r for r in docs["accepted"])
    reasons: Counter = Counter()
    for r in docs["review"]:
        reasons.update({f["code"] for f in r["findings"] if f["severity"] == "error"})
    for r in decided:
        reasons.update(r["decision"]["reasons"])
    layouts: dict = defaultdict(lambda: [0, 0, ""])
    for group in docs.values():
        for r in group:
            e = layouts[r["layout"]["fingerprint"] or "no table found"]
            e[0] += 1
            if r["status"] == "review" or "decision" in r:
                e[1] += 1
                e[2] = e[2] or r["file"]
    seconds = [r["decision"]["seconds"] for r in decided if r["decision"]["seconds"] is not None]
    median = statistics.median(seconds) if seconds else None
    m = {
        "total": total, "alone": alone, "alone_rate": alone / total if total else None,
        "waiting": len(docs["review"]), "failed": len(docs["failed"]),
        "oldest_hours": max((a for r in docs["review"] if (a := _age(r.get("first_seen"), now)) is not None), default=None),
        "fixed": sum(r["decision"]["action"] == "accept" for r in decided),
        "one_row_on_trust": sum(bool(r["decision"]["rests_on_reviewer"]) for r in decided if r["decision"]["action"] == "accept"),
        "approved": sum(r["decision"]["action"] == "approve" for r in decided),
        "rejected": len(docs["rejected"]),
        "median_seconds": median, "timed": len(seconds),
        "reasons": reasons.most_common(8),
        "layouts": sorted(([fp, *v] for fp, v in layouts.items() if v[1]), key=lambda x: (-x[1], x[0]))[:8],
        "generated_at": now.isoformat(timespec="minutes"),
        "manual_minutes": manual_minutes,
    }
    if manual_minutes and median is not None and total:
        # Only finished documents count, and the slower ones a person handled are charged at their measured time.
        done = alone + len(decided)
        m["hours_before"] = done * manual_minutes / 60
        m["hours_after"] = len(decided) * median / 3600
        m["done"] = done
    return m


def _duration(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.1f} min"


def _spent(h: float) -> str:
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.1f} h"


def _hours(h: Optional[float]) -> str:
    return "none waiting" if h is None else f"{h * 60:.0f} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


def _bars(rows: list) -> str:
    top = max((n for _, n, _ in rows), default=1)
    return "".join(
        f'<tr title="{escape(tip)}"><th scope="row">{escape(label)}</th>'
        f'<td class="bar"><i style="width:{100 * n / top:.1f}%"></i></td><td class="n">{n}</td></tr>' for label, n, tip in rows)


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#191919);--ink:light-dark(#191919,#efefef);
--soft:light-dark(#666,#9c9c9c);--line:light-dark(#e2e2e2,#383838);--blue:light-dark(#257de0,#338ced);--mark:light-dark(#fff1c9,#4a3b0d)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 20px 60px}h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:36px 0 8px}
p{margin:4px 0;max-width:68ch}.soft{color:var(--soft)}a{color:var(--blue)}nav{margin-bottom:20px}nav a{margin-right:16px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:20px;margin-top:24px}
.tiles b{display:block;font-size:30px;font-weight:600;line-height:1.2}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid var(--line);font-weight:400;vertical-align:top}
thead th{color:var(--soft);font-size:13px}.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.bars{table-layout:fixed}.bars .n{width:4em}.bars th{width:42%;border:0}.bars td{border:0}.bar{vertical-align:middle}.bar i{display:block;height:14px;border-radius:0 4px 4px 0;background:var(--blue)}
"""


def page(title: str, body: str, nav: bool = False) -> str:
    links = '<nav><a href="/">Queue</a><a href="/dashboard">Dashboard</a></nav>' if nav else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f"<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{links}{body}</main></body></html>")


def render(m: dict, nav: bool = False) -> str:
    if not m["total"]:
        return page("Statement processing", "<h1>Nothing processed yet</h1>", nav)
    tiles = [
        (f'{m["alone_rate"]:.0%}', f'needed no one ({m["alone"]} of {m["total"]})'),
        (str(m["waiting"]), f'waiting for a person, oldest {_hours(m["oldest_hours"])}' if m["waiting"] else "waiting for a person"),
        (_duration(m["median_seconds"]) if m["timed"] else "–", f'median time per exception ({m["timed"]} timed)' if m["timed"] else "no exceptions timed yet"),
        (str(m["failed"]), "couldn't be read at all"),
    ]
    body = [f'<h1>Statement processing</h1><p class="soft">As of {escape(m["generated_at"][:16].replace("T", " "))} UTC</p><div class="tiles">',
            *(f"<div><b>{escape(v)}</b>{escape(t)}</div>" for v, t in tiles), "</div>"]
    if "hours_before" in m:
        body.append(f'<h2>Time before and after</h2><p>{m["done"]} finished statements would take <b>{_spent(m["hours_before"])}</b> by hand at '
                    f'{m["manual_minutes"]:g} minutes each. People spent about <b>{_spent(m["hours_after"])}</b> on the exceptions.</p>'
                    f'<p class="soft">The {m["manual_minutes"]:g} minutes is a figure you entered, not a measurement. The exception time is the measured median times the number handled.</p>')
    body.append(f'<h2>What people decided</h2><p>{m["fixed"]} corrected and then passed the checks. In {m["one_row_on_trust"]} of those, the earliest row rests on what the reviewer read, because the document has nothing to check it against. {m["approved"]} approved with a written reason because '
                f'nothing on the document could prove them. {m["rejected"]} rejected.</p>')
    if m["reasons"]:
        body.append('<h2>Why statements stop</h2><table class="bars">' + _bars([(plain(c), n, f"{plain(c)}: {n} statements") for c, n in m["reasons"]])
                    + '</table><p class="soft">Statements per reason, handled and waiting. One statement can have several.</p>')
    if m["layouts"]:
        rows = "".join(f'<tr><td>{escape(fp)}</td><td>{escape(ex)}</td><td class="n">{bad}</td><td class="n">{n}</td></tr>' for fp, n, bad, ex in m["layouts"])
        body.append('<h2>Layouts that need the most help</h2><table><thead><tr><th>Layout</th><th>Example</th><th class="n">Stopped</th><th class="n">Seen</th></tr></thead>'
                    + rows + "</table>")
    return page("Statement processing", "".join(body), nav)
