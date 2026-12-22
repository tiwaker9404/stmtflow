# Changelog

## 0.3.0

- `stmtflow review`: a queue where a person settles exceptions and the checks run again.
- `stmtflow dashboard`: share handled without anyone, waiting time, reasons, layouts, time per exception.
- A written daily procedure in `docs/procedure.md`, and CI.
- Fixed: two PDFs with the same name in different folders overwrote each other's result.
- Fixed: `--allow-unverified` was ignored for files already processed, because the cache didn't consider settings.
- Fixed: a statement that moved from review to accepted left its old result behind in `review/`.
- Extraction is unchanged, and so are the published accuracy figures.

## 0.2.0

- First public version.
