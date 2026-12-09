"""Attach the local terminal to a project's chat.

Ork serves each chat as ttyd (→ tmux → harness) behind /terminal/<slug>/, authenticated by the
Ork session cookie. ttyd's WebSocket protocol (subprotocol "tty"):
  client → server: first a JSON frame {"AuthToken", "columns", "rows"}; then
                   b"0" + input, b"1" + {"columns","rows"} (resize)
  server → client: b"0" + output, b"1" + window title, b"2" + preferences
The local terminal is put in raw mode and bridged both ways; Ctrl-] detaches (the chat keeps
running on the server).
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import sys
import termios
import threading
import tty

DETACH = b"\x1d"          # Ctrl-]
RESET = (b"\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1015l"   # mouse tracking off
         b"\x1b[?2004l\x1b[?1l\x1b>\x1b[?25h\x1b[0m\x1b[?1049l\r\n")  # paste, keypad, cursor


class ChatError(Exception):
    pass


def notice(project: str, harness: str = "") -> tuple[str, str]:
    """(title, body) of the message shown before the terminal is handed to the chat."""
    who = harness or "the coding agent"
    title = f"Entering the chat of {project}"
    body = (f"{who} will take over this terminal: from now on your keys go to the agent, "
            "and ork-cli's keys and menus do not work.\n\n"
            "To come back to ork-cli press  Ctrl + ]  (Control and the right square "
            "bracket).\n\n"
            "Leaving does not stop the agent: it keeps working on the server, and you can "
            "re-enter the same conversation at any time (also from the browser).")
    return title, body


async def setup_state(api, slug: str) -> dict:
    """The setup of a remote project while Ork prepares it on its host ({state, step}), {} when
    there is none or it is over: its chat cannot start before."""
    try:
        st = (await api.remote(slug)).get("setup") or {}
    except Exception:      # noqa: BLE001 - not a remote project, or an older Ork
        return {}
    return st if st.get("state") == "running" else {}


async def wait_setup(api, slug: str, report, poll: float = 2.0) -> None:
    """Wait until the remote setup of `slug` ends, calling report(step) when the step changes.
    Cancel the calling task to stop waiting."""
    import asyncio
    last = None
    while True:
        st = await setup_state(api, slug)
        if not st:
            return
        step = st.get("step") or "starting"
        if step != last:
            report(step)
            last = step
        await asyncio.sleep(poll)


def _size() -> tuple[int, int]:
    s = shutil.get_terminal_size((100, 30))
    return s.columns, s.lines


def _closed_why(e) -> str:
    """Why the server closed the WebSocket, in words (1000/1001 or no code: the chat ended)."""
    rcvd = getattr(e, "rcvd", None)
    code = getattr(rcvd, "code", None)
    if code in (None, 1000, 1001, 1005):
        return "the chat ended"
    reason = getattr(rcvd, "reason", "") or ""
    if code == 1008:
        return ("the terminal refused the connection (authentication failed"
                + (f": {reason}" if reason else "") + ")")
    return f"the terminal closed the connection (code {code}{': ' + reason if reason else ''})"


def attach(ws_url: str, token: str, title: str = "", detach_hint: bool = True,
           auth_token: str = "") -> str:
    """Bridge stdin/stdout to the chat until detach or disconnect. Returns why it ended.
    `token` is Ork's session cookie, `auth_token` ttyd's own credential (Client.terminal_token)."""
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect

    if not sys.stdin.isatty():
        raise ChatError("the chat needs an interactive terminal")
    try:
        ws = connect(ws_url, subprotocols=["tty"],
                     additional_headers={"Cookie": f"ork_sess={token}"},
                     max_size=None, open_timeout=20, close_timeout=2,
                     user_agent_header="ork-cli")
    except InvalidStatus as e:
        code = e.response.status_code
        raise ChatError("login required" if code == 401 else f"terminal refused: HTTP {code}") \
            from e
    except OSError as e:
        raise ChatError(f"cannot connect to the chat: {e}") from e

    cols, rows = _size()
    ws.send(json.dumps({"AuthToken": auth_token, "columns": cols, "rows": rows}).encode())

    out = sys.stdout.buffer
    if detach_hint:
        out.write(f"\x1b[2J\x1b[H\x1b[38;2;91;140;255m(|<) ORK\x1b[0m  attaching to "
                  f"{title}…  \x1b[2mCtrl-] detaches\x1b[0m\r\n".encode())
        out.flush()

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    done = threading.Event()
    reason = {"why": "detached"}
    resized = threading.Event()

    stopping = threading.Event()

    def reader():
        why = "the chat ended"
        try:
            for msg in ws:
                if isinstance(msg, str):
                    msg = msg.encode()
                if msg[:1] == b"0":
                    os.write(1, msg[1:])
        except ConnectionClosed as e:
            why = _closed_why(e)
        except Exception as e:      # noqa: BLE001 - report anything that ends the bridge
            why = f"connection error: {e}"
        if not stopping.is_set():
            reason["why"] = why
        done.set()

    prev_winch = signal.getsignal(signal.SIGWINCH)
    signal.signal(signal.SIGWINCH, lambda *_: resized.set())
    t = threading.Thread(target=reader, daemon=True)
    try:
        tty.setraw(fd)
        t.start()
        while not done.is_set():
            if resized.is_set():
                resized.clear()
                c, r = _size()
                try:
                    ws.send(b"1" + json.dumps({"columns": c, "rows": r}).encode())
                except ConnectionClosed:
                    reason["why"] = "the chat ended"
                    break
            try:
                ready, _, _ = select.select([fd], [], [], 0.1)
            except InterruptedError:
                continue
            if not ready:
                continue
            data = os.read(fd, 65536)
            if not data:
                reason["why"] = "end of input"
                break
            if DETACH in data:
                before = data.split(DETACH, 1)[0]
                if before:
                    ws.send(b"0" + before)
                reason["why"] = "detached"
                break
            try:
                ws.send(b"0" + data)
            except ConnectionClosed:
                reason["why"] = "the chat ended"
                break
    finally:
        stopping.set()
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        signal.signal(signal.SIGWINCH, prev_winch)
        try:
            ws.close()
        except Exception:   # noqa: BLE001
            pass
        t.join(timeout=2)
        out.write(RESET)
        out.flush()
    return reason["why"]
