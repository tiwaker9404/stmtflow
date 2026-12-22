"""How much work is left for a person, and do the checks still catch a reviewer's mistake?

python bench/review_bench.py [N] [--first SEED] [-w WORKERS]

The "reviewer" is a script that copies the exact answer from the generator, so this measures the workflow (how many
rows need touching, what passes afterwards), not how fast or careful a real person is. Then the same corrections are
submitted again with one digit of one amount or balance wrong.
"""
import argparse, json, os, random, statistics, sys, tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from stmtflow import process_batch
from stmtflow.evaluate import compare
from stmtflow.review import ReviewQueue, recheck, rests_on_reviewer, values_not_printed
from stmtflow.synth import generate_corpus


def corrections(got, exp):
    """Edits that turn the extracted rows into the exact answer, or None if rows are missing or extra."""
    if len(got) != len(exp):
        return None
    edits = []
    for i, (g, e) in enumerate(zip(got, exp)):
        x = {}
        if g["sign_source"] == "unresolved" or Decimal(g["amount"]) != Decimal(e["amount"]):
            x["amount"] = e["amount"]
        if e["balance"] is not None and (g["balance"] is None or Decimal(g["balance"]) != Decimal(e["balance"])):
            x["balance"] = e["balance"]
        if x:
            edits.append({"op": "set", "row": i, **x})
    return edits


def with_typo(edits, rows, rng):
    """One digit wrong in one amount or balance, in a row the reviewer edits or, failing that, touches by accident."""
    edits = json.loads(json.dumps(edits)) or [{"op": "set", "row": rng.randrange(len(rows)), "amount": None}]
    e = rng.choice(edits)
    k = rng.choice([k for k in ("amount", "balance") if k in e])
    v = e[k] or rows[e["row"]][k]
    i = rng.choice([i for i, c in enumerate(v) if c.isdigit()])
    e[k] = v[:i] + rng.choice([d for d in "123456789" if d != v[i]]) + v[i + 1:]
    return edits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("n", nargs="?", type=int, default=200)
    ap.add_argument("--first", type=int, default=20000)
    ap.add_argument("-w", type=int, default=4)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="stmtflow_review_"))
    generate_corpus(str(tmp / "in"), range(a.first, a.first + a.n))
    print("batch:", process_batch([str(tmp / "in")], str(tmp / "out"), workers=a.w)["by_status"])
    q, rng = ReviewQueue(tmp / "out"), random.Random(1)
    after, touched, typos, wrong = Counter(), [], Counter(), 0
    for r in q.waiting():
        exp = json.loads(Path(r["source"].replace(".pdf", ".truth.json")).read_text())
        edits = corrections(r["transactions"], exp["transactions"])
        if edits is None:
            after["rows missing or extra: needs adding or removing rows by hand"] += 1
            continue
        touched.append(len(edits))
        st, _ = recheck(r, edits)
        if st.status == "accepted":
            after["passes, except that nothing can confirm the earliest row" if rests_on_reviewer(st) else "passes every check"] += 1
            wrong += not compare(st.to_json(), exp)["statement_money_exact"]
            st, log = recheck(r, with_typo(edits, r["transactions"], rng))
            typos["stopped: checks fail" if st.status != "accepted" else
                  "stopped: value isn't printed on the page" if values_not_printed(r["source"], log) else "ACCEPTED"] += 1
        else:
            after["still can't be proven: needs approval with a reason"] += 1
    for k, v in after.most_common():
        print(f"  {v:4d}  {k}")
    if touched:
        print(f"rows a reviewer has to touch: median {statistics.median(touched):g}, max {max(touched)}")
    print(f"accepted after correction but money still wrong: {wrong}")
    print("same corrections with one wrong digit:", dict(typos))


if __name__ == "__main__":
    main()
