# Claude Code HIPAA-safe starter kit

A runnable starter kit for using **Claude Code** against billing / clinical /
PHI-bearing data **without letting any patient identifier reach the model**.

It is built around one idea:

> **De-identify PHI at the moment of ingestion, and enforce it mechanically with
> a hook — so a careless raw read of a patient file is *blocked*, not trusted.**

PHI never leaves the local machine and never enters Claude's context. That is the
compliance posture this kit gives you. Read [the legal reality](#the-legal-reality-read-this) below before you describe it to anyone — the framing matters.

This kit was distilled from a production setup at an ABA-therapy company; the
specifics have been generalized so you can drop it into your own repo and remap a
config block to your systems.

---

## What's in here

```
claude-code-hipaa-starter/
├── deid/
│   ├── deid.py              # the de-id helper (surrogate / initials / hash / redact)
│   └── README.md            # the one rule: de-identify at ingestion
├── .claude/
│   ├── settings.json        # wires the hook to run before every shell command
│   └── hooks/
│       ├── block_phi_dump.py    # portable Python hook (primary) — the enforcement layer
│       ├── block_phi_dump.ps1   # PowerShell twin (Windows-only setups)
│       └── phi_config.json      # adapt file/dump/allow patterns here — no code edits
├── skills/billing-dashboard/
│   └── SKILL.md             # worked-example skill: a billing/AR dashboard
├── scripts/
│   └── billing_dashboard.py # the generator the skill drives
└── sample_data/
    └── sample_claims.csv    # synthetic fake data — runs end to end out of the box
```

The three moving parts and how they relate:

| Part | Role |
|---|---|
| **`deid.py`** | The promise: every identifier becomes a non-identifying token at read time. |
| **`block_phi_dump`** (hook) | The enforcement: blocks raw reads that skip the promise. |
| **`billing-dashboard`** (skill + script) | The proof: a real workflow built on top, safely. |

---

## The architecture

```
   claims export (PHI on disk)
            │
            ▼
   ┌──────────────────────┐     reads a row
   │  your generator      │ ──────────────────┐
   │  (billing_dashboard) │                   ▼
   └──────────────────────┘        deidentify("Ayush Bhat") → "PT-0007"
            │                                  │
            │  only tokens + aggregates        │  name→id crosswalk stays in a
            ▼  flow onward                     ▼  LOCAL file, never transmitted
   HTML report + chat summary            (nothing identifiable
   (surrogate ids, payors, dollars)       ever reaches Claude)

   Meanwhile, before EVERY shell command Claude runs:
   ┌─────────────────────────────────────────────────────────┐
   │ block_phi_dump hook:                                      │
   │   references a PHI file?  AND  raw-read pattern?           │
   │     AND  no deid import / no HIPAA-EXEMPT?   → BLOCK       │
   │   otherwise                                  → ALLOW       │
   └─────────────────────────────────────────────────────────┘
```

The hook means the rule isn't just a convention you have to remember — the
harness physically stops a raw `cat claims.csv`, `pd.read_csv(...).head()`, or
`Import-Csv` before it can run.

---

## Quick start

1. **Copy** `deid/`, `.claude/`, `skills/`, and `scripts/` into your project repo.
2. **Verify the hook loads.** Open the project in Claude Code and run `/hooks` —
   you should see `block_phi_dump` registered on `PreToolUse`. If `python` isn't on
   your PATH (common on macOS), change it to `python3` in `.claude/settings.json`,
   or switch to the PowerShell twin (see that file's comment).
3. **Run the demo** (no real data needed):
   ```bash
   python scripts/billing_dashboard.py --claims sample_data/sample_claims.csv
   ```
   You'll get a KPI summary, a patient work-queue keyed by **surrogate ids**
   (`PT-0001`, ...), a flags list (one HIGH denial cluster, two WATCH
   underpayments, two FYI single-member payors), and a self-contained HTML file.
   Compare strategies with `--deid initials` vs `--deid surrogate` — only the
   patient label changes; every number is identical.
4. **Prove the hook works** — try to read the sample as raw PHI and watch it block:
   ```bash
   cat sample_data/sample_claims.csv
   ```
   Claude Code will refuse and explain why.

---

## Adapting it to your systems

You should only need to touch **two** files:

1. **`.claude/hooks/phi_config.json`** — tell the hook what your PHI files are
   called (`phi_file_patterns`) and which scripts you've audited as safe
   (`allow_tokens`). No code edits.
2. **`scripts/billing_dashboard.py` → `CONFIG`** — map your export's column
   headers, pick a `deid_strategy` (default `surrogate`), set thresholds.

To build a **new** safe analytic, copy `billing_dashboard.py` as a template:
import `deidentify`, de-identify every identifier column at ingestion, keep
outputs aggregate, and add the script's name to `allow_tokens` once you've
verified it. Then write a `SKILL.md` describing the workflow + approval gates.

---

## The legal reality (read this)

Be precise about what this gives you. The honest picture:

**HIPAA does not restrict de-identified data at all** (45 CFR 164.514(a)). So if
nothing crossing to the model is PHI, there is no disclosure and you don't need a
Business Associate Agreement (BAA). **That is the whole game** — guarantee the
boundary, and you're clear.

But "de-identified" is a legal term with a fixed bar. You must meet **one** of:

- **Safe Harbor** (§164.514(b)(2)) — strip all 18 identifier types *and* have no
  actual knowledge the remainder can re-identify. This is why the kit defaults to
  the **`surrogate`** strategy, not `initials`: an *arbitrary* code is permitted
  (§164.514(c)), but a code **derived from the name** — initials, a name-hash — is
  not, and re-identifies in a small population.
- **Expert Determination** (§164.514(b)(1)) — a qualified statistician certifies
  "very small" re-identification risk. The gold standard; costs a report.

To actually clear Safe Harbor, three rules — not just surrogate ids:
1. **Surrogate ids**, not initials or name-hashes (this kit's default). The
   name→id crosswalk stays local and is never transmitted.
2. **Generalize dates** — no per-patient calendar dates. Aggregate by date, or use
   relative offsets. (A date attached to an *aggregate* is fine; a date attached
   to an *individual* is identifier #3.)
3. **Suppress small cells** — a payor/clinic/code group with 1–2 patients can
   re-identify even with a surrogate id. Suppress below a threshold.

**Most small organizations cannot get a BAA from a frontier-model vendor.** If
that's you, a BAA is not the answer — *meeting the de-identification bar above is*.
Get **HIPAA counsel** to review your pipeline, and ideally an **Expert
Determination**, before relying on this in production.

**The hook is a safety net, not a guarantee.** It catches the common raw-read
footguns; it does not prove no PHI can escape (it can't see a screenshot you paste
or a file you upload — keep those PHI-free yourself). Keep the discipline
regardless.

---

## License / provenance

Generalized from an internal Odyssey Autism setup for sharing with peer
operators. No warranty — review and adapt for your own compliance requirements.
