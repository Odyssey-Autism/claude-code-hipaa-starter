# De-identification at ingestion

`deid.py` is the spine of the whole pattern. One rule:

> **De-identify every patient identifier at the moment you read it — before it
> can reach stdout, a file, an HTML report, or anything Claude reads.**

Claude (and the model vendor's servers) must never see a raw identifier. That
single discipline is what makes it safe to use Claude Code against billing/clinical
data: the PHI never leaves your machine and never enters the model's context.
De-identified data is not PHI and is not restricted by HIPAA (45 CFR 164.514(a)),
so a clean boundary means no BAA is required.

## Usage

```python
from deid import deidentify

# At the point of ingestion — the raw name exists only for this one line:
pid = deidentify(row.get("Patient Name"))   # "Ayush Bhat" -> "PT-0007"
# From here on you only handle `pid`. The name string is gone.
```

## Strategies

| strategy | example | when to use |
|---|---|---|
| `"surrogate"` (default) | `Ayush Bhat` → `PT-0007` | **The compliant default.** An *arbitrary* id assigned in first-seen order, not derived from the name. Permitted as a re-identification code under §164.514(c). Stable across runs; resolve locally with `who_is()`. |
| `"initials"` | `Ayush Bhat` → `AyBh` | Readable but a **name-derived** code — does *not* meet Safe Harbor. Internal artifacts that never reach the model only. |
| `"hash"` | `Ayush Bhat` → `pt_4f9a2c` | Salted SHA-256. Irreversible, but still **derived** from the name, so prefer `surrogate` for strict Safe Harbor. Set `DEID_SALT`. |
| `"redact"` | `Ayush Bhat` → `[REDACTED]` | Pure aggregate reporting where individuals never need distinguishing. |

```python
deidentify(name)                       # surrogate (default)
deidentify(name, "initials")
deidentify(name, "hash")               # uses DEID_SALT env var
deidentify(name, "redact")
who_is("PT-0007")                      # LOCAL lookup: id -> real name (your eyes only)
```

Run `python deid.py` to see all strategies side by side. Note the surrogate id is
stable: the same name yields the same id every time.

## The crosswalk (surrogate strategy)

The name→id map persists to `~/.phi_crosswalk.json` (override with env
`DEID_CROSSWALK`). It holds **real names** — that is fine, it is *local* PHI inside
your control. Hard rules:

- **Never commit it.** (A `.gitignore` entry ships with this kit.)
- **Never transmit it** — not to the model, not in an email, not to a teammate.
- Keep it on an **encrypted disk**.
- `who_is()` is for *your* local use only. Never surface its result into chat.

## Surrogate vs. initials/hash — why the default changed

HIPAA Safe Harbor (§164.514(b)(2)) bars "any other unique identifying number,
characteristic, or **code**" — and specifically any code *derived from* the
individual's information. Initials and a name-hash are both derived from the name,
so they fail Safe Harbor and re-identify in a small population. An **arbitrary**
surrogate id is the one form of code the rule expressly permits (§164.514(c)),
provided the crosswalk isn't disclosed. That's why `surrogate` is the default and
the only strategy aimed at a model boundary.

## Adapting

`deidentify()` takes any string — point it at MRNs, member ids, guarantor names,
any free-text identifier. De-identify **every** identifier in the row at ingestion.
Pair it with **date generalization** and **small-cell suppression** in your
generator to actually clear Safe Harbor (surrogate ids alone are necessary, not
sufficient).
