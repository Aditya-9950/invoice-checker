# Questions for the council, and the assumptions I made

The brief left some decisions to the council. Below are the questions I'd want them to answer. For each one: why it matters, what I assumed while waiting, and what the app does now. If the council's answer is different, the "what would change" line shows how much work it would be.

## The six questions

### 1. What date format do your suppliers use? US month-first, or a mix?

- **Why it matters:** `03/04/2026` is March 4 in the US and 3 April in most other places. A misread date can make an invoice look overdue, or not yet due.
- **What I assumed:** US month-first (MM/DD/YYYY), because it's a US city council.
- **What the app does:**
  - It reads dates month-first unless the invoice proves otherwise: a date like `14/12/2026` can only be day-first, and reading month-first would put the due date before the invoice date.
  - When it reads day-first it warns the clerk, and it always shows each date as printed next to how it read it.
  - If one invoice mixes both formats, that's a fail.
- **What would change:** if many suppliers write day-first, a per-supplier date format in the supplier list would be better than guessing per invoice.

### 2. How far back should I look for duplicates?

- **Why it matters:** "same supplier, same amount" is normal for monthly contracts, so a window that's too long floods the clerk with warnings. One that's too short misses a resent invoice.
- **What I assumed:** 90 days either side of the invoice date for a **possible** duplicate (same supplier, same total). An **exact** duplicate (same supplier, same invoice number) is searched across all history.
- **What the app does:**
  - A possible duplicate is a warning, shown next to the earlier invoice.
  - An exact duplicate blocks approval, even if the amount differs.
- **What would change:** a single constant, `POSSIBLE_DUPLICATE_WINDOW_DAYS` in `checks.py`. Recurring invoices are a related question: see question 2a below.

#### 2a. Follow-up: how should recurring invoices be handled?

- **The issue:** a supplier billing the same fixed amount every month, e.g. a cleaning contract, will trigger "possible duplicate" every month.
- **What I assumed:** nothing special. The warning appears, and the clerk compares with the earlier invoice, which is shown next to it.
- **What would change:** a list of known recurring contracts (supplier + amount + frequency) could lower this to an information note when the dates are about a period apart.

### 3. Do you have a supplier list with bank details I can compare against?

- **Why it matters:** changed bank details is the most common invoice fraud. A fake invoice copies the real supplier's look but carries the fraudster's account. The routing check digit can't catch it, because a fraudster's routing number is a real one (test invoice 05 shows this).
- **What I assumed:** the council has a supplier record with each supplier's EIN, routing number and account number. I used a sample file (`data/seed/suppliers.json`) with 4 fictional suppliers.
- **What the app does:**
  - If the bank details differ from the record, that's a fail, and the clerk is told to confirm using the contact details on file, not those on the invoice.
  - A supplier not on record gets a warning.
  - The app only ever shows the last 4 digits of an account number.
- **Follow-up questions:**
  - Do your supplier records hold the full account numbers? If invoices show masked numbers like `****0264`, the app can only compare the visible digits, and it says so.
  - Should the supplier's EIN also be compared with the record? Not built yet, but it would use the same pattern.

### 4. If the app blocks an invoice, say an exact duplicate, who's allowed to override it: the clerk, or a supervisor?

- **Why it matters:** a block that anyone can lift isn't much of a control, but a block nobody can lift stops genuine invoices that were misread.
- **What I assumed:** that nobody overrides a block in the app.
  - The "Mark as approved" button is off while an exact duplicate is shown.
  - The clerk handles it outside the tool, e.g. by contacting the supplier.
- **But:** a clerk can still get past a block by correcting a field. See the supervisor question below.

### 5. How do you deal with credit notes (negative totals)?

This one has its own section below, because it changed the data model.

### 6. Is it okay to send invoices to an outside AI service, and how long can that service keep them?

- **Why it matters:** invoices hold supplier bank details, and sometimes names and addresses of people. The council may have rules about where that data can go.
- **What I assumed:** that it's allowed for this prototype.
  - The model I use, Claude Opus 5.6, needs the API account to allow 30-day data retention. So Anthropic may keep each invoice for up to 30 days.
  - Under a zero-data-retention agreement, a different model would be needed.
- **What the app does:**
  - It sends only the uploaded file and an instruction, and nothing is stored by the app itself.
  - Readings are cached in the server's memory by file fingerprint, so the same file isn't sent twice. That cache is shared by everyone using the app, and it's lost on restart.
- **What would change:** if the answer is "no outside services", reading would need a model hosted by the council. The checks wouldn't change, because they never see the AI.

## Credit notes

**The question:** when a supplier sends a credit note, a document with a negative total that reduces what the council owes, how should it be handled? Is it ever approved through the same process as an invoice, or does it go to a separate process that offsets it against a future payment?

- **Why it matters:** a credit note's maths is correct (a −$50.00 total can add up perfectly), so the maths check passes it. But paying it like an invoice would send money the wrong way, or confuse the payment run.
- **What I assumed:** credit notes must never go through the invoice-approval path.
- **What the app does:**
  - **The AI is told to return credits as negative numbers.** The model's description of the total says that `-50.00`, `(50.00)` and `50.00 CR` are all negative.
  - **The "Amount due" check:**
    - negative is a **fail**: "this may be a credit note and must not be paid as an invoice"
    - $0.00 is a **warning**
  - **"Mark as approved" is off for any amount of $0.00 or less:** "there is nothing to approve for payment".
- **What would change:** if the council wants credit notes recorded through the tool, they'd need their own record type and their own "apply credit" step, not "Mark as approved".

## Who can lift a block: should a supervisor have to sign off?

**The question:** should a clerk be able to edit their way past a duplicate block? I don't think so. I think a supervisor should have to sign off.

- **Why it matters:** the correction feature lets a clerk fix a field the AI misread, which is needed, because AI misreads happen. But the same feature means a clerk can change `INV0042` to `INV0043` and the exact-duplicate block goes away.
  - Sometimes that's the right fix: the AI really did misread the number.
  - Sometimes it's an error, or fraud.
- **What the app does now:**
  - The checks run on the AI's original reading and on the corrected one.
  - Anything a correction cleared is listed under **"Cleared by your corrections"** with its original reason, and the clerk must tick a confirmation box before approving.
  - So nothing disappears quietly, but nothing stops it either. I checked this on test invoice 03.
- **What I'd suggest:**
  - A correction can lower a **warning**, but if it lifts a **block**, approval needs a second person (a supervisor) to sign off.
  - Every correction should be recorded with who made it and when.
  - This isn't built: the app has no user accounts, and approvals last only for the browser session.

## Other assumptions

- **US city council:** amounts in USD, sales tax usually $0 because the council is tax-exempt, and suppliers identified by their EIN. The test invoices are billed to the fictional City of Fernhaven.
- **Matching invoice numbers and supplier names:** numbers are compared after removing punctuation, spaces and leading zeros. `INV-0042`, `INV0042` and `inv 42` match, and so do `A-01` and `A-1`. Supplier names ignore legal endings: `Acme Ltd` matches `Acme Limited`.
- **Invoice size:** a PDF of up to 5 pages, or a photo or scan, up to 10 MB. Longer PDFs are refused with a message asking for only the invoice pages. I'd ask the council how long their longest invoices are.
- **Past payments and the supplier list** come from the two seed files in `data/seed/`, standing in for the council's finance system.
- **Approvals last only for the browser session.** Refreshing the page clears them, and two clerks don't see each other's approvals. A real version would write to the finance system.
- **The tool never approves anything by itself.** The best it ever says is "No issues found", and the clerk still compares the fields with the document and clicks the button.
