# Verification log

What the app showed for each of the 7 test invoices in **demo mode**, compared with the result I wrote down for each one in [`tests/invoices/ground_truth.json`](../tests/invoices/ground_truth.json) before writing the checks.

**Live AI reading was not tested.** I had no API credit, so no invoice was read by Claude. In demo mode the AI reading step is replaced with the hand-checked readings from `ground_truth.json`, and the checks that run on them are the real code. These results show what the checks do, not how accurately the AI reads. The AI code (`extract.py`) is only tested against a fake API server (`tests/test_extract.py`).

## How this was run

- **Date:** 12/31/2026. **Code:** commit `e2d9bb1` on `main`.
- **Mode:** demo mode (no API key), choosing each invoice from "Try a test invoice".
- **How the output was captured:** I ran `app.py` headless with Streamlit's `AppTest`, picked each invoice in turn and copied what the page showed: the banner, each issue line, the dates as read, and whether "Mark as approved" was on. The AI call was replaced with a function that fails if it's ever called, and it never was.
- **Also clicked through in the browser**, with the saved readings in place of the AI: invoices 02, 03, 05 and 07, correcting the invoice number on 03, and approving 02.
- **Automated tests:** `pytest`: 243 passed.

## Summary

| Invoice | Expected | App showed | Flags expected | Flags shown | Match |
|---|---|---|---|---|---|
| 01 Clean | No issues | No issues found | none | none | ✅ |
| 02 Bad maths | Needs review | Needs a human look (1 issue) | `line_items_subtotal_mismatch` | Lines vs subtotal | ✅ |
| 03 Exact duplicate | Blocked | Blocked: do not approve | `exact_duplicate` | Exact duplicate | ✅ |
| 04 Possible duplicate | Needs review | Needs a human look (1 issue) | `possible_duplicate` | Possible duplicate | ✅ |
| 05 Bank details changed | Needs review | Needs a human look (1 issue) | `bank_details_changed` | Bank details | ✅ |
| 06 Missing invoice number | Needs review | Needs a human look (2 issues) | `missing_invoice_number` | Invoice number, plus Exact duplicate "could not run" | ✅ * |
| 07 Date format conflict | Needs review | Needs a human look (1 issue) | `date_format_conflict` | Date format | ✅ |

\* The second line on 06 is expected: without an invoice number, the exact-duplicate check can't run, and the app says so. `tests/test_pipeline.py` lists it as a known knock-on.

All 7 match. Every date the app read also matches the expected date (see the details below).

Invoice 08 (a phone photo of invoice 01) is not included. It hasn't been made yet, and demo mode only offers the 7 PDFs.

## Details

The text below is copied exactly from the page.

### 01 · Clean

- **Expected:** no issues. Both dates could be read either way, but nothing contradicts US format, so they must not be flagged.
- **Banner:** **No issues found.** Compare the fields with the document, then approve as usual.
- **Issues:** none. Passed checks (15).
- **Dates:** invoice 12/08/2026 (read as 12/08/2026), due 01/07/2027 (read as 01/07/2027). Expected 2026-12-08 and 2027-01-07. ✅
- **Mark as approved:** on, and no confirmation box is needed.

### 02 · Bad maths

- **Expected:** needs review. The lines add up to $2,560.00, the printed subtotal is $2,650.00, a difference of $90.00.
- **Banner:** **Needs a human look:** 1 issue listed below.
- **Issue (fail):** **Lines vs subtotal:** Line items add up to $2,560.00, but the subtotal says $2,650.00 (difference $90.00).
- **Dates:** 12/01/2026 and 12/31/2026, as expected. ✅
- **Mark as approved:** off until the clerk ticks "I checked the issues above against the document."
- **In the browser:** I ticked the box and approved it. It appeared under "Approved this session (1)" and the decision section went away.

### 03 · Exact duplicate

