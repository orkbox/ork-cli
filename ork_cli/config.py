"""Profiles (one per Ork server) and saved sessions, in ~/.config/ork-cli/."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    base = os.environ.get("ORK_CLI_CONFIG") or os.environ.get("XDG_CONFIG_HOME")
    if os.environ.get("ORK_CLI_CONFIG"):
        return Path(base)
    return Path(base or Path.home() / ".config") / "ork-cli"


@dataclass
class Profile:
    name: str
    url: str = ""
    username: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def session_file(self) -> Path:
        return config_dir() / "sessions" / self.name

    def load_session(self) -> str:
        try:
            return self.session_file.read_text().strip()
        except OSError:
            return ""

    def save_session(self, token: str) -> None:
        d = self.session_file.parent
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        tmp = self.session_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(token)
        os.replace(tmp, self.session_file)

    def clear_session(self) -> None:
        try:
            self.session_file.unlink()
        except OSError:
            pass


class Settings:
    """config.json: {"default": name, "profiles": {name: {url, username}}}."""

    def __init__(self) -> None:
        self.path = config_dir() / "config.json"
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("profiles", {})

    def profile(self, name: str | None = None) -> Profile:
        name = name or self.data.get("default") or "default"
        p = self.data["profiles"].get(name, {})
        return Profile(name=name, url=p.get("url", ""), username=p.get("username", ""),
                       extra={k: v for k, v in p.items() if k not in ("url", "username")})

    def profiles(self) -> list[Profile]:
        return [self.profile(n) for n in sorted(self.data["profiles"])]

    def save_profile(self, prof: Profile, make_default: bool = True) -> None:
        self.data["profiles"][prof.name] = {"url": prof.url, "username": prof.username,
                                            **prof.extra}
        if make_default or "default" not in self.data:
            self.data["default"] = prof.name
        self._write()

    def delete_profile(self, name: str) -> None:
        self.profile(name).clear_session()
        self.data["profiles"].pop(name, None)
        if self.data.get("default") == name:
            self.data["default"] = next(iter(sorted(self.data["profiles"])), None)
            if self.data["default"] is None:
                del self.data["default"]
        self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2) + "\n")
        os.replace(tmp, self.path)

    def option(self, name: str, default: Any = None) -> Any:
        return self.data.get("options", {}).get(name, default)

    def set_option(self, name: str, value: Any) -> None:
        self.data.setdefault("options", {})[name] = value
        self._write()

    def history_file(self) -> Path:
        return config_dir() / "history"
