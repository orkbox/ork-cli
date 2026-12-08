#!/usr/bin/env bash
# Test ork-cli against a real Ork in user mode (no root: Ork runs as `orkclitest`, the chats as
# `orkclitest-harness`), installed with ork-oss's install.sh. Needs root on the host, and the
# user's OK on a shared machine: it creates two system users and /etc/sudoers.d/ork-orkclitest.
#
#   sudo scripts/usermode-test.sh install     # copy upstream/ork to /opt/ork-cli-test, install
#   scripts/usermode-test.sh test             # the whole suite against it (127.0.0.1:19820)
#   sudo scripts/usermode-test.sh uninstall   # everything removed (uninstall.sh --purge)
#
# Ports 19820/19821 on 127.0.0.1 only (the knowledgebase too: ORK_KB_LISTEN via a drop-in written
# before the first start), no nginx, no packages. Login dev / devpassword123; the fake `claude`
# harness is an interactive bash, as in devserver.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INST=orkclitest
DIR=/opt/ork-cli-test
URL=http://127.0.0.1:19820

do_install() {
  [ ! -e "$DIR" ] || { echo "$DIR exists: uninstall first"; exit 1; }
  git clone -q "${ORK_SRC:-$ROOT/upstream/ork}" "$DIR"
  local d="/var/lib/$INST/.config/systemd/user/$INST.service.d"
  mkdir -p "$d"
  printf '[Service]\nEnvironment="ORK_KB_LISTEN=127.0.0.1"\n' > "$d/kb-local.conf"
  local log; log="$(mktemp)"; chmod 600 "$log"
  (cd "$DIR" && ./install.sh --instance "$INST" --port 19820 --kb-port 19821 --admin dev \
     --no-nginx --no-packages --yes) > "$log" 2>&1 || { grep -iv password "$log"; rm -f "$log"; exit 1; }
  local pw; pw="$(awk '/^   Password/{print $2}' "$log")"; rm -f "$log"
  local h="/var/lib/$INST-harness"
  install -d -o "$INST-harness" -g "$INST-harness" "$h/.local" "$h/.local/bin"
  printf '#!/bin/bash\necho "fake claude ($*)"\nexec bash --norc -i\n' > "$h/.local/bin/claude"
  chown "$INST-harness:" "$h/.local/bin/claude"; chmod 755 "$h/.local/bin/claude"
  for _ in $(seq 30); do curl -sf -o /dev/null "$URL/api/info" && break; sleep 1; done
  # the generated password is replaced at once by the fixed test one (never printed)
  PW="$pw" "$ROOT/.venv/bin/python" - "$URL" <<'EOF'
import asyncio, os, sys
from ork_cli.api import Client
async def main():
    c = Client(sys.argv[1]); await c.login("dev", os.environ["PW"])
    await c.change_password(os.environ["PW"], "devpassword123"); await c.aclose()
asyncio.run(main())
EOF
  echo "user-mode Ork at $URL (dev / devpassword123)"
}

case "${1:-}" in
  install) do_install ;;
  test) ORK_CLI_TEST_URL="$URL" "$ROOT/.venv/bin/pytest" -q ;;
  uninstall)
    [ -d "$DIR" ] && (cd "$DIR" && ./uninstall.sh --instance "$INST" --purge --yes)
    rm -rf "$DIR" ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
