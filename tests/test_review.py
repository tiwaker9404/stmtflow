"""Exceptions, decisions and the numbers on the dashboard."""
import json
import shutil
import threading
import urllib.error
import urllib.request
from decimal import Decimal

import pytest

import stmtflow
from stmtflow.dashboard import measure, render
from stmtflow.evaluate import compare
from stmtflow.models import Config
from stmtflow.review import ReviewError, ReviewQueue
from stmtflow.synth import generate_corpus
from stmtflow.webapp import make_server

ONE_ROW, NO_PROOF, FINE = 20008, 20020, 20002      # one unclear row; nothing to check against; accepted


@pytest.fixture
def job(tmp_path):
    src, out = tmp_path / "in", tmp_path / "out"
    generate_corpus(str(src), [ONE_ROW, NO_PROOF, FINE])
    summary = stmtflow.process_batch([str(src)], str(out), workers=1)
    assert summary["by_status"] == {"accepted": 1, "review": 2}
    return src, out


def find(q, seed):
    return next(r for r in q.waiting() if str(seed) in r["file"])


def truth(src, seed):
    return json.loads(next(src.glob(f"*{seed}.truth.json")).read_text())


def signs(r, t):
    return [{"op": "set", "row": i, "amount": e["amount"]} for i, (g, e) in enumerate(zip(r["transactions"], t["transactions"]))
            if g["sign_source"] == "unresolved"]


def test_corrected_statement_is_accepted_only_after_the_checks_pass(job):
    src, out = job
    q = ReviewQueue(out)
    r, t = find(q, ONE_ROW), truth(src, ONE_ROW)
    with pytest.raises(ReviewError, match="still fail"):
        q.decide(r["sha256"], "accept", "Sam")
    res = q.decide(r["sha256"], "accept", "Sam", signs(r, t), seconds=41)
    assert res["status"] == "accepted" and compare(res, t)["statement_money_exact"]
    assert res["decision"]["rests_on_reviewer"] == [0]               # no opening balance: say so, don't claim proof
    assert res["decision"]["by"] == "Sam" and res["decision"]["seconds"] == 41
    name = r["file"].replace(".pdf", "")
    assert (out / "accepted" / f"{name}.json").exists() and (out / "accepted" / f"{name}.csv").exists()
    assert not (out / "review" / f"{name}.json").exists()


def test_typo_in_a_balance_is_caught(job):
    q = ReviewQueue(job[1])
    r = find(q, ONE_ROW)
    fix = signs(r, truth(job[0], ONE_ROW))
    wrong = str(Decimal(r["transactions"][5]["balance"]) + 10)
    with pytest.raises(ReviewError, match="still fail"):
        q.decide(r["sha256"], "accept", "Sam", fix + [{"op": "set", "row": 5, "balance": wrong}])


def test_value_that_is_not_on_the_page_needs_a_reason(job):
    q = ReviewQueue(job[1])
    r = find(q, ONE_ROW)
    edit = [{"op": "set", "row": 0, "amount": "123456.71"}]          # the first row has nothing else to contradict it
    with pytest.raises(ReviewError, match="not printed"):
        q.decide(r["sha256"], "accept", "Sam", edit)


def test_unprovable_statement_gets_its_own_status_and_a_reason(job):
    src, out = job
    q = ReviewQueue(out)
    r = find(q, NO_PROOF)
    fix = signs(r, truth(src, NO_PROOF))
    with pytest.raises(ReviewError, match="still fail"):
        q.decide(r["sha256"], "accept", "Sam", fix)
    with pytest.raises(ReviewError, match="note"):
        q.decide(r["sha256"], "approve", "Sam", fix)
    res = q.decide(r["sha256"], "approve", "Sam", fix, note="Checked against the bank portal")
    assert res["status"] == "approved_by_person"
    assert measure(out)["alone"] == 1 and measure(out)["approved"] == 1


def test_decisions_survive_a_rerun_and_are_logged(job):
    src, out = job
    q = ReviewQueue(out)
    a, b = find(q, ONE_ROW), find(q, NO_PROOF)
    q.decide(a["sha256"], "accept", "Sam", signs(a, truth(src, ONE_ROW)))
    q.decide(b["sha256"], "reject", "Sam", note="Wrong customer")
    again = stmtflow.process_batch([str(src)], str(out), workers=1, use_cache=False)
    assert again["by_status"] == {"accepted": 2, "rejected": 1}
    assert q.waiting() == []
    log = [json.loads(x) for x in (out / "decisions.jsonl").read_text().splitlines()]
    assert [(x["action"], x["by"]) for x in log] == [("accept", "Sam"), ("reject", "Sam")]
    changed = log[0]["edits"][0]
    assert changed["confirmed_sign"] or changed["changed"]
    with pytest.raises(ReviewError, match="no longer waiting"):
        q.decide(a["sha256"], "reject", "Alex", note="late")


def test_missing_row_needs_full_arithmetic_before_it_counts_as_solved(job):
    from stmtflow.models import Finding
    from stmtflow.review import recheck
    q = ReviewQueue(job[1])
    r = find(q, ONE_ROW)
    r["findings"].append(Finding("date_without_amount", "error", "a row may be missing", 1).to_json())
    st, _ = recheck(r, signs(r, truth(job[0], ONE_ROW)))
    assert st.status == "review"


