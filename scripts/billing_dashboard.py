#!/usr/bin/env python3
"""
Worked example: a billing / accounts-receivable dashboard that consumes a
PHI-bearing claims export SAFELY.

It demonstrates the whole HIPAA-safe pattern end to end:
  1. De-identify the patient column AT INGESTION (deid.deidentify) — the model
     and every output see only a token, never a name.
  2. Compute aggregate KPIs + a small auto-flag engine.
  3. Emit a self-contained HTML report (initials/tokens + dollars only).
  4. Print headline KPIs + flags to stdout for the chat review gate.

To adapt this to YOUR system, edit ONLY the CONFIG block below — the engine
underneath is generic. The companion skill (skills/billing-dashboard/SKILL.md)
explains the workflow and approval gates.

Run the demo:
    python scripts/billing_dashboard.py --claims sample_data/sample_claims.csv

Standard library only (csv) — no pandas required.
"""

import argparse
import csv
import os
import sys
from collections import defaultdict
from datetime import date, datetime

# Make the deid helper importable regardless of where you run from.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "deid"))
from deid import deidentify  # noqa: E402

# ======================================================================
# CONFIG — EDIT THIS BLOCK to match your billing/EHR export. Nothing below
# it should need changing for a basic adaptation.
# ======================================================================
CONFIG = {
    # Map YOUR export's column headers to the fields the engine expects.
    "columns": {
        "patient":   "Patient Name",      # the PHI column — de-identified at ingestion
        "payor":     "Payor",
        "code":      "Service Code",      # CPT/HCPCS/etc.
        "dos":       "Date of Service",   # YYYY-MM-DD
        "billed":    "Billed Amount",
        "allowed":   "Allowed Amount",    # contracted/adjudicated allowed
        "paid":      "Paid Amount",
        "denial":    "Denial Reason",     # blank if not denied
    },
    "deid_strategy": "surrogate",         # "surrogate" (default) | "initials" | "hash" | "redact"
    "date_format": "%Y-%m-%d",

    # Flag-engine thresholds.
    "denial_cluster_min_dollars": 1000.0, # flag a payor's denied $ above this
    "ar_aging_buckets": [30, 60, 90],     # days-since-DOS bucket edges
    "min_cell_patients": 3,               # small-cell suppression floor. DEMO value;
                                          # HHS convention is 11 - raise for production.
    "report_title": "Billing / AR Dashboard",
}
# ======================================================================


