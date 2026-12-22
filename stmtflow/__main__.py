"""Command line: python -m stmtflow extract|batch|review|dashboard|synth ..."""
from __future__ import annotations

import argparse
import json
import sys

from .models import Config
from .pipeline import extract, process_batch


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="stmtflow", description="Self-verifying extraction from digital PDF bank statements")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("extract", help="one PDF -> JSON on stdout (exit 0 accepted, 3 review, 4 failed)")
    e.add_argument("pdf")
    e.add_argument("--allow-unverified", action="store_true", help="accept statements with nothing to check against")

    b = sub.add_parser("batch", help="many PDFs -> accepted/ review/ failed/ folders, run log, layout report")
    b.add_argument("inputs", nargs="+", help="PDF files or folders (searched recursively)")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("-w", "--workers", type=int, default=2)
    b.add_argument("--csv", action="store_true", help="also write a CSV next to each accepted JSON")
    b.add_argument("--no-cache", action="store_true")
    b.add_argument("--allow-unverified", action="store_true")

    r = sub.add_parser("review", help="open the review queue of a batch folder in the browser (this machine only)")
    r.add_argument("out", help="the folder batch wrote to")
    r.add_argument("--by", required=True, help="reviewer's name, recorded with every decision")
    r.add_argument("--port", type=int, default=8000)
    r.add_argument("--manual-minutes", type=float, help="your own figure for doing one statement by hand; adds a before/after to the dashboard")

    d = sub.add_parser("dashboard", help="write the dashboard to OUT/dashboard.html and print the numbers")
    d.add_argument("out")
    d.add_argument("--manual-minutes", type=float)

    s = sub.add_parser("synth", help="generate N synthetic statements with exact ground truth")
    s.add_argument("out")
    s.add_argument("-n", type=int, default=50)
    s.add_argument("--first", type=int, default=1)

    a = ap.parse_args(argv)
    if a.cmd == "extract":
        st = extract(a.pdf, Config(allow_unverified=a.allow_unverified))
        print(json.dumps(st.to_json(), indent=2, ensure_ascii=False))
        return {"accepted": 0, "accepted_unverified": 0, "review": 3}.get(st.status, 4)
    if a.cmd == "batch":
        def prog(i, n, r):
            print(f"[{i}/{n}] {r['file']}: {r['status']}", file=sys.stderr)
        summary = process_batch(a.inputs, a.out, Config(allow_unverified=a.allow_unverified), workers=a.workers,
                                csv_out=a.csv, use_cache=not a.no_cache, progress=prog)
        print(json.dumps({k: v for k, v in summary.items() if k != "layouts"}, indent=2))
        return 0
    if a.cmd == "review":
        from .webapp import make_server
        server = make_server(a.out, a.by, a.port, a.manual_minutes)
        print(f"Review queue: http://127.0.0.1:{server.server_address[1]}  (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    if a.cmd == "dashboard":
        from pathlib import Path
        from .dashboard import measure, render
        m = measure(a.out, a.manual_minutes)
        target = Path(a.out) / "dashboard.html"
        target.write_text(render(m), encoding="utf-8")
        print(json.dumps(m, indent=2))
        print(f"wrote {target}", file=sys.stderr)
        return 0
    if a.cmd == "synth":
        from .synth import generate_corpus
        paths = generate_corpus(a.out, range(a.first, a.first + a.n))
        print(f"wrote {len(paths)} PDFs with .truth.json files to {a.out}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
