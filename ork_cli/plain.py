"""Plain front-end: a readline REPL (`ork-cli --plain`) and one-shot commands (`-c`)."""

from __future__ import annotations

import asyncio
import base64
import getpass
import os
import shlex
import subprocess
import sys
import tempfile
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.rule import Rule
from rich.syntax import Syntax

from . import chat, logo
from .ui_base import UI, Field
from .vfs import Content, Node


class PlainUI(UI):
    def __init__(self, console: Console | None = None, interactive: bool = True,
                 assume_yes: bool = False):
        self.console = console or Console(highlight=False)
        self.interactive = interactive
        self.assume_yes = assume_yes
        self.api = None          # set by the runner (for chat attach)

    def print(self, renderable: Any = "") -> None:
        self.console.print(renderable)

    async def _input(self, prompt: str, password: bool = False) -> str | None:
        if not self.interactive:
            return None
        fn = getpass.getpass if password else input
        try:
            return await asyncio.to_thread(fn, prompt)
        except (EOFError, KeyboardInterrupt):
            self.console.print()
            return None

    async def confirm(self, question: str) -> bool:
        if self.assume_yes:
            return True
        if not self.interactive:
            self.error(f"{question} — refused (non-interactive; pass -y to confirm)")
            return False
        ans = await self._input(f"{question} [y/N] ")
        return (ans or "").strip().lower() in ("y", "yes")

    async def ask(self, label: str, password: bool = False, default: str = "") -> str | None:
        if not self.interactive:
            self.error(f"{label}: input needed (non-interactive)")
            return None
        d = f" [{default}]" if default and not password else ""
        ans = await self._input(f"{label}{d}: ", password)
        if ans is None:
            return None
        return ans or default

    async def edit(self, content: Content, node: Node) -> str | None:
        if not self.interactive:
            self.error("edit needs an interactive terminal (use `write <path> <text>`)")
            return None
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        suffix = os.path.splitext(node.name)[1] or ".txt"
        with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False) as f:
            f.write(content.text)
            tmp = f.name
        try:
            rc = await asyncio.to_thread(subprocess.call, [*shlex.split(editor), tmp])
            if rc != 0:
                return None
            with open(tmp) as f:
                return f.read()
        finally:
            os.unlink(tmp)

    async def form(self, title: str, fields: list[Field]) -> dict | None:
        if not self.interactive:
            self.error(f"{title}: a form needs an interactive terminal")
            return None
        self.console.print(Rule(title, style="#5b8cff"))
        out: dict = {}
        for f in fields:
            if f.help:
                self.console.print(f"[#8a92a3]{f.help}[/]")
            if f.kind == "choice":
                for i, (v, label) in enumerate(f.choices, 1):
                    mark = "*" if v == f.value else " "
                    self.console.print(f"  {mark}{i}. {label}")
                ans = await self._input(f"{f.label} [number, Enter = *]: ")
                if ans is None:
                    return None
                if ans.strip().isdigit() and 1 <= int(ans) <= len(f.choices):
                    out[f.name] = f.choices[int(ans) - 1][0]
                else:
                    out[f.name] = f.value
            elif f.kind == "multi":
                got = await self._multi(f)
                if got is None:
                    return None
                out[f.name] = got
            elif f.kind == "bool":
                ans = await self._input(f"{f.label} [{'Y/n' if f.value else 'y/N'}]: ")
                if ans is None:
                    return None
                out[f.name] = f.value if not ans.strip() else ans.strip().lower() in ("y", "yes")
            else:
                ans = await self.ask(f.label, password=f.kind == "password",
                                     default=str(f.value or ""))
                if ans is None:
                    return None
                if f.required and not ans:
                    self.error(f"{f.label} is required")
                    return None
                out[f.name] = ans
        return out

    async def _multi(self, f: Field) -> list[str] | None:
        cur = list(f.value or [])
        for i, (v, label) in enumerate(f.choices, 1):
            self.console.print(f"  {'x' if v in cur else ' '} {i:>2}. {label}", markup=False)
        values = [v for v, _ in f.choices]
        while True:
            ans = await self._input(f"{f.label} [numbers or names, comma-separated; "
                                    f"- = none; Enter = keep {','.join(cur) or 'none'}]: ")
            if ans is None:
                return None
            ans = ans.strip()
            if not ans:
                return cur
            if ans == "-":
                return []
            picked, bad = [], []
            for w in (x.strip() for x in ans.replace(" ", ",").split(",")):
                if not w:
                    continue
                if w.isdigit() and 1 <= int(w) <= len(values):
                    picked.append(values[int(w) - 1])
                elif w in values or w.lower() in ("all", "*"):
                    picked.append("*" if w.lower() in ("all", "*") else w)
                else:
                    bad.append(w)
            if bad:
                self.error(f"not in the list: {', '.join(bad)}")
                continue
            return picked

    async def view(self, content: Content, node: Node) -> None:
        if content.title:
            self.console.print(Rule(content.title, style="#5b8cff"))
        if content.language == "markdown":
            self.console.print(Markdown(content.text))
        elif content.language:
            self.console.print(Syntax(content.text, content.language, theme="monokai",
                                      background_color="default", word_wrap=True))
        else:
            self.console.print(content.text, markup=False)

    async def attach_chat(self, slug: str, new: bool = False) -> None:
        if not self.interactive:
            self.error("chat needs an interactive terminal")
            return
        settings = getattr(self, "settings", None)
        if settings is None or settings.option("chat_notice", True):
            try:
                harness = ((await self.api.chat_info(slug)).get("harness") or {}).get("label", "")
            except Exception:      # noqa: BLE001 - only the label
                harness = ""
            title, body = chat.notice(slug, harness)
            self.console.print(Rule(title, style="#5b8cff"))
            self.console.print(body.replace("Ctrl + ]", "[bold reverse #7aa2ff] Ctrl + ] [/]"))
            ans = await self._input("\nPress Enter to enter the chat (q = cancel, "
                                    "s = enter and don't show this again): ")
            if ans is None or ans.strip().lower() == "q":
                self.console.print("[#8a92a3]not entered[/]")
                return
            if ans.strip().lower() == "s" and settings is not None:
                settings.set_option("chat_notice", False)
        if await chat.setup_state(self.api, slug):
            self.console.print(f"[#f0b44c]{slug} is still being set up on its host: the chat "
                               "opens when it is ready (Ctrl-C cancels)[/]")
            try:
                await chat.wait_setup(self.api, slug,
                                      lambda st: self.console.print(f"  [#8a92a3]⟳ {st}[/]"))
            except (KeyboardInterrupt, asyncio.CancelledError):
                self.console.print("[#8a92a3]not entered[/]")
                return
        await self.api.start_terminal(slug, new=new)
        auth = await self.api.terminal_token(slug)
        why = chat.attach(self.api.ws_url(slug), self.api.token, title=slug, auth_token=auth)
        self.console.print(f"[#8a92a3]{why}[/]")

    def copy(self, text: str) -> None:
        b64 = base64.b64encode(text.encode()).decode()
        sys.stdout.write(f"\x1b]52;c;{b64}\x07")
        sys.stdout.flush()

    def clear(self) -> None:
        self.console.clear()