def _money(v):
    try:
        return float(str(v).replace("$", "").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def load_rows(path):
    """Read the export, de-identifying the patient column AT INGESTION.

    The raw name is read from the cell and immediately converted to a token;
    the name string is never stored, printed, returned, or written anywhere.
    """
    cols = CONFIG["columns"]
    out = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            out.append({
                "pid":     deidentify(row.get(cols["patient"], ""), CONFIG["deid_strategy"]),
                "payor":   (row.get(cols["payor"], "") or "").strip(),
                "code":    (row.get(cols["code"], "") or "").strip(),
                "dos":     (row.get(cols["dos"], "") or "").strip(),
                "billed":  _money(row.get(cols["billed"])),
                "allowed": _money(row.get(cols["allowed"])),
                "paid":    _money(row.get(cols["paid"])),
                "denial":  (row.get(cols["denial"], "") or "").strip(),
            })
    return out


def compute_kpis(rows):
    billed = sum(r["billed"] for r in rows)
    allowed = sum(r["allowed"] for r in rows)
    paid = sum(r["paid"] for r in rows)
    # Outstanding = adjudicated allowed not yet paid (simple model).
    outstanding = sum(max(r["allowed"] - r["paid"], 0) for r in rows)
    denied_dollars = sum(r["billed"] for r in rows if r["denial"])
    return {
        "lines": len(rows),
        "patients": len({r["pid"] for r in rows if r["pid"]}),
        "billed": billed,
        "allowed": allowed,
        "paid": paid,
        "outstanding": outstanding,
        "realization": (paid / billed) if billed else 0.0,        # paid / billed
        "net_collection": (paid / allowed) if allowed else 0.0,   # paid / allowed
        "denial_rate": (denied_dollars / billed) if billed else 0.0,
    }


def aging(rows, as_of):
    edges = CONFIG["ar_aging_buckets"]
    labels = ["0-%d" % edges[0]] + \
             ["%d-%d" % (edges[i], edges[i + 1]) for i in range(len(edges) - 1)] + \
             ["%d+" % edges[-1]]
    buckets = defaultdict(float)
    for r in rows:
        bal = max(r["allowed"] - r["paid"], 0)
        if bal <= 0 or not r["dos"]:
            continue
        try:
            dos = datetime.strptime(r["dos"], CONFIG["date_format"]).date()
        except ValueError:
            continue
        days = (as_of - dos).days
        idx = next((i for i, e in enumerate(edges) if days <= e), len(edges))
        buckets[labels[idx]] += bal
    return labels, buckets


def compute_flags(rows):
    """Generic abnormality flags. Add your own payor/code-specific checks here."""
    flags = []

    # 1) Denial clusters by payor.
    denied = defaultdict(lambda: [0.0, set()])
    for r in rows:
        if r["denial"]:
            denied[r["payor"]][0] += r["billed"]
            denied[r["payor"]][1].add(r["pid"])
    for payor, (dollars, pts) in sorted(denied.items(), key=lambda x: -x[1][0]):
        if dollars >= CONFIG["denial_cluster_min_dollars"]:
            scope = ("broad: %d patients" % len(pts)) if len(pts) > 1 \
                    else "single-patient (%s)" % next(iter(pts), "?")
            sev = "HIGH" if len(pts) > 1 else "WATCH"
            flags.append((sev, "Denial cluster", f"{payor} - ${dollars:,.0f} denied ({scope})"))

    # 2) Payor paid below allowed (possible underpayment). Small-cell suppression:
    #    don't compute a payor rate off fewer than min_cell_patients patients.
    min_cell = CONFIG["min_cell_patients"]
    by_payor = defaultdict(lambda: [0.0, 0.0, set()])
    for r in rows:
        by_payor[r["payor"]][0] += r["allowed"]
        by_payor[r["payor"]][1] += r["paid"]
        by_payor[r["payor"]][2].add(r["pid"])
    for payor, (allw, pd_, pts) in by_payor.items():
        if len(pts) < min_cell or allw <= 0:
            continue
        ratio = pd_ / allw
        if ratio < 0.90:
            flags.append(("WATCH", "Paid below allowed",
                          f"{payor} - paid {ratio*100:.0f}% of allowed (${allw - pd_:,.0f} short)"))

    # 3) Small-cell payors — too few patients to read a payor-level rate, and
    #    re-identifiable even with surrogate ids. Suppressed from rate stats.
    for payor, (_, _, pts) in by_payor.items():
        if len(pts) < min_cell:
            flags.append(("FYI", "Small-cell payor",
                          f"{payor} - {len(pts)} patient(s) (< {min_cell}); suppressed from rate stats"))

    sev_order = {"HIGH": 0, "WATCH": 1, "FYI": 2}
    flags.sort(key=lambda f: sev_order.get(f[0], 9))
    return flags


def render_html(kpis, age_labels, age_buckets, flags, as_of):
    def pct(x):
        return "%.1f%%" % (x * 100)

    def dol(x):
        return f"${x:,.0f}"

    cards = [
        ("Realization (paid/billed)", pct(kpis["realization"])),
        ("Net collection (paid/allowed)", pct(kpis["net_collection"])),
        ("Denial $ rate", pct(kpis["denial_rate"])),
        ("Outstanding AR", dol(kpis["outstanding"])),
        ("Billed", dol(kpis["billed"])),
        ("Patients / lines", "%d / %d" % (kpis["patients"], kpis["lines"])),
    ]
    card_html = "".join(
        f'<div class="card"><div class="cv">{v}</div><div class="cl">{l}</div></div>'
        for l, v in cards
    )

    age_rows = "".join(
        f'<tr><td>{lab}</td><td class="r">{dol(age_buckets.get(lab, 0))}</td></tr>'
        for lab in age_labels
    )

    sev_color = {"HIGH": "#C00000", "WATCH": "#BF8F00", "FYI": "#1F3864"}
    if flags:
        flag_rows = "".join(
            f'<tr><td style="color:{sev_color.get(s)};font-weight:bold">{s}</td>'
            f'<td>{k}</td><td>{d}</td></tr>'
            for s, k, d in flags
        )
    else:
        flag_rows = '<tr><td colspan="3">No abnormalities flagged.</td></tr>'

    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>{CONFIG['report_title']}</title>
<style>
  body {{ font-family:'Segoe UI',Arial,sans-serif; color:#222; margin:24px; }}
  h1 {{ color:#1F3864; font-size:20px; }}
  .meta {{ color:#666; font-size:12px; margin-bottom:18px; }}
  .cards {{ display:flex; flex-wrap:wrap; gap:12px; margin-bottom:24px; }}
  .card {{ border:1px solid #ccc; border-radius:6px; padding:12px 16px; min-width:150px; }}
  .cv {{ font-size:22px; font-weight:bold; color:#1F3864; }}
  .cl {{ font-size:11px; color:#666; margin-top:4px; }}
  table {{ border-collapse:collapse; font-size:13px; margin-bottom:24px; }}
  th {{ background:#1F3864; color:#fff; padding:6px 10px; text-align:left; }}
  td {{ border:1px solid #ccc; padding:6px 10px; }}
  td.r {{ text-align:right; }}
  h2 {{ color:#1F3864; font-size:15px; }}
</style></head><body>
<h1>{CONFIG['report_title']}</h1>
<div class="meta">As of {as_of.isoformat()} &middot; identifiers de-identified at ingestion ({CONFIG['deid_strategy']}) &middot; aggregate dollars only</div>
<div class="cards">{card_html}</div>
<h2>Outstanding AR aging</h2>
<table><tr><th>Bucket (days)</th><th>Outstanding</th></tr>{age_rows}</table>
<h2>Flagged abnormalities</h2>
<table><tr><th>Severity</th><th>Type</th><th>Detail</th></tr>{flag_rows}</table>
</body></html>"""


def main():
    ap = argparse.ArgumentParser(description="HIPAA-safe billing/AR dashboard (worked example).")
    ap.add_argument("--claims", required=True, help="Path to the claims export CSV.")
    ap.add_argument("--out", default=None, help="Output HTML path (default: ./billing_dashboard_<date>.html).")
    ap.add_argument("--today", default=None, help="As-of date YYYY-MM-DD (default: file's latest DOS).")
    ap.add_argument("--deid", default=None, choices=["surrogate", "initials", "hash", "redact"],
                    help="Override CONFIG['deid_strategy'] (handy for comparing how a report reads).")
    args = ap.parse_args()

    if args.deid:
        CONFIG["deid_strategy"] = args.deid

    rows = load_rows(args.claims)
    if not rows:
        print("No rows read — check the file path and the CONFIG['columns'] mapping.")
        sys.exit(1)

    if args.today:
        as_of = datetime.strptime(args.today, "%Y-%m-%d").date()
    else:
        dates = []
        for r in rows:
            try:
                dates.append(datetime.strptime(r["dos"], CONFIG["date_format"]).date())
            except ValueError:
                pass
        as_of = max(dates) if dates else date(2000, 1, 1)

    kpis = compute_kpis(rows)
    age_labels, age_buckets = aging(rows, as_of)
    flags = compute_flags(rows)

    out_path = args.out or os.path.join(os.getcwd(), "billing_dashboard_%s.html" % as_of.isoformat())
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(render_html(kpis, age_labels, age_buckets, flags, as_of))

    # ---- stdout: the chat review gate (KPIs + flags, no identifiers) ----
    print("=" * 60)
    print("%s  (as of %s)" % (CONFIG["report_title"], as_of.isoformat()))
    print("=" * 60)
    print("Lines: %d   Patients: %d" % (kpis["lines"], kpis["patients"]))
    print(f"Billed: ${kpis['billed']:,.0f}   Allowed: ${kpis['allowed']:,.0f}   Paid: ${kpis['paid']:,.0f}")
    print("Realization: %.1f%%   Net collection: %.1f%%   Denial $ rate: %.1f%%"
          % (kpis["realization"] * 100, kpis["net_collection"] * 100, kpis["denial_rate"] * 100))
    print(f"Outstanding AR: ${kpis['outstanding']:,.0f}")

    # Patient-level work queue — the one spot a patient label surfaces. With the
    # surrogate strategy this is an arbitrary PT-id; the model never learns who.
    by_pt = defaultdict(float)
    for r in rows:
        by_pt[r["pid"]] += max(r["allowed"] - r["paid"], 0)
    top = sorted(((p, b) for p, b in by_pt.items() if p and b > 0), key=lambda x: -x[1])[:3]
    if top:
        print("\nTop outstanding AR by patient (de-id: %s):" % CONFIG["deid_strategy"])
        for pid, bal in top:
            print(f"  {pid}: ${bal:,.0f}")

    print("\nFLAGS (%d):" % len(flags))
    for s, k, d in flags:
        print("  [%s] %s: %s" % (s, k, d))
    print("\nHTML written to: %s" % out_path)


if __name__ == "__main__":
    main()
