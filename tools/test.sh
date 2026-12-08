#!/usr/bin/env bash
# The checks CI runs, runnable locally (pip install -e ".[dev]" first):
#   tools/test.sh            lint + unit tests (fast, no server, no network)
#   tools/test.sh lint       agent notes not tracked, python compile, ruff, shellcheck
#   tools/test.sh unit       pytest tests/test_unit.py
#   tools/test.sh all-tests  the whole suite (needs scripts/devserver.sh start)
set -euo pipefail
cd "$(dirname "$0")/.."
what="${1:-all}"

lint() {
  echo "== no agent notes, plans or memory in the tree"
  if git ls-files | grep -iE '(^|/)(CLAUDE|AGENTS|GEMINI)\.md$|(^|/)\.(claude|codex|cursor)/|\.draft\.md$|(^|/)memory/|(^|/)notes/|^docs/PLAN\.md$|(^|/)brief-[^/]*\.md$'; then
    echo "agent notes are tracked (above): remove them from git" >&2; exit 1
  fi
  echo "== python compile"
  git ls-files '*.py' | xargs python3 -m py_compile
  echo "== ruff"
  ruff check .
  if command -v shellcheck >/dev/null; then
    echo "== shellcheck"
    git ls-files '*.sh' | xargs shellcheck -S warning
  else
    echo "(shellcheck not found: shell scripts not checked)"
  fi
}

unit() {
  echo "== unit tests"
  python3 -m pytest tests/test_unit.py -q
}

case "$what" in
  all) lint; unit ;;
  lint) lint ;;
  unit) unit ;;
  all-tests) lint; python3 -m pytest -q ;;
  *) echo "usage: tools/test.sh [all|lint|unit|all-tests]" >&2; exit 2 ;;
esac
