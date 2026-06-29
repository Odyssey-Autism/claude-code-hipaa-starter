---
name: billing-dashboard
description: "Build a self-contained HTML billing / accounts-receivable dashboard from a claims export, with patient identifiers de-identified at ingestion so no PHI ever reaches the model. KPI scorecard (realization, net collection, denial rate, outstanding AR), AR aging, and an auto-flag engine (denial clusters, payor underpayment, single-member payors). Two approval gates: review the flags in chat, then optionally draft the email. Triggers on 'billing dashboard', '/billing-dashboard', 'AR dashboard', 'dashboard for <billing manager>'. This is the worked example of the HIPAA-safe pattern — copy it and adapt the CONFIG to your own service."
---

# Billing / AR Dashboard (worked example)

This skill is the worked example in the **Claude Code HIPAA-safe starter kit**.
It shows how to turn a PHI-bearing claims export into a shareable dashboard
*without any patient identifier ever reaching Claude / Anthropic's servers*.

The pattern it demonstrates — copy this for your own analytics skills:
1. **De-identify at ingestion.** The generator converts the patient column to a
   token the moment it reads each row (`deid.deidentify`). Raw names are never
   stored, printed, returned, or written.
2. **The hook backs you up.** `.claude/hooks/block_phi_dump.py` blocks any raw
   read of a claims export that doesn't go through the helper — so a careless
   `cat claims.csv` is *prevented*, not trusted.
3. **Outputs are aggregate-only.** The HTML and the chat summary contain tokens,
   payors, codes, and dollars — safe to attach in an internal email.
4. **Human approval gates.** Claude shows you the flags first; nothing leaves
   your machine until you say so.

Generator: `scripts/billing_dashboard.py`. Helper: `deid/deid.py`.

---

## HIPAA posture (read this — don't overclaim)
- The defensible claim is **"PHI never leaves the local machine and never reaches
  the model."** De-identified data is not PHI and is not restricted by HIPAA
  (45 CFR 164.514(a)) — so if the boundary holds, no BAA is required.
- **Most orgs can't get a BAA from a frontier-model vendor. That's fine — meeting
  the de-identification bar is the answer, not the BAA.** To clear Safe Harbor:
  1. Use the **`surrogate`** strategy (default), not `initials`/`hash`. An
     arbitrary id is permitted (§164.514(c)); a name-*derived* code is not.
  2. **Generalize dates** — aggregate by date or use relative offsets; never
     surface a per-patient calendar date.
  3. **Suppress small cells** — a payor/clinic group with 1–2 patients can
     re-identify even with a surrogate id (`min_cell_patients` in CONFIG).
- Treat dashboard outputs as *internal*. For production, get **HIPAA counsel** and
  ideally an **Expert Determination** (§164.514(b)(1)) of the pipeline.
- The name→id crosswalk (`~/.phi_crosswalk.json`) holds real names: it is **local
  PHI** — never commit it, never transmit it, keep it on an encrypted disk.

---

## Step 1 — Find the claims export
Locate the newest claims export your billing system produced (named to match a
pattern in `.claude/hooks/phi_config.json`). **Do not `cat` / `head` / `Import-Csv`
it** — the PHI hook will block that. To confirm a path, list the directory
(`ls`) rather than reading the file.

If you can't find one, ask the user to export it.

## Step 2 — Adapt the CONFIG (first run only)
Open `scripts/billing_dashboard.py` and edit the `CONFIG` block:
- **`columns`** — map your export's actual header names to the fields the engine
  expects (patient, payor, code, dos, billed, allowed, paid, denial).
- **`deid_strategy`** — `"initials"` (readable) | `"hash"` (irreversible) | `"redact"`.
- **thresholds** — denial-cluster dollar floor, AR aging bucket edges.

Nothing below the CONFIG block needs editing for a basic adaptation.

## Step 3 — Generate
```bash
python scripts/billing_dashboard.py --claims "<path to claims export>" --out "<out>.html"
```
Writes a self-contained HTML dashboard and prints headline KPIs + the FLAGS list
to stdout. Use `--today YYYY-MM-DD` to override the as-of date (defaults to the
latest date of service in the file).

## Step 4 — GATE 1: review the flags in chat
Render the FLAGS list + headline KPIs from stdout, grouped HIGH / WATCH / FYI.
Interpret anything material:
- **Denial clusters** — distinguish *broad* (systemic; investigate the payor)
  from *single-patient* (one auth/eligibility issue).
- **Paid below allowed** — possible underpayment to chase.
- **Single-member payors** — never read a payor-level rate off one patient.

Do **not** send anything yet. Wait for the user's review.

## Step 5 — GATE 2 (optional): draft the email
Ask: *"Draft an email to the billing manager with the dashboard attached? [yes / skip]"*
- **yes** → draft an email whose **body is a short pointer** ("open the attached
  dashboard"), with the HTML file attached. Never paste tables inline. Open the
  draft for review; never auto-send. (On Windows with Outlook this is a COM
  `.Display()` draft; on Mac/Linux, save the `.html` and the body text and let the
  user attach via their mail client — the kit does not bundle a mailer.)
- **skip** → stop; the HTML is on disk for manual use.

---

## The auto-flags (what the engine checks)
Logic in `scripts/billing_dashboard.py :: compute_flags`. Severity HIGH→WATCH→FYI.
1. **Denial cluster** by payor over the dollar floor — labeled *broad: N patients*
   (systemic) vs *single-patient*.
2. **Paid below allowed** — payor paid < 90% of allowed (excludes single-member payors).
3. **Single-member payor** — flagged so you don't model a payor rate off one patient.

Add your own checks here (e.g. payor-allowed-below-contract if you load a rate
table, Medicaid patient-responsibility, pricing drift). Keep every check
operating on de-identified, aggregated data.

## Notes
- Standard-library Python only (no pandas needed). Runs on Windows / macOS / Linux.
- The HTML is self-contained (inline CSS) — double-click opens it in any browser.
- This skill *generates and reviews*; it does not auto-distribute.