async def repl(shell, ui: PlainUI, history_file) -> None:
    import readline

    loop = asyncio.get_running_loop()
    from . import selfupdate
    msg = await asyncio.to_thread(selfupdate.notice)
    if msg:
        ui.console.print(f"[#f0b44c]↑ {msg}[/]")
    warn = await shell.api.compat_warning()
    if warn:
        ui.console.print(f"[#f0b44c]⚠ {warn}[/]")
    try:
        readline.read_history_file(history_file)
    except OSError:
        pass
    readline.set_completer_delims(" \t;")
    matches: list[str] = []

    def completer(text, state):
        nonlocal matches
        if state == 0:
            line = readline.get_line_buffer()[:readline.get_endidx()]
            try:
                fut = asyncio.run_coroutine_threadsafe(shell.complete(line), loop)
                matches = fut.result(timeout=5)
            except Exception:     # noqa: BLE001
                matches = []
        return matches[state] if state < len(matches) else None

    readline.set_completer(completer)
    readline.parse_and_bind("tab: complete")
    ui.print(logo.banner())
    ui.print("[#8a92a3]Type [bold]help[/] for commands, [bold]ls[/] to look around. "
             "Ctrl-D quits.[/]\n")
    try:
        while True:
            try:
                line = await asyncio.to_thread(input, shell.prompt())
            except EOFError:
                ui.print()
                break
            except KeyboardInterrupt:
                ui.print("^C")
                continue
            if not await shell.run(line):
                break
    finally:
        try:
            history_file.parent.mkdir(parents=True, exist_ok=True)
            readline.set_history_length(2000)
            readline.write_history_file(history_file)
        except OSError:
            pass
