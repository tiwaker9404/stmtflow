"""Exceptions handled by a person, then checked again by the same rules.

A correction never skips the checks. After an edit the balance chain, opening/closing and printed totals run
again, and only a statement that passes them is marked accepted. If a corrected row is one the arithmetic can't
reach (the earliest row when no opening balance is printed), the decision lists it under rests_on_reviewer. If
nothing in the document can prove the statement at all, a person may still approve it, but it gets its own status
and needs a written reason.

Every decision is appended to decisions.jsonl (who, when, how long, before and after) and the outcome is kept in
decisions/<sha256>.json, which later batch runs respect instead of asking again.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from .amounts import parse_amount, parse_date
from .chain import run_chain
from .models import ACCEPTED, APPROVED, REJECTED, REVIEW, Config, Finding, Statement, Txn
from .reader import read_pages
from .store import atomic_write, output_name, remove_others, write_csv
from .validate import validate

# Findings made while reading the page. Re-running the checks on edited rows can't re-create them.
READING_FINDINGS = {"date_without_amount", "orphan_numeric_line", "row_note", "date_order_ambiguous"}


class ReviewError(ValueError):
    """The decision can't be recorded as given. The message is shown to the reviewer."""


def _dec(v) -> Optional[Decimal]:
    return None if v in (None, "") else Decimal(str(v))


def from_json(d: dict) -> Statement:
    st = Statement(file=d["file"], sha256=d["sha256"], fingerprint=d["layout"]["fingerprint"],
                   roles=d["layout"]["roles"], date_order=d["layout"]["date_order"], stats=dict(d["stats"]))
    for k in ("opening_balance", "closing_balance", "declared_debits", "declared_credits"):
        setattr(st, k, _dec(d[k]))
    st.findings = [Finding(f["code"], f["severity"], f["message"], f.get("page"), f.get("row"))
                   for f in d["findings"] if f["code"] in READING_FINDINGS]
    for t in d["transactions"]:
        st.txns.append(Txn(parse_date(t["raw_date"], st.date_order or "dmy"), t["raw_date"], t["description"],
                           _dec(t["amount"]), _dec(t["balance"]), t["page"], t["top"], t["sign_source"]))
    return st


def _money(text, what: str) -> Decimal:
    try:
        v = Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        v = None
    if v is None or not v.is_finite() or v != v.quantize(Decimal("0.01")):
        raise ReviewError(f"{what} '{text}' is not an amount like -1234.56")
    return v.quantize(Decimal("0.01"))


def apply_edits(st: Statement, edits: list) -> list:
    """Edits use the row numbers the reviewer saw. Returns the before/after record.

    {"op": "set", "row": 3, "amount": "-12.50", "balance": "100.00", "date": "03/01/2026"}   any subset of fields
    {"op": "delete", "row": 4}
    {"op": "insert", "after": 3, "date": ..., "description": ..., "amount": ..., "balance": ..., "page": 1}
    after = -1 inserts before the first row.
    """
    n, log, deleted, inserts, seen = len(st.txns), [], set(), [], set()
    for e in edits:
        op = e.get("op")
        at = e.get("after") if op == "insert" else e.get("row")
        if op not in ("set", "delete", "insert") or type(at) is not int or not (-1 if op == "insert" else 0) <= at < n:
            raise ReviewError(f"unknown edit: {e}")
        if op == "insert":
            raw = str(e.get("date", "")).strip()
            row = Txn(parse_date(raw, st.date_order or "dmy"), raw, str(e.get("description", "")).strip(),
                      _money(e.get("amount"), "amount"),
                      _money(e["balance"], "balance") if e.get("balance") not in (None, "") else None,
                      int(e.get("page") or 1), float(st.txns[max(at, 0)].top if n else 0), "reviewer")
            if row.date is None:
                raise ReviewError(f"cannot read date '{raw}'")
            inserts.append((at, row))
            log.append({"op": op, "after": at, "new": row.to_json()})
            continue
        if at in seen:
            raise ReviewError(f"row {at + 1} is edited twice")
        seen.add(at)
        t = st.txns[at]
        before = t.to_json()
        if op == "delete":
            deleted.add(at)
            log.append({"op": op, "row": at, "old": before})
            continue
        if "amount" in e:
            t.amount, t.sign_source = _money(e["amount"], "amount"), "reviewer"
        if "balance" in e:
            t.balance = _money(e["balance"], "balance") if e["balance"] not in (None, "") else None
        if "date" in e:
            t.raw_date = str(e["date"]).strip()
            t.date = parse_date(t.raw_date, st.date_order or "dmy")
            if t.date is None:
                raise ReviewError(f"cannot read date '{t.raw_date}'")
        if "description" in e:
            t.description = str(e["description"]).strip()
        after = t.to_json()
        changed = {k: [before[k], after[k]] for k in ("raw_date", "description", "amount", "balance") if before[k] != after[k]}
        log.append({"op": op, "row": at, "page": t.page, "changed": changed, "confirmed_sign": before["sign_source"] == "unresolved"})
    out = [t for a, t in inserts if a == -1]
    for i, t in enumerate(st.txns):
        if i not in deleted:
            out.append(t)
        out.extend(r for a, r in inserts if a == i)
    st.txns = out
    return log