def test_edit_and_insert_rows(job):
    from stmtflow.review import recheck
    q = ReviewQueue(job[1])
    r = find(q, ONE_ROW)
    fix = signs(r, truth(job[0], ONE_ROW))
    row = r["transactions"][4]
    gone, _ = recheck(r, fix + [{"op": "delete", "row": 4}])
    assert gone.status == "review"                                   # dropping a real row breaks the chain
    r2 = json.loads(json.dumps(r))
    del r2["transactions"][4]
    back, _ = recheck(r2, fix + [{"op": "insert", "after": 3, "date": row["raw_date"], "description": "x",
                                  "amount": row["amount"], "balance": row["balance"], "page": 1}])
    assert back.status == "accepted" and len(back.txns) == len(r["transactions"])
    for bad in ({"op": "set", "row": 999, "amount": "1"}, {"op": "set", "row": 0, "amount": "abc"},
                {"op": "set", "row": 0, "amount": "NaN"}, {"op": "set", "row": 0, "amount": "1.234"}, {"op": "x", "row": 0}):
        with pytest.raises(ReviewError):
            recheck(r, [bad])


# ------------------------------------------------------------------ batch output
def test_same_file_name_in_two_folders_keeps_both(tmp_path):
    a, b = generate_corpus(str(tmp_path / "gen"), [20002, 20003])
    for folder, p in (("x", a), ("y", b)):
        (tmp_path / "in" / folder).mkdir(parents=True)
        shutil.copy(p, tmp_path / "in" / folder / "jan.pdf")
    out = tmp_path / "out"
    for _ in range(2):                                               # and a second run doesn't add copies
        stmtflow.process_batch([str(tmp_path / "in")], str(out), workers=1)
        assert len([p for f in ("accepted", "review") for p in (out / f).glob("jan*.json")]) == 2


def test_changed_settings_are_not_answered_from_the_cache(tmp_path):
    generate_corpus(str(tmp_path / "in"), [1], no_balance=True, opening="none", closing="none", totals=False)
    out = tmp_path / "out"
    stmtflow.process_batch([str(tmp_path / "in")], str(out), workers=1)
    s = stmtflow.process_batch([str(tmp_path / "in")], str(out), Config(allow_unverified=True), workers=1)
    assert s["cached"] == 0 and s["by_status"] == {"accepted_unverified": 1}
    assert not list((out / "review").glob("*.json"))


# ------------------------------------------------------------------ dashboard
def test_dashboard_numbers(job):
    src, out = job
    m = measure(out, manual_minutes=6)
    assert (m["total"], m["alone"], m["waiting"], m["timed"]) == (3, 1, 2, 0)
    assert "hours_before" not in m                                   # no measured time yet, so no savings claim
    q = ReviewQueue(out)
    r = find(q, ONE_ROW)
    q.decide(r["sha256"], "accept", "Sam", signs(r, truth(src, ONE_ROW)), seconds=60)
    m = measure(out, manual_minutes=6)
    assert m["hours_before"] == pytest.approx(0.2) and m["hours_after"] == pytest.approx(1 / 60)
    assert "a figure you entered" in render(m)


# ------------------------------------------------------------------ review screen
@pytest.fixture
def web(job):
    server = make_server(job[1], "Sam", 0)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", job
    server.shutdown()
    server.server_close()


def call(url, body=None, **headers):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_review_screen_end_to_end(web):
    url, (src, out) = web
    J = {"Content-Type": "application/json"}
    r = find(ReviewQueue(out), ONE_ROW)
    assert b"2 waiting for review" in call(url + "/")[1]
    assert call(f"{url}/s/{r['sha256']}")[0] == 200
    assert call(f"{url}/page/{r['sha256']}/1.png")[1].startswith(b"\x89PNG")
    fix = signs(r, truth(src, ONE_ROW))
    assert json.loads(call(f"{url}/api/{r['sha256']}/check", {"edits": []}, **J)[1])["passes"] is False
    assert json.loads(call(f"{url}/api/{r['sha256']}/check", {"edits": fix}, **J)[1])["passes"] is True
    status, _ = call(f"{url}/api/{r['sha256']}/decide", {"action": "accept", "edits": fix, "seconds": 12}, **J)
    assert status == 200 and b"1 waiting for review" in call(url + "/")[1]
    assert b"Statement processing" in call(url + "/dashboard")[1]


def test_pages_can_be_drawn_at_the_same_time(web):
    from concurrent.futures import ThreadPoolExecutor
    url, (_, out) = web
    sha = ReviewQueue(out).waiting()[0]["sha256"]
    with ThreadPoolExecutor(8) as pool:                              # a browser asks for every page at once
        assert {s for s, _ in pool.map(lambda _: call(f"{url}/page/{sha}/1.png"), range(24))} == {200}


def test_other_websites_cannot_reach_the_review_screen(web):
    url, (_, out) = web
    sha = ReviewQueue(out).waiting()[0]["sha256"]
    body = {"action": "reject", "note": "x"}
    assert call(url + "/", Host="evil.example")[0] == 403
    assert call(f"{url}/api/{sha}/decide", body, **{"Content-Type": "text/plain"})[0] == 415
    assert len(ReviewQueue(out).waiting()) == 2


def test_changed_pdf_is_not_reviewed(web):
    url, (src, out) = web
    r = ReviewQueue(out).waiting()[0]
    with open(r["source"], "ab") as f:
        f.write(b"\n%changed")
    assert call(f"{url}/s/{r['sha256']}")[0] == 409
