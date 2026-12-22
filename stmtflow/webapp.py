"""The review screen: the page on one side, the rows on the other. Runs on the reviewer's own machine."""
from __future__ import annotations

import io
import json
import sys
import threading
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pdfplumber

from .dashboard import _age, _hours, measure, page, plain, render
from .reader import sha256_file
from .review import ReviewError, ReviewQueue, rests_on_reviewer

SCALE = 1.6
_PDFIUM = threading.Lock()   # pdfium crashes the whole process if two threads render at once


def queue_html(q: ReviewQueue) -> str:
    items, now = q.waiting(), datetime.now(timezone.utc)
    if not items:
        return page("Review queue", "<h1>Nothing is waiting</h1><p>Every statement has been settled.</p>", nav=True)
    rows = []
    for r in items:
        codes = list(dict.fromkeys(f["code"] for f in r["findings"] if f["severity"] == "error"))
        flagged = len({f["row"] for f in r["findings"] if f["severity"] == "error" and f.get("row") is not None})
        rows.append(f'<tr><td><a href="/s/{r["sha256"]}">{escape(r["file"])}</a></td><td>{escape("; ".join(plain(c) for c in codes))}</td>'
                    f'<td class="n">{flagged or "–"} of {len(r["transactions"])}</td><td class="n">{_hours(_age(r.get("first_seen"), now))}</td></tr>')
    return page("Review queue", f'<h1>{len(items)} waiting for review</h1><p class="soft">Oldest first.</p><table><thead><tr><th>Statement</th><th>Why it stopped</th>'
                f'<th class="n">Rows to check</th><th class="n">Waiting</th></tr></thead>{"".join(rows)}</table>', nav=True)


