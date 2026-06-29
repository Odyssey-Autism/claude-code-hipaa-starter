# PreToolUse hook (PowerShell twin of block_phi_dump.py) — Windows-only setups.
#
# Blocks Bash/PowerShell commands that would dump raw PHI from an export file
# into the model, unless de-identification is in play. Reads phi_config.json
# from the same folder so behavior matches the Python version. Use EITHER this
# OR the .py hook (do not wire both) — see .claude/settings.json.
#
# Protocol: reads the tool-call payload as JSON on stdin. exit 0 = allow,
# exit 2 = block (stderr text is shown back to Claude).

$ErrorActionPreference = 'Stop'
$payload_raw = [Console]::In.ReadToEnd()
try { $payload = $payload_raw | ConvertFrom-Json } catch { exit 0 }

$cfgPath = Join-Path $PSScriptRoot 'phi_config.json'
try { $cfg = Get-Content -Raw -Encoding UTF8 $cfgPath | ConvertFrom-Json } catch { exit 0 }

if ($cfg.tool_names -notcontains $payload.tool_name) { exit 0 }

$cmd = ''
if ($payload.tool_input.command) { $cmd = [string]$payload.tool_input.command }
if (-not $cmd) { exit 0 }

$phi_regex  = ($cfg.phi_file_patterns -join '|')
if ($cmd -notmatch "(?i)$phi_regex") { exit 0 }

$dump_regex = ($cfg.dump_patterns -join '|')
if ($cmd -notmatch "(?i)$dump_regex") { exit 0 }

# allow_tokens may be literals or regexes; build an alternation and match.
$allow_regex = ($cfg.allow_tokens -join '|')
if ($allow_regex -and ($cmd -match "(?i)$allow_regex")) { exit 0 }

$msg = @"
Blocked: command references a PHI-bearing export AND uses a raw-read pattern
without de-identification.

These files contain patient identifiers. The model must never see a raw
identifier, so any read of a PHI file is blocked unless de-identification is
in play.

Fix one of:
  1. from deid import deidentify   then de-identify the identifier column at the
     point of ingestion. A generator that imports deid is always allowed.
  2. Genuine raw need (rare, e.g. a one-off schema check): add a
     '# HIPAA-EXEMPT: <reason>' comment and re-run.

Adjust patterns in .claude/hooks/phi_config.json.
"@
[Console]::Error.WriteLine($msg)
exit 2
