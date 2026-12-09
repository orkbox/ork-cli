#!/usr/bin/env bash
# Throwaway Ork instance (from a clone of Ork in upstream/ork, or $ORK_SRC) for developing and testing ork-cli.
#   scripts/devserver.sh start|stop|status|reset|run   (run = foreground, for appctl)
# Data in .dev/ (git-ignored), loopback only, no scheduler. Login: dev / devpassword123
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${ORK_SRC:-$ROOT/upstream/ork}"
DEV="${ORK_DEV_DIR:-$ROOT/.dev}"
export ORK_INSTANCE="${ORK_INSTANCE:-orkclidev}" ORK_HOME="$DEV/home" \
       ORK_PORT="${ORK_PORT:-19810}" ORK_KB_PORT="${ORK_KB_PORT:-19811}" \
       ORK_VAULT_KEY="$DEV/vault.key" ORK_NO_SCHEDULER=1 ORK_KB_LISTEN=127.0.0.1 \
       HOME="$DEV/userhome" ORK_KB_DIR="$DEV/home/knowledgebase" \
       ORK_CHAT_SCOPE=1   # chats skip their own systemd scope: as a non-root user it needs polkit
pidf() { echo "$DEV/$1.pid"; }
running() { [ -f "$(pidf "$1")" ] && kill -0 "$(cat "$(pidf "$1")")" 2>/dev/null; }
start() {
  mkdir -p "$ORK_HOME" "$HOME/.local/bin"
  # fake harness: an interactive shell standing in for Claude Code (chat tests)
  printf '#!/bin/bash\necho "fake claude ($*)"\nexec bash --norc -i\n' > "$HOME/.local/bin/claude"
  chmod +x "$HOME/.local/bin/claude"
  if [ ! -f "$DEV/.user" ]; then
    echo devpassword123 | python3 "$SRC/server.py" adduser dev >/dev/null && touch "$DEV/.user"
  fi
  running server || { setsid python3 "$SRC/server.py" >"$DEV/server.log" 2>&1 & echo $! >"$(pidf server)"; }
  running kb || { setsid python3 "$SRC/kb.py" serve >"$DEV/kb.log" 2>&1 & echo $! >"$(pidf kb)"; }
  for _ in $(seq 40); do curl -sf -o /dev/null "http://127.0.0.1:$ORK_PORT/" && break; sleep 0.25; done
  echo "Ork dev server: http://127.0.0.1:$ORK_PORT (user dev / devpassword123)"
}
stop() {
  for n in server kb; do running $n && kill "$(cat "$(pidf $n)")" 2>/dev/null || true; rm -f "$(pidf $n)"; done
  tmux -L "$ORK_INSTANCE" kill-server 2>/dev/null || true
  pkill -f "ttyd .* -L $ORK_INSTANCE " 2>/dev/null || true   # only this instance's ttyd
}
run() {   # foreground, for a systemd unit (appctl): kb in the background, server in front
  mkdir -p "$ORK_HOME" "$HOME/.local/bin"
  printf '#!/bin/bash\necho "fake claude ($*)"\nexec bash --norc -i\n' > "$HOME/.local/bin/claude"
  chmod +x "$HOME/.local/bin/claude"
  [ -f "$DEV/.user" ] || { echo devpassword123 | python3 "$SRC/server.py" adduser dev >/dev/null && touch "$DEV/.user"; }
  python3 "$SRC/kb.py" serve &
  trap 'kill %1 2>/dev/null; tmux -L "$ORK_INSTANCE" kill-server 2>/dev/null' EXIT TERM
  python3 "$SRC/server.py"
}
case "${1:-status}" in
  start) start ;;
  run) run ;;
  stop) stop ;;
  reset) stop; rm -rf "$DEV" ;;
  status) for n in server kb; do running $n && echo "$n: running" || echo "$n: stopped"; done ;;
  *) echo "usage: $0 start|stop|status|reset"; exit 2 ;;
esac