ITEM = """
<style>main{max-width:1500px}.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;align-items:start}
@media(max-width:900px){.cols{grid-template-columns:minmax(0,1fr)}}
.pages{max-height:82vh;overflow:auto;border:1px solid var(--line)}.pg{position:relative}.pg img{display:block;width:100%}
.pg i{position:absolute;left:0;right:0;background:#ffd54a55;outline:2px solid #d89b00}.rows{max-height:56vh;overflow:auto}
.rows input{width:100%;min-width:84px;font:inherit;padding:3px 5px;background:var(--bg);color:var(--ink);border:1px solid var(--line);text-align:right}
.rows td{padding:4px 6px 4px 0}.flag{background:var(--mark)}.gone{opacity:.4;text-decoration:line-through}
#add{margin-top:10px}#add input{display:block;font:inherit;padding:3px 5px;background:var(--bg);color:var(--ink);border:1px solid var(--line)}
button{font:inherit;padding:6px 12px;border:1px solid var(--line);background:var(--bg);color:var(--ink);border-radius:6px;cursor:pointer}
button.main{background:light-dark(#1b64be,#1b64be);color:#fff;border-color:transparent}button:disabled{opacity:.45;cursor:default}
button[aria-pressed=true]{background:light-dark(#1b64be,#1b64be);color:#fff}.dir{white-space:nowrap}.dir button{padding:2px 7px}
textarea{width:100%;font:inherit;padding:6px;background:var(--bg);color:var(--ink);border:1px solid var(--line)}#msg{min-height:3em;margin:12px 0}.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}</style>
<h1 id="file"></h1><div id="why"></div>
<div class="cols"><div class="pages" id="pages"></div><div>
<div class="rows"><table><thead><tr><th>#</th><th>Date</th><th>Description</th><th>Direction</th><th class="n">Amount</th><th class="n">Balance</th><th></th></tr></thead><tbody id="rows"></tbody></table></div>
<details id="add"><summary>Add a missing row</summary><div class="acts"><label>After row <input id="a_after" size="4"></label><label>Date as printed <input id="a_date" size="12"></label>
<label>Description <input id="a_desc" size="20"></label><label>Amount, with - for out <input id="a_amt" size="10"></label><label>Balance <input id="a_bal" size="10"></label></div></details>
<div id="msg" role="status"></div>
<label for="note">Note (needed to approve without proof, reject, or use a value that isn't printed)</label><textarea id="note" rows="2"></textarea>
<div class="acts"><button id="check">Check again</button><button id="accept" class="main" disabled>Accept</button><button id="approve">Approve without proof</button><button id="reject">Reject</button></div>
</div></div>
<script>
const D = __DATA__, el = id => document.getElementById(id), opened = Date.now();
let hiddenMs = 0, hiddenAt = null;                       // time in another tab isn't review time
document.addEventListener('visibilitychange', () => { if (document.hidden) hiddenAt = Date.now(); else if (hiddenAt) { hiddenMs += Date.now() - hiddenAt; hiddenAt = null; } });
const mk = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
el('file').textContent = D.file;
el('why').append(mk('ul', {}, ...D.why.map(t => mk('li', {textContent: t}))));
D.pages.forEach(p => { const box = mk('div', {className: 'pg', id: 'p' + p.n}, mk('img', {src: `/page/${D.sha}/${p.n}.png`, alt: `Page ${p.n}`})); el('pages').append(box); });
const state = D.rows.map(r => ({...r, sign: r.unclear ? 0 : (r.amount.startsWith('-') ? -1 : 1), abs: r.amount.replace('-', ''), bal: r.balance ?? '', gone: false}));
const orig = state.map(s => ({...s}));
let marker;
function show(r) { marker?.remove(); const p = D.pages.find(x => x.n === r.page), box = el('p' + r.page); if (!p || !box) return;
  marker = mk('i'); marker.style.top = 100 * (r.top - 8) / p.h + '%'; marker.style.height = 100 * 16 / p.h + '%'; box.append(marker); marker.scrollIntoView({block: 'center'}); }
function dirty() { el('accept').disabled = true; }
state.forEach((s, i) => {
  const flagged = D.flagged.includes(i), out = mk('button', {textContent: 'Out', type: 'button'}), inn = mk('button', {textContent: 'In', type: 'button'});
  const paint = () => { out.ariaPressed = s.sign === -1; inn.ariaPressed = s.sign === 1; };
  out.onclick = () => { s.sign = -1; paint(); dirty(); }; inn.onclick = () => { s.sign = 1; paint(); dirty(); }; paint();
  const amt = mk('input', {value: s.abs, ariaLabel: `Amount, row ${i + 1}`}), bal = mk('input', {value: s.bal, ariaLabel: `Balance, row ${i + 1}`});
  amt.oninput = () => { s.abs = amt.value; dirty(); }; bal.oninput = () => { s.bal = bal.value; dirty(); };
  const del = mk('button', {textContent: 'Remove', type: 'button'});
  const tr = mk('tr', {className: flagged ? 'flag' : ''}, mk('td', {textContent: i + 1}), mk('td', {textContent: s.date}), mk('td', {textContent: s.description}),
    mk('td', {className: 'dir'}, out, inn), mk('td', {}, amt), mk('td', {}, bal), mk('td', {}, del));
  del.onclick = () => { s.gone = !s.gone; tr.classList.toggle('gone', s.gone); del.textContent = s.gone ? 'Keep' : 'Remove'; dirty(); };
  tr.onclick = () => show(s); el('rows').append(tr);
});
if (D.flagged.length) { show(state[D.flagged[0]]); el('rows').children[D.flagged[0]].scrollIntoView({block: 'center'}); }
function edits() { const e = [];
  state.forEach((s, i) => { const o = orig[i]; if (s.gone) return e.push({op: 'delete', row: i}); const x = {};
    if (s.sign && (s.sign !== o.sign || s.abs !== o.abs)) x.amount = (s.sign < 0 ? '-' : '') + s.abs.trim();
    if (s.bal !== o.bal) x.balance = s.bal.trim();
    if (Object.keys(x).length) e.push({op: 'set', row: i, ...x}); });
  if (el('add').open && el('a_date').value.trim()) { const after = Number(el('a_after').value) - 1, near = state[Math.max(after, 0)];
    e.push({op: 'insert', after, date: el('a_date').value, description: el('a_desc').value, amount: el('a_amt').value.trim(), balance: el('a_bal').value.trim(), page: near ? near.page : 1}); }
  return e; }
el('add').oninput = el('add').ontoggle = dirty;
async function post(path, body) { const r = await fetch(`/api/${D.sha}/${path}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}); return [r.ok, await r.json()]; }
const say = (...lines) => el('msg').replaceChildren(...lines.map(t => mk('p', {textContent: t})));
el('check').onclick = async () => { const [ok, r] = await post('check', {edits: edits()}); if (!ok) return say(r.error);
  el('accept').disabled = !r.passes; const extra = r.not_printed.length ? [`Not printed on that page: ${r.not_printed.join(', ')}. Say why in the note.`] : [];
  say(...(r.passes ? [r.on_you.length ? `Everything that can be checked passes. Nothing on the document can confirm row ${r.on_you.join(', ')}, so look at it closely.` : 'Every check passes. You can accept it.'] : ['Still failing:', ...r.why]), ...extra); };
for (const a of ['accept', 'approve', 'reject']) el(a).onclick = async () => {
  if (hiddenAt) { hiddenMs += Date.now() - hiddenAt; hiddenAt = null; }
  const [ok, r] = await post('decide', {action: a, edits: edits(), note: el('note').value, seconds: (Date.now() - opened - hiddenMs) / 1000});
  if (ok) location.href = r.next; else say(r.error); };
</script>
"""


