#!/usr/bin/env bash
# Run Claude Code with nobody at the keyboard: refuses a version that would
# ignore nest/claude/unattended.json, then passes that file with --settings.
# validate.py fails any other script here that runs claude itself.
#
# Usage: scripts/claude-unattended.sh <claude args...>
set -euo pipefail

# Older versions ignore the settings keys without a warning, and before 2.1.321
# deny rules missed cp/mv into a directory. Claude Code's own floor,
# requiredMinimumVersion, only works from managed settings, so check here.
min_claude="2.1.321"
have_claude="$(claude --version | cut -d' ' -f1)"
if [ "$(printf '%s\n' "$min_claude" "$have_claude" | sort -V | head -n1)" != "$min_claude" ]; then
  echo "Claude Code '$have_claude' is too old for unattended runs, need $min_claude or later" >&2
  exit 1
fi

rookery="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec claude --settings "$rookery/nest/claude/unattended.json" "$@"
