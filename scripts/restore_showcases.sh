#!/usr/bin/env bash
# Restore the three showcase applications into workspaces/ (git-ignored) so they appear in FinAgent Studio.
#   scripts/restore_showcases.sh
# For each showcase it runs the supported importer (scripts/showcase.py import), which rebuilds the workspace with
# every approved baseline from history.bundle. The importer restores the activity logs as they were at the last
# baseline; the export also carries the entries written after it (for example a maintenance request closing after
# its release), so this script then copies the exported logs in, but only when the restored log is an exact prefix
# of the exported one (the logs are append-only). Existing workspaces are never overwritten.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=.venv/bin/python
[ -x "$PY" ] || { echo "Run scripts/setup.sh first (.venv is missing)." >&2; exit 1; }

for name in s1_expense_tracker s2_ar_manager s3_treasury; do
  src="showcase_projects/$name"
  dst="workspaces/$name"
  if [ -e "$dst" ]; then
    echo "skip $name: $dst already exists (delete it to restore again)"
    continue
  fi
  "$PY" scripts/showcase.py import "$src" --slug "$name"
  for log in changes.jsonl events.jsonl; do
    lines=$(wc -l < "$dst/$log")
    if head -n "$lines" "$src/$log" | cmp -s - "$dst/$log"; then
      cp "$src/$log" "$dst/$log"
    else
      echo "note: $dst/$log differs from the export; kept the restored log" >&2
    fi
  done
done
echo "Done. Start FinAgent Studio: .venv/bin/python -m streamlit run app.py"
