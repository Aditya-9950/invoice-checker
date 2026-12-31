# The Invoice That Almost Got Paid: Aditya Unde

**Live app:** https://invoice-checker-the3lidkfmzst4b2otrp6m.streamlit.app/
**Demo video:** https://drive.google.com/file/d/1pLRj-czbHZhqyAUqVaCJjDmL-bWCQ2FH/view?usp=sharing

## The problem, in my words

A clerk at the council gets a supplier invoice and has to decide: can we pay this or not? Last month the same invoice got paid twice. So the real problem isn't reading invoices faster. It's making sure the clerk knows what's safe to pay, what isn't, and why.

AI is good at reading messy invoices, but it can misread a number, and it has no idea what was paid last month. So I split the job into three parts:
- the AI only reads the invoice
- plain code checks it, and that code is tested
- the clerk makes the final call

The app never approves anything by itself. The best it will ever say is "No issues found, clerk to confirm".

## Questions I asked (and the answers), and questions I'd still ask

I sent these to the council. [If they replied, add their answers here. If not: "I didn't get a reply before the deadline, so I went with the assumptions below."]

1. What date format do your suppliers use? US month-first, or a mix?
2. How far back should I look for duplicates? I went with 90 days for "same supplier, same amount".
3. Do you have a supplier list with bank details I can compare against?
4. If the app blocks an invoice, say an exact duplicate, who's allowed to override it: the clerk, or a supervisor?
5. How do you deal with credit notes (negative totals)?
6. Is it okay to send invoices to an outside AI service, and how long can that service keep them? (Claude Opus 5.6 keeps data for 30 days.)

One I'd still ask: should a clerk be able to edit their way past a duplicate block? I don't think so. I think a supervisor should have to sign off.

## Assumptions I made

- **It's a US city council.** So amounts are in USD, there's sales tax (often $0, since councils are usually exempt), and suppliers are identified by their EIN.
- **Dates are month-first (MM/DD) unless the invoice proves otherwise.** For example, `14/12/2026` can only be day-first. Another case is when reading it month-first would put the due date before the invoice date. Either way, the app shows the clerk how it read the dates.
- **Exact duplicate = same supplier and same invoice number**, after cleaning them up (`INV-0042`, `INV0042` and `inv 42` all match, and so do `Acme Ltd` and `Acme Limited`). This blocks approval, even if the amount is different.
- **Possible duplicate = same supplier and same total within 90 days.** That's just a warning, and the app shows the earlier invoice next to it.
- **Bank details have to match the supplier record.** If they don't, the app tells the clerk to call the supplier using the number on file, not the one on the invoice, because a fake invoice will have the scammer's number on it.
- **Past payments and the supplier list come from two seed files** (`data/seed/history.json`, `data/seed/suppliers.json`). They stand in for the council's real finance system.

## What I built and how to run it

It's a Streamlit app. You upload an invoice (PDF, PNG or JPG, up to 10 MB and 5 pages) and you get:

- the document on one side and what the AI read on the other
- a banner at the top: **Blocked**, **Needs a human look** (with the reasons), or **No issues found, clerk to confirm**
- one plain-English line per check, like "Line items add up to $2,560.00, but the subtotal says $2,650.00 (difference $90.00)"
- **Correct a misread field:** if the AI got something wrong, the clerk can fix it and every check runs again. The AI's original reading is kept, and if a fix makes a problem go away, the app lists it under "Cleared by your corrections" so nothing disappears quietly.
- **Mark as approved:** the button doesn't work while there's an exact duplicate, and if there are any issues the clerk has to tick "I checked the issues above against the document" first. Once approved, the invoice goes into this browser session's payment history (a refresh clears it), so if the same invoice comes in again during the session, it gets blocked.

**The checks, in the order they run** (`checks.py`; all money is `Decimal`, never float):

| Check | Fails / blocks when | Warns when |
|---|---|---|
| Missing fields | there's no supplier, invoice number, invoice date or amount due | there's no due date or no line items |
| Duplicates | the same supplier and invoice number were already paid (blocks) | same supplier, same total, within 90 days |
| Maths | line items don't add up to the subtotal, or subtotal + tax + shipping − discount doesn't equal the total | none |
| Amount due | it's negative (maybe a credit note) | it's $0.00 |
| Bank details | the routing number fails its check digit, or the details don't match the supplier record | the supplier isn't on record |
| Dates | the due date is before the invoice date, or the formats are mixed | it read the dates day-first, a date is in the future, or a date can't be read |

**Main files:** `models.py` (the invoice fields), `extract.py` (the AI call), `checks.py`, `corrections.py`, `approvals.py`, `history.py`, `suppliers.py`, `demo.py`, `app.py`.

**How the AI part works (`extract.py`):** it sends the invoice to Claude (`claude-opus-5-6`) and asks for the answer in a fixed format. Before using the answer, it checks whether the AI refused, got cut off, or returned something broken; a broken answer gets one retry. The prompt tells it to copy values exactly and not do any maths. To keep costs down, it shrinks big images, rejects PDFs over 5 pages before calling the AI, and remembers files it has already read so the same file never costs twice.

