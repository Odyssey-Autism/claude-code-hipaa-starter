"""
De-identification helper — the spine of the HIPAA-safe Claude Code pattern.

THE RULE
--------
Any script that reads a file containing PHI (patient names, MRNs, DOBs, etc.)
must call `deidentify()` on every sensitive value AT THE POINT OF INGESTION —
before that value flows to stdout, into a file, into an HTML report, or into
anything Claude reads. The model must NEVER see a raw identifier.

This is the whole compliance posture: PHI never leaves the local machine and
never enters the model's context. The PreToolUse hook
(../.claude/hooks/block_phi_dump.py) mechanically enforces it.

STRATEGIES
----------
deidentify(value, strategy=...) supports four approaches:

  "surrogate" (default)  "Ayush Bhat" -> "PT-0007"
                         An ARBITRARY id, assigned in first-seen order and NOT
                         derived from the name. The name<->id crosswalk is kept
                         in a LOCAL file (see CROSSWALK below) that must never be
                         committed or transmitted. This is the cleanest option
                         under HIPAA: an arbitrary re-identification code is
                         expressly permitted (45 CFR 164.514(c)), whereas a code
                         *derived* from the name (initials, a name-hash) is not.
                         Stable across runs, so reports stay coherent.

  "initials"             "Ayush Bhat" -> "AyBh"
                         Readable, but a NAME-DERIVED code. Convenient for a
                         human eyeballing "which patient," but it does NOT meet
                         Safe Harbor (initials are a derived characteristic and
                         re-identify in a small population). Use only for fully
                         internal artifacts that never reach the model.

  "hash"                 "Ayush Bhat" -> "pt_4f9a2c"
                         Salted SHA-256. Irreversible and stable, but still
                         DERIVED from the name, so for strict Safe Harbor prefer
                         "surrogate". Set the secret salt via env DEID_SALT.

  "redact"               "Ayush Bhat" -> "[REDACTED]"
                         Drops the value. Use when individuals never need to be
                         distinguished (pure aggregate reporting).

CROSSWALK (surrogate strategy)
------------------------------
The name->id map is persisted to, by default:
    ~/.phi_crosswalk.json     (override with env DEID_CROSSWALK or the arg)
It contains real names. That is fine — it is LOCAL PHI inside your control. The
ONLY hard rules: never commit it, never transmit it, keep it on an encrypted
disk. `who_is("PT-0007")` lets you (locally) resolve an id back to a name.

Dependency-free. Never raises — safe to call on every row including blanks.
"""

import hashlib
import json
import os
import re

_CROSSWALK_CACHE = {}  # path -> loaded dict, to avoid re-reading per row


def _clean(value: str) -> str:
    """Strip parenthetical aliases, apostrophes, and collapse whitespace."""
    value = re.sub(r"\([^)]*\)", "", value)
    value = value.replace("'", "").replace("’", "")
    return re.sub(r"\s+", " ", value).strip()


def _crosswalk_path(explicit=None) -> str:
    return (explicit
            or os.environ.get("DEID_CROSSWALK")
            or os.path.join(os.path.expanduser("~"), ".phi_crosswalk.json"))


def _load_crosswalk(path):
    if path in _CROSSWALK_CACHE:
        return _CROSSWALK_CACHE[path]
    data = {"forward": {}, "display": {}, "counter": 0}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            data.update({k: loaded.get(k, data[k]) for k in data})
        except Exception:
            pass  # corrupt/unreadable -> start fresh rather than crash a report
    _CROSSWALK_CACHE[path] = data
    return data


def _save_crosswalk(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=0)
    os.replace(tmp, path)  # atomic-ish swap


def _surrogate(value: str, path) -> str:
    key = _clean(value)
    if not key:
        return ""
    data = _load_crosswalk(path)
    sid = data["forward"].get(key)
    if sid is None:
        data["counter"] += 1
        sid = "PT-%04d" % data["counter"]
        data["forward"][key] = sid
        data["display"][sid] = value  # store the original for local lookup
        _save_crosswalk(path, data)
    return sid


def _initials(full_name: str) -> str:
    name = _clean(full_name)
    if not name:
        return ""
    parts = name.split(" ")
    if len(parts) < 2:
        single = parts[0]
        return single[0].upper() + (single[1].lower() if len(single) > 1 else "")
    first = "".join(parts[:-1])
    last = parts[-1]
    fc = (first + "x")[:2]
    lc = (last + "x")[:2]
    return fc[0].upper() + fc[1].lower() + lc[0].upper() + lc[1].lower()


def _hash(value: str, salt: str) -> str:
    digest = hashlib.sha256((salt + "|" + value).encode("utf-8")).hexdigest()
    return "pt_" + digest[:6]


def deidentify(value: str, strategy: str = "surrogate", salt: str = None,
               crosswalk_path: str = None) -> str:
    """De-identify a single sensitive value. Returns "" on empty input.

    strategy: "surrogate" (default) | "initials" | "hash" | "redact"
    """
    if not value or not str(value).strip():
        return ""
    value = str(value)

    if strategy == "redact":
        return "[REDACTED]"
    if strategy == "hash":
        salt = salt or os.environ.get("DEID_SALT", "CHANGE-ME-set-DEID_SALT-env")
        return _hash(_clean(value) or value, salt)
    if strategy == "initials":
        return _initials(value)
    # default: surrogate
    return _surrogate(value, _crosswalk_path(crosswalk_path))


def who_is(surrogate_id: str, crosswalk_path: str = None) -> str:
    """LOCAL lookup: resolve a surrogate id back to the real name. For your own
    use on your machine only — never surface the result into the model/chat."""
    data = _load_crosswalk(_crosswalk_path(crosswalk_path))
    return data["display"].get(surrogate_id, "")


if __name__ == "__main__":
    # Self-test. Uses a throwaway crosswalk so it doesn't touch your real one.
    demo_cw = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_demo_crosswalk.json")
    try:
        os.remove(demo_cw)
    except OSError:
        pass
    samples = ["Ayush Bhat", "Joshua Koran-Centeno", "Ayush Bhat",  # repeat -> same id
               "D'Angelo Romero", "Joel (Matteo) Lomej", ""]
    print("strategy comparison (surrogate ids are stable across repeats):")
    for s in samples:
        print(f"  {s!r:24} surrogate={deidentify(s, crosswalk_path=demo_cw)!r:9} "
              f"initials={deidentify(s, 'initials')!r:8} "
              f"hash={deidentify(s, 'hash', salt='demo')!r:12} "
              f"redact={deidentify(s, 'redact')!r}")
    print(f"\n  who_is('PT-0001') -> {who_is('PT-0001', crosswalk_path=demo_cw)!r}  (local lookup only)")
    os.remove(demo_cw)
