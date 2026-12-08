"""What the shell needs from a user interface (Textual app, plain REPL, one-shot -c)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .vfs import Content, Node


@dataclass
class Field:
    name: str
    label: str
    value: Any = ""
    kind: str = "text"            # text | password | multiline | choice | multi | bool
    # (value, label); for "multi" the value is a list of the chosen values
    choices: list[tuple[str, str]] = field(default_factory=list)
    help: str = ""
    required: bool = False


class UI:
    interactive = True

    def print(self, renderable: Any = "") -> None:
        raise NotImplementedError

    def error(self, message: str) -> None:
        self.print(f"[bold #ef5b6b]✗[/] {message}")

    def ok(self, message: str) -> None:
        self.print(f"[#58d68d]✓[/] {message}")

    def warn(self, message: str) -> None:
        self.print(f"[#f0b44c]⚠ {message}[/]")

    async def confirm(self, question: str) -> bool:
        raise NotImplementedError

    async def ask(self, label: str, password: bool = False, default: str = "") -> str | None:
        raise NotImplementedError

    async def edit(self, content: Content, node: Node) -> str | None:
        """Let the user edit `content`; return the new text, or None if cancelled."""
        raise NotImplementedError

    async def form(self, title: str, fields: list[Field]) -> dict | None:
        raise NotImplementedError

    async def view(self, content: Content, node: Node) -> None:
        raise NotImplementedError

    async def attach_chat(self, slug: str, new: bool = False) -> None:
        raise NotImplementedError

    def cwd_changed(self, cwd: str, node: Node) -> None:
        pass

    def refresh_view(self) -> None:
        pass

    def clear(self) -> None:
        pass

    def copy(self, text: str) -> None:
        pass

    def quit(self) -> None:
        pass
