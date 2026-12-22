# Procedure: processing bank statements

For the person who runs this each day. Written for the synthetic demo; adjust names and times to your team.

## Every day

1. Put the new PDFs in the intake folder.
2. Run `python -m stmtflow batch intake/ -o out/ --csv`.
3. Check the summary. `failed` files were not read at all: see below.
4. Run `python -m stmtflow review out/ --by "Your name"` and work from the top. The oldest is first.
5. When the queue is empty, use the CSV files in `out/accepted/`. Never use anything from `out/review/`.

## Settling an exception

Look at the highlighted row on the page, not only at the extracted number. Then:

| The screen says | Usually means | Do this |
|---|---|---|
| Money in or out isn't clear | The document has one amount column and no sign | Choose In or Out from the description and the balance |
| Balance doesn't follow from the row before | A number was misread, or a row is missing between the two | Compare both rows with the page, fix the number or add the row |
| Rows don't add up, or don't match a printed total | A missing, extra or misread row | Count the rows on the page against the list |
| A dated line has no amount | A row may have been skipped | Add it, or reject if the page can't be read |
| Nothing on the document to check against | No balances and no totals are printed | Check another source, such as the bank portal, then approve with that as the reason |

Then press **Check again**.

- Checks pass: **Accept**. If the screen says a row rests on you, read that row twice.
- Checks fail and you have confirmed the rows from another source: **Approve without proof**, and write which source.
- Wrong customer, duplicate, unreadable or altered: **Reject**, and write why.

Never change a number just to make the checks pass. If the page itself doesn't add up, reject it and escalate.

## Files that failed

| Reason in `out/index.csv` | Do this |
|---|---|
| `no_text_layer` | It's a scan. Ask for the digital PDF |
| `unreadable` | Password-protected or damaged. Ask for it again |
| `no_table_header` | Not a statement, or a layout the tool doesn't know. Handle by hand and report the layout |

## Escalate the same day

- The page doesn't add up even though every row was read correctly. The document may have been altered.
- More than a few statements from one bank stop for the same reason. Its layout has probably changed.
- Something wrong was accepted. Find it in `out/decisions.jsonl` (settled by a person) or `out/run_log.jsonl` (accepted automatically).

## Every week

Open the dashboard and look at three things:

1. **Why statements stop.** Work on the longest bar first.
2. **Layouts that need the most help.** One layout fix can clear a whole group.
3. **Oldest waiting.** If it is over your agreed limit, the queue needs more time or fewer exceptions.

Also reread five random entries in `out/decisions.jsonl` against their PDFs. Ask someone other than the reviewer to do it.
