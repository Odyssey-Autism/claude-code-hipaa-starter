#!/usr/bin/env python3
"""
PreToolUse hook — blocks shell commands that would dump raw PHI into the model.

This is the enforcement layer of the HIPAA-safe pattern. It runs BEFORE every
Bash/PowerShell tool call. If the command references a PHI-bearing export file
AND uses a raw-read pattern (cat, head, pd.read_csv, DictReader, ...) AND does
NOT show evidence of de-identification (an import of the deid helper, an audited
script name, or an explicit HIPAA-EXEMPT marker), it BLOCKS the call so a raw
identifier can never reach Claude / Anthropic's servers.

Portable: depends only on the Python standard library. Works on Windows, macOS,
and Linux. A PowerShell twin (block_phi_dump.ps1) is provided for Windows-only
setups that prefer not to depend on a python launcher.

Protocol (Claude Code hooks):
  - Reads the tool-call payload as JSON on stdin.
  - exit 0  -> allow the tool call.
  - exit 2  -> block; whatever is written to stderr is shown back to Claude.

Adapt behavior by editing phi_config.json (same folder) — no code edits needed.
"""

import json
import os
import re
import sys


def load_config():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "phi_config.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def main():
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except Exception:
        sys.exit(0)  # unparseable payload -> do not interfere

    try:
        cfg = load_config()
    except Exception:
        sys.exit(0)  # missing/broken config -> fail open (do not block real work)

    tool_name = payload.get("tool_name", "")
    if tool_name not in cfg.get("tool_names", []):
        sys.exit(0)

    cmd = (payload.get("tool_input", {}) or {}).get("command", "")
    if not cmd:
        sys.exit(0)

    flags = re.IGNORECASE

    phi_regex = "|".join(cfg["phi_file_patterns"])
    if not re.search(phi_regex, cmd, flags):
        sys.exit(0)  # no PHI file referenced

    dump_regex = "|".join(cfg["dump_patterns"])
    if not re.search(dump_regex, cmd, flags):
        sys.exit(0)  # not a raw-dump pattern (e.g. schema-only inspection)

    allow_regex = "|".join(re.escape(t) if not _looks_regexy(t) else t
                           for t in cfg["allow_tokens"])
    if allow_regex and re.search(allow_regex, cmd, flags):
        sys.exit(0)  # de-identification is in play -> allow

    msg = """Blocked: command references a PHI-bearing export AND uses a raw-read
pattern without de-identification.

These files contain patient identifiers (names, MRNs, DOBs). The model must
never see a raw identifier, so any read of a PHI file is blocked unless you
signal that de-identification is in play.

Fix one of:
  1. Import the helper:   from deid import deidentify
     ...then de-identify the identifier column at the point of ingestion:
        pid = deidentify(row.get("Patient Name"))
     A generator that imports deid is always allowed - this is the normal path.
  2. If you genuinely need raw access (rare - e.g. a one-off schema/column
     check), add a  # HIPAA-EXEMPT: <reason>  comment to the command and re-run.

Adjust file/dump/allow patterns in .claude/hooks/phi_config.json."""
    sys.stderr.write(msg + "\n")
    sys.exit(2)


def _looks_regexy(token: str) -> bool:
    """Allow phi_config allow_tokens to be either literals or regexes."""
    return any(ch in token for ch in r"\.[]()*+?{}|^$")


if __name__ == "__main__":
    main()
