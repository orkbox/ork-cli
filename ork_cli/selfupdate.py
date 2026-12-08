"""ork-cli's own updates, from release tags vX.Y.Z on its git repository (as Ork does).

`ork self-update` finds the newest tag, works out how this copy was installed (pipx, uv tool,
pip, or a development checkout) and reinstalls it from that tag. `notice()` is the daily,
cached check the front-ends show at start.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .config import config_dir

REPO = os.environ.get("ORK_CLI_REPO", "https://github.com/orkbox/ork-cli")
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
CHECK_EVERY = 24 * 3600


def _key(v: str) -> tuple[int, ...] | None:
    m = TAG_RE.match("v" + (v or "").lstrip("v"))
    return tuple(int(x) for x in m.groups()) if m else None


def newer(a: str, b: str) -> bool:
    """True if version a is newer than b (1.2.3 or v1.2.3)."""
    ka, kb = _key(a), _key(b)
    return ka is not None and (kb is None or ka > kb)


def parse_tags(ls_remote: str) -> list[str]:
    """Release versions (newest first) from `git ls-remote --tags` output."""
    out = set()
    for line in ls_remote.splitlines():
        ref = line.split("\t")[-1].strip()
        tag = ref.rsplit("/", 1)[-1]
        if ref.startswith("refs/tags/") and TAG_RE.match(tag):
            out.add(tag[1:])
    return sorted(out, key=_key, reverse=True)


def releases(repo: str = REPO, timeout: float = 15) -> list[str]:
    """Released versions on the repository, newest first."""
    if shutil.which("git"):
        r = subprocess.run(["git", "ls-remote", "--tags", "--refs", repo], capture_output=True,
                           text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if r.returncode == 0:
            return parse_tags(r.stdout)
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(msg[-1] if msg else "git ls-remote failed")
    m = re.match(r"^https://github\.com/([^/]+)/([^/.]+)", repo)
    if not m:
        raise RuntimeError("git is not installed")
    import httpx
    r = httpx.get(f"https://api.github.com/repos/{m[1]}/{m[2]}/tags?per_page=100",
                  timeout=timeout, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    return parse_tags("\n".join(f"x\trefs/tags/{t['name']}" for t in r.json()))


# ---------------------------------------------------------------------------- install method


def _direct_url() -> dict:
    """pip's record of where this copy came from (the installed dist-info, not a stray
    *.egg-info found on sys.path)."""
    try:
        from importlib.metadata import distributions
        for d in distributions(name="ork-cli"):
            txt = d.read_text("direct_url.json")
            if txt:
                return json.loads(txt)
    except Exception:      # noqa: BLE001 - not installed as a distribution
        pass
    return {}


def install_method() -> tuple[str, str]:
    """("dev", checkout path) | ("pipx", "") | ("uv", "") | ("pip", "")."""
    du = _direct_url()
    if du.get("dir_info", {}).get("editable"):
        url = du.get("url", "")
        return "dev", url[7:] if url.startswith("file://") else url
    src = Path(__file__).resolve().parents[1]
    if "site-packages" not in src.parts and (src / "pyproject.toml").exists():
        return "dev", str(src)        # running from a source tree
    prefix = Path(sys.prefix)
    # each pipx venv has pipx_metadata.json, each uv tool venv uv-receipt.toml
    if (prefix / "pipx_metadata.json").exists() or "/pipx/venvs/" in prefix.as_posix():
        return "pipx", ""
    if (prefix / "uv-receipt.toml").exists() or "/uv/tools/" in prefix.as_posix():
        return "uv", ""
    return "pip", ""


def update_command(version: str, repo: str = REPO) -> list[str] | None:
    """The command that installs `version`; None for a development checkout."""
    spec = f"git+{repo}@v{version}"
    how, _ = install_method()
    if how == "pipx":
        return [shutil.which("pipx") or "pipx", "install", "--force", spec]
    if how == "uv":
        return [shutil.which("uv") or "uv", "tool", "install", "--force", spec]
    if how == "pip":
        return [sys.executable, "-m", "pip", "install", "--upgrade", spec]
    return None


# ---------------------------------------------------------------------------- daily check


def _state_file() -> Path:
    return config_dir() / "update-check.json"


def cached_latest(max_age: float = CHECK_EVERY) -> str | None:
    """The newest release, asking the remote at most once per `max_age` (None: unknown)."""
    f = _state_file()
    try:
        s = json.loads(f.read_text())
        if time.time() - s.get("checked_at", 0) < max_age:
            return s.get("latest") or None
    except (OSError, ValueError):
        pass
    try:
        rel = releases(timeout=8)
        latest, err = (rel[0] if rel else ""), ""
    except Exception as e:      # noqa: BLE001 - offline, no git…: try again tomorrow
        latest, err = "", str(e)[:200]
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"checked_at": int(time.time()), "latest": latest,
                                 "error": err}))
    except OSError:
        pass
    return latest or None


def notice() -> str | None:
    """A one-line message when a newer ork-cli is released (cached daily), else None."""
    if os.environ.get("ORK_CLI_NO_UPDATE_CHECK"):
        return None
    latest = cached_latest()
    if latest and newer(latest, __version__):
        return f"ork-cli {latest} is available (this is {__version__}): quit and run " \
               "`ork self-update`"
    return None


# ---------------------------------------------------------------------------- the command


def self_update(check_only: bool = False, out=print) -> int:
    try:
        rel = releases()
    except Exception as e:      # noqa: BLE001
        out(f"✗ cannot read the releases of {REPO}: {e}")
        return 1
    _remember(rel[0] if rel else "")
    if not rel:
        out(f"no release yet on {REPO} (this is {__version__})")
        return 0
    latest = rel[0]
    if not newer(latest, __version__):
        out(f"ork-cli {__version__} is the newest release")
        return 0
    out(f"ork-cli {latest} is available (this is {__version__})")
    if check_only:
        return 0
    how, where = install_method()
    cmd = update_command(latest)
    if cmd is None:
        out(f"this is a development checkout ({where}): update it with git, e.g.\n"
            f"  git -C {where or '<checkout>'} fetch --tags && "
            f"git -C {where or '<checkout>'} checkout v{latest}")
        return 0
    out(f"updating with {how}: {' '.join(cmd)}")
    r = subprocess.run(cmd)
    if r.returncode != 0:
        out(f"✗ the update failed (exit {r.returncode})")
        return r.returncode
    out(f"✓ ork-cli {latest} installed")
    return 0


def _remember(latest: str) -> None:
    try:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"checked_at": int(time.time()), "latest": latest, "error": ""}))
    except OSError:
        pass