- **Expected:** blocked. It matches INV-0042 in the history, paid 12/04/2026. One flag only: the exact duplicate replaces the possible duplicate.
- **Banner:** **Blocked: do not approve.** Same supplier and invoice number as INV-0042, already paid on 12/04/2026. Approval blocked.
- **Issue (fail):** **Exact duplicate:** the same reason. The comparison table shows this invoice (INV0042, not paid) next to the paid one (INV-0042, paid 12/04/2026).
- **Dates:** 11/20/2026 and 12/20/2026, as expected. ✅
- **Mark as approved:** off. "Mark as approved is off:" with the reason above.
- **In the browser:** I changed the invoice number to INV0043.
  - The block went away, and the app listed it under "Cleared by your corrections" with the original reason.
  - The possible-duplicate check then caught the same supplier and the same $486.40, so the invoice still showed "Needs a human look".

### 04 · Possible duplicate

- **Expected:** needs review, a warning and not a block. TP-1121 (11/02/2026, $12,600.00, paid 11/25/2026) must be shown next to it.
- **Banner:** **Needs a human look:** 1 issue listed below.
- **Issue (warning):** **Possible duplicate:** Same supplier and amount ($12,600.00) as TP-1121 dated 11/02/2026. Check it is not the same work billed twice.
- **Dates:** 12/14/2026 and 01/13/2027, as expected. ✅
- **Mark as approved:** off until the box is ticked.

### 05 · Bank details changed

- **Expected:** needs review. The routing number on the invoice passes its check digit, so only the comparison with the supplier record catches this.
- **Banner:** **Needs a human look:** 1 issue listed below.
- **Issue (fail):** **Bank details:** Bank details differ from the supplier record: routing 115029688 (record 091337423), account ending 5530 (record ending 8859). Confirm with the supplier using the contact details on file, not those on this invoice.
- **Dates:** 12/01/2026 and 12/31/2026, as expected. ✅
- **Mark as approved:** off until the box is ticked. The account number in the fields table is shown only as ••••5530.

### 06 · Missing invoice number

- **Expected:** needs review. The invoice number must be left empty, not filled in from the PO number. The masked account ****0264 matches the record's last 4 digits, which is shown as information, not a flag.
- **Banner:** **Needs a human look:** 2 issues listed below.
- **Issue (fail):** **Invoice number:** Invoice number not found on the invoice.
- **Issue (warning):** **Exact duplicate:** No invoice number, so the exact duplicate check could not run.
- **Dates:** 12/10/2026 and 01/09/2027, as expected. ✅
- **Mark as approved:** off. "Can't record the approval without the invoice number. Correct the field above if it is printed on the document."

### 07 · Date format conflict

- **Expected:** needs review. The raw dates are copied exactly (14/12/2026, 13/01/2027), read day-first, and flagged for the clerk.
- **Banner:** **Needs a human look:** 1 issue listed below.
- **Issue (warning):** **Date format:** Dates are written day-first (14/12/2026 cannot be month-first). Read as invoice 12/14/2026, due 01/13/2027; please confirm.
- **Dates:** "14/12/2026 (read as 12/14/2026)" and "13/01/2027 (read as 01/13/2027)". Expected 2026-12-14 and 2027-01-13. ✅
- **Mark as approved:** off until the box is ticked.

## Other things checked

- **A new file in demo mode:** uploading a PDF that isn't one of the 7 shows "Live reading needs an API key with credit…", and no AI call is made.
- **Approving, then the same invoice sent again:** covered by an automated test (`test_a_resent_copy_of_an_approved_invoice_is_blocked`).
  - The test approves 01, then uploads the same invoice as a new file. It comes back **Blocked** with "already approved on 12/31/2026".
  - Re-opening the exact same file shows the "Approved by you" banner instead, so the invoice isn't called a duplicate of itself.
  - In demo mode only the 7 original files can be read, so the "new file" case can't be clicked through by hand.