def recheck(result: dict, edits: list, cfg: Optional[Config] = None) -> tuple:
    """(statement with the edits applied and every check re-run, before/after record). Writes nothing."""
    st = from_json(result)
    log = apply_edits(st, edits)
    validate(st, run_chain(st.txns, st.opening_balance), cfg or Config())
    # "A dated line had no amount" may mean a missing row. Only full arithmetic from opening to closing rules that out.
    if "opening_plus_rows_equals_closing" in st.verified_by:
        st.findings = [f for f in st.findings if f.code != "date_without_amount"]
        if not st.errors:
            st.status = ACCEPTED
    return st, log


def values_not_printed(pdf: str, log: list, cfg: Optional[Config] = None) -> list:
    """Money a reviewer typed that isn't printed anywhere on that page: a typo, or a judgement that needs a reason."""
    typed = []
    for e in log:
        if e["op"] == "set":
            typed += [(e["page"], v[1]) for k, v in e["changed"].items() if k in ("amount", "balance") and v[1]]
        elif e["op"] == "insert":
            typed += [(e["new"]["page"], e["new"][k]) for k in ("amount", "balance") if e["new"][k]]
    if not typed:
        return []
    printed = {}
    for p in read_pages(pdf, cfg or Config()):
        amounts = (parse_amount(w.text) for ln in p.lines for w in ln.words)
        printed[p.number] = {a.value for a in amounts if a is not None}
    return sorted({v for page, v in typed if abs(Decimal(v)) not in printed.get(page, set())})


def rests_on_reviewer(st: Statement) -> list:
    """Rows a person set and no check can confirm. Everything else in an accepted statement is backed by arithmetic."""
    return [f.row for f in st.findings if f.code == "first_row_amount_unverified" and st.txns[f.row].sign_source == "reviewer"]


class ReviewQueue:
    def __init__(self, out_dir, cfg: Optional[Config] = None, clock=lambda: datetime.now(timezone.utc)):
        self.out = Path(out_dir)
        if not (self.out / "review").is_dir():
            raise FileNotFoundError(f"{out_dir} is not a batch output folder")
        self.cfg = cfg or Config()
        self.clock = clock
        self._lock = threading.Lock()

    def waiting(self) -> list:
        """Oldest first, so nothing sits at the bottom of the pile forever."""
        items = [json.loads(p.read_text(encoding="utf-8")) for p in (self.out / "review").glob("*.json")]
        return sorted(items, key=lambda r: (r.get("first_seen") or "", r["file"]))

    def get(self, sha: str) -> dict:
        for r in self.waiting():
            if r["sha256"] == sha:
                return r
        raise ReviewError("this statement is no longer waiting for review")

    def preview(self, sha: str, edits: list) -> tuple:
        r = self.get(sha)
        st, log = recheck(r, edits, self.cfg)
        return st, values_not_printed(r["source"], log, self.cfg)

    def decide(self, sha: str, action: str, by: str, edits: Optional[list] = None, note: str = "",
               seconds: Optional[float] = None) -> dict:
        """action: accept (must pass the checks) | approve (can't be proven, needs a note) | reject (needs a note)"""
        note, by = note.strip(), by.strip()
        if not by:
            raise ReviewError("say who is reviewing")
        with self._lock:
            old = self.get(sha)
            st, log = recheck(old, edits or [], self.cfg)
            unprinted = values_not_printed(old["source"], log, self.cfg)
            if action == "accept":
                if st.status != ACCEPTED:
                    raise ReviewError("the checks still fail: " + "; ".join(f.message for f in st.errors[:3]))
                if unprinted and not note:
                    raise ReviewError(f"{', '.join(unprinted)} is not printed on that page. Fix it, or say why in the note")
            elif action in ("approve", "reject"):
                if not note:
                    raise ReviewError("a note is needed: the next person has to know why")
                if action == "approve" and st.status == ACCEPTED:
                    raise ReviewError("the checks pass, so accept it instead")
                st.status = APPROVED if action == "approve" else REJECTED
            else:
                raise ReviewError(f"unknown action '{action}'")
            res = st.to_json()
            res["source"], res["first_seen"] = old["source"], old.get("first_seen")
            res["decision"] = {
                "action": action, "by": by, "at": self.clock().isoformat(timespec="seconds"), "note": note,
                "seconds": None if seconds is None else round(max(0.0, float(seconds)), 1),
                "reasons": sorted({f["code"] for f in old["findings"] if f["severity"] == "error"}),
                "edits": log, "not_printed": unprinted, "rests_on_reviewer": rests_on_reviewer(st),
            }
            # The record is written before the queue changes: a crash in between leaves work to redo, not a gap.
            (self.out / "decisions").mkdir(exist_ok=True)
            with open(self.out / "decisions.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"file": res["file"], "sha256": sha, "status": res["status"], **res["decision"]},
                                   ensure_ascii=False) + "\n")
            atomic_write(self.out / "decisions" / f"{sha}.json", res)
            folder = "rejected" if res["status"] == REJECTED else "accepted"
            (self.out / folder).mkdir(exist_ok=True)
            name = output_name(self.out, Path(res["file"]).stem, sha)
            atomic_write(self.out / folder / f"{name}.json", res)
            if folder == "accepted":
                write_csv(res, self.out / folder / f"{name}.csv")
            remove_others(self.out, name, sha, folder)
            return res
