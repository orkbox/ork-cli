#!/bin/bash
# The whole test suite against a dev Ork started for the run and stopped afterwards.
#   scripts/test-with-devserver.sh [pytest args]
# Ork source: $ORK_SRC (default upstream/ork-gh, a clone of github.com/orkbox/ork).
set -u
cd "$(dirname "$0")/.." || exit 1
src="${ORK_SRC:-$PWD/upstream/ork-gh}"
# inside an Ork chat the environment carries the production instance's ORK_* (instance name,
# KB port, run mode, harness user): none of them may reach the dev instance
for v in $(compgen -e | grep '^ORK_'); do unset "$v"; done
# ORK_CHAT_SCOPE=1: the chats do not ask systemd for a scope of their own (that needs polkit as
# a non-root user, and would hang the chat on a password prompt)
export ORK_RUN_MODE=root ORK_INSTANCE=orkclidev ORK_SRC="$src" ORK_KB_PORT=19812 ORK_CHAT_SCOPE=1
mkdir -p logs
scripts/devserver.sh run > logs/devserver-test.log 2>&1 &
for _ in $(seq 60); do curl -sf -o /dev/null http://127.0.0.1:19810/ && break; sleep 0.5; done
timeout 400 .venv/bin/pytest -q "$@" 2>&1 | tail -12
# stop this run's server, kb and tmux (matched by the source path, never this script)
for p in $(pgrep -f "^(python3|/usr/bin/tmux) .*${ORK_SRC}/(server\.py|kb\.py|tmux\.conf)"); do
  kill "$p" 2>/dev/null
done