def _errors(findings) -> list:
    return [f"{plain(f['code'])}" + (f" (row {f['row'] + 1})" if f.get("row") is not None else "") for f in findings if f["severity"] == "error"]


def item_html(r: dict) -> str:
    with pdfplumber.open(r["source"]) as pdf:
        pages = [{"n": i, "h": float(p.height)} for i, p in enumerate(pdf.pages, 1)]
    why = _errors(r["findings"])
    data = {
        "sha": r["sha256"], "file": r["file"], "pages": pages, "why": why[:6] + ([f"and {len(why) - 6} more"] if len(why) > 6 else []),
        "flagged": sorted({f["row"] for f in r["findings"] if f["severity"] == "error" and f.get("row") is not None}),
        "rows": [{"date": t["date"] or t["raw_date"], "description": t["description"], "amount": t["amount"], "balance": t["balance"],
                  "page": t["page"], "top": t["top"], "unclear": t["sign_source"] == "unresolved"} for t in r["transactions"]],
    }
    return page(r["file"], ITEM.replace("__DATA__", json.dumps(data).replace("<", "\\u003c")), nav=True)


def page_png(path: str, number: int) -> bytes:
    with _PDFIUM, pdfplumber.open(path) as pdf:
        if not 1 <= number <= len(pdf.pages):
            raise ReviewError("no such page")
        buf = io.BytesIO()
        pdf.pages[number - 1].to_image(resolution=int(72 * SCALE)).original.convert("RGB").save(buf, "PNG")
        return buf.getvalue()


def make_server(out_dir, by: str, port: int = 8000, manual_minutes=None) -> ThreadingHTTPServer:
    q = ReviewQueue(out_dir)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, kind="text/html; charset=utf-8"):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj), "application/json")

        def _local(self) -> bool:
            # Bank statements: refuse requests that a website in the same browser could cause.
            ok = (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")
            if not ok:
                self._json(403, {"error": "open this on the machine it runs on"})
            return ok

        def _source(self, sha):
            r = q.get(sha)
            src = r.get("source")
            if not src or not Path(src).exists() or sha256_file(src) != sha:
                raise ReviewError(f"the original PDF of {r['file']} has moved or changed. Run the batch again on its folder")
            return r

        def _guard(self, fn):
            try:
                fn()
            except ReviewError as e:
                self._json(409, {"error": str(e)})
            except (KeyError, TypeError, ValueError) as e:
                self._json(400, {"error": f"bad request: {e}"})
            except Exception as e:
                print(f"{self.path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": "something went wrong, nothing was saved"})

        def do_GET(self):
            if self._local():
                self._guard(self._get)

        def _get(self):
            parts = self.path.strip("/").split("/")
            if self.path == "/":
                self._send(200, queue_html(q))
            elif self.path == "/dashboard":
                self._send(200, render(measure(q.out, manual_minutes), nav=True))
            elif parts[0] == "s" and len(parts) == 2:
                self._send(200, item_html(self._source(parts[1])))
            elif parts[0] == "page" and len(parts) == 3:
                self._send(200, page_png(self._source(parts[1])["source"], int(parts[2].removesuffix(".png"))), "image/png")
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            # A JSON content type can't be sent across sites without a preflight, which this server never grants.
            if not self._local():
                return
            if self.headers.get("Content-Type") != "application/json":
                return self._json(415, {"error": "send JSON"})
            self._guard(self._post)

        def _post(self):
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1_000_000)))
            _, api, sha, action = self.path.split("/")
            self._source(sha)
            if api != "api" or action not in ("check", "decide"):
                self._json(404, {"error": "not found"})
            elif action == "check":
                st, unprinted = q.preview(sha, body.get("edits", []))
                why = list(dict.fromkeys(_errors([f.to_json() for f in st.errors])))
                self._json(200, {"passes": st.status == "accepted", "why": why[:8], "not_printed": unprinted,
                                 "on_you": [i + 1 for i in rests_on_reviewer(st)]})
            else:
                q.decide(sha, body["action"], by, body.get("edits"), body.get("note", ""), body.get("seconds"))
                left = q.waiting()
                self._json(200, {"next": f"/s/{left[0]['sha256']}" if left else "/"})

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server