**To run it on Windows:**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\streamlit run app.py
```

For live AI reading, put `ANTHROPIC_API_KEY = "..."` in `.streamlit/secrets.toml`. Without a key, or with `DEMO_MODE = true`, it runs in demo mode.

## How I checked it works

- **243 tests, all passing** (`pytest`). Some of the ones I specifically wanted:
  - `0.10 + 0.20` comes out as exactly `0.30`
  - 90 days apart gives a warning, 91 days doesn't
  - a routing number that's valid but doesn't match the supplier record still fails
  - `14/12/2026` gets read day-first
  - a correction that clears a block still shows up under "Cleared by your corrections"
- **Each test invoice gets exactly the result I wrote down for it beforehand** (`tests/test_pipeline.py` against `tests/invoices/ground_truth.json`).
- **Checked in the browser in demo mode:** every test invoice, fixing invoice 03, and approving an invoice. "Approve, then the same invoice is sent again, and it gets blocked" is covered by an automated test, because demo mode can only read the 7 original files (re-uploading the same file just shows "Approved by you").
- **I ran the tests myself after every step** and committed each step on its own, so the git history shows how it was built.

Full results are in [docs/VERIFICATION_LOG.md](docs/VERIFICATION_LOG.md).

| Invoice | What's wrong with it | What the app says |
|---|---|---|
| 01 clean | nothing | No issues found, clerk to confirm |
| 02 bad maths | line items don't add up to the subtotal | Needs a human look |
| 03 exact duplicate | already paid | Blocked |
| 04 possible duplicate | same supplier and amount, different number | Needs a human look (warning) |
| 05 bank details changed | new bank account | Needs a human look |
| 06 missing invoice number | no invoice number | Needs a human look |
| 07 date format conflict | `14/12/2026` | Needs a human look (read day-first) |

## How I used AI tools

I built this step by step with Claude Code, in one chat (the transcript is attached). Claude wrote most of the code. My part was:
- deciding what to build
- running every test myself
- reading through the code
- committing each step
- pushing back when I didn't agree

I also used a second Claude chat to understand the brief, plan my questions for the council, sort out git and PowerShell errors, and help me draft this README, which I then went through and edited.

Things I decided or changed:

- **US dates by default**, only flagged when the invoice contradicts that, instead of guessing every time.
- **$0.00 and negative totals get their own check.** A −$50.00 credit note passes the maths check because the numbers add up, but you still shouldn't pay it like an invoice. That also meant changing the model so the AI returns credits as negative numbers.
- **A 10 MB upload limit and a 5-page cap**, so one upload can't run up a big AI bill.
- **Mark as approved.** Without it, the duplicate check never finds out what was approved in the app, which is exactly how an invoice gets paid twice.
- **Being upfront about demo mode.** When I ran out of API credit, I'd rather show saved readings with a clear banner than show results I can't back up.

Things that went wrong along the way:
- Claude first used the SDK's `parse()`, which hides a refusal until it's too late. Its own tests caught that.
- My secrets file wasn't being picked up, because PowerShell had saved it with a hidden BOM character at the start.
- One commit never actually happened. Claude noticed and stopped before building the next step on top of it.
- Right after I pushed the approvals update, **Mark as approved crashed on Streamlit Cloud** with a `TypeError` in `PaidInvoice`. The code on GitHub was right and the tests passed locally, but Streamlit Cloud had kept the old `history.py` loaded. Rebooting the app fixed it, and approving now works on the live link. Lesson: reboot the app after deploying changes to more than one module.

## What I'd do next with more time

1. **Run the real AI on all the test invoices, plus some actual phone photos**, and see how accurately it reads each field.
2. **Make blocks need a supervisor.** Right now a clerk's correction can lift a duplicate block. The app shows it loudly, but doesn't stop it.
3. **Save approvals and corrections to a database**, with who did what and when, so there's a proper audit trail. Right now they only last for the browser session.
4. **Check the supplier's EIN** against the supplier record too.
5. Editable line items, uploading several invoices at once, matching against purchase orders, and proper council logins instead of one shared password.

## Known limits

- **I haven't tested the live AI reading.** I didn't have API credit, so the live app runs in **demo mode**. The 7 test invoices use hand-checked readings from `ground_truth.json`, but the checks running on them are the real code. So the demo shows what the checks do, **not how accurately the AI reads.** The AI code itself is only tested against a fake API server.
- **The 7 test invoices are clean PDFs I generated.** I also made 5 messy files (`tests/messy/`): a simulated sideways, blurry phone photo, a 6-page PDF, a broken PDF, a renamed .txt and a password-protected PDF. The app catches the bad files before any AI call, but there's still no real scan or phone photo, and nothing fixes a sideways photo or checks for blur before it goes to the AI.
- **Approvals and corrections reset** when the app restarts.
- Claude Opus 5.6 needs Anthropic to keep the data for 30 days, which the council would have to agree to.

## Demo: https://drive.google.com/file/d/1pLRj-czbHZhqyAUqVaCJjDmL-bWCQ2FH/view?usp=sharing
