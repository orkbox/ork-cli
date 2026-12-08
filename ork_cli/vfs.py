"""Ork as a virtual filesystem, navigated with cd / ls / cat / edit / rm …

    /
    ├── projects/<slug>/          active projects
    │   ├── chat/                 the project's chat; entries = past conversations
    │   ├── files/…               the project folder
    │   ├── settings/             name, description, workspace (group), starred, archived, harness, host
    │   └── kb/…                  knowledgebase pages under projects/<slug>/
    ├── archive/<slug>/           archived projects (same layout)
    ├── workspaces/<name>/        projects of a workspace (links) + context.md  (old name: groups/)
    ├── chats/<slug>              running chats
    ├── kb/…                      the whole knowledgebase
    ├── vault/<NAME>              keys and resources (+ recent-use)        (old name: settings/keys/)
    └── settings/
        ├── services/<unit>       systemd units: apps, Ork, knowledgebase
        ├── harnesses/<id>        coding agents (install / update / uninstall)
        ├── hosts/<name>          remote machines
        ├── backup/               config, status, log, snapshots/
        ├── prompts/<id>          shared context and other prompts
        ├── variables/<key>       placeholders used by the prompts
        └── security              password and two-factor login
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from .api import ApiError

if TYPE_CHECKING:
    from .api import Client


class VfsError(Exception):
    pass


def slugify(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s or "group"


def fmt_time(v: Any) -> str:
    if v in (None, "", 0):
        return ""
    try:
        if isinstance(v, (int, float)):
            d = datetime.fromtimestamp(float(v), tz=timezone.utc).astimezone()
        else:
            d = datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone()
        return d.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return str(v)[:16]


def human(n: Any) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def is_binary(text: str) -> bool:
    if "\x00" in text:
        return True
    sample = text[:4000]
    return bool(sample) and sample.count("�") > len(sample) * 0.02


LANG_BY_EXT = {
    ".py": "python", ".md": "markdown", ".json": "json", ".js": "javascript", ".mjs": "javascript",
    ".ts": "javascript", ".tsx": "javascript", ".jsx": "javascript", ".html": "html",
    ".htm": "html", ".css": "css", ".sh": "bash", ".bash": "bash", ".yml": "yaml",
    ".yaml": "yaml", ".toml": "toml", ".rs": "rust", ".go": "go", ".java": "java",
    ".sql": "sql", ".xml": "xml", ".svg": "xml",
}


def language_for(name: str) -> str | None:
    return LANG_BY_EXT.get(posixpath.splitext(name.lower())[1])


@dataclass
class Content:
    text: str
    language: str | None = None   # syntax for viewers/editors ("markdown", "python", …)
    title: str = ""
    editable: bool = False
    etag: str | None = None       # optimistic locking (knowledgebase)


# ---------------------------------------------------------------------------- base


class Node:
    kind = "node"
    is_dir = False
    icon = "·"
    style = ""

    def __init__(self, vfs: "VFS", path: str, meta: dict | None = None):
        self.vfs, self.path, self.meta = vfs, path, meta or {}

    @property
    def api(self) -> "Client":
        return self.vfs.api

    @property
    def name(self) -> str:
        return posixpath.basename(self.path) or "/"

    def join(self, name: str) -> str:
        return posixpath.join(self.path, name)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.path}>"

    # --- describing (ls -l)
    def size(self) -> str:
        return ""

    def mtime(self) -> str:
        return ""

    def desc(self) -> str:
        return ""

    # --- navigation
    async def list(self) -> list["Node"]:
        raise VfsError(f"{self.path}: not a directory")

    async def child(self, name: str) -> "Node | None":
        for n in await self.list():
            if n.name == name:
                return n
        return None

    def target(self) -> str:
        """Canonical path (links in /workspaces and /chats point to /projects/<slug>)."""
        return self.path

    # --- operations (raise VfsError when not supported)
    async def read(self) -> Content:
        if self.is_dir:
            raise VfsError(f"{self.path}: is a directory")
        raise VfsError(f"{self.path}: cannot be read")

    async def write(self, text: str, base: str | None = None) -> str:
        raise VfsError(f"{self.path}: read-only")

    async def remove(self) -> str:
        raise VfsError(f"{self.path}: cannot be removed")

    async def mkdir(self, name: str) -> str:
        raise VfsError(f"{self.path}: cannot create folders here")

    async def touch(self, name: str) -> str:
        raise VfsError(f"{self.path}: cannot create files here")

    def new_child(self, name: str) -> "Node | None":
        """A not-yet-existing child that `edit` may create (files, kb pages)."""
        return None

    # --- context
    def project_slug(self) -> str | None:
        m = re.match(r"^/(?:projects|archive)/([a-z0-9_-]+)", self.path)
        return m.group(1) if m else None


class StaticDir(Node):
    kind = "dir"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    def __init__(self, vfs, path, entries: list[tuple[str, type, str]], description: str = ""):
        super().__init__(vfs, path)
        self._entries = entries
        self._desc = description

    def desc(self):
        return self._desc

    async def list(self):
        out = []
        for name, cls, d in self._entries:
            n = cls(self.vfs, self.join(name))
            n._static_desc = d
            out.append(n)
        return out


class _DescMixin:
    _static_desc = ""

    def desc(self):
        return self._static_desc


# ---------------------------------------------------------------------------- root


class Root(StaticDir):
    kind = "root"

    def __init__(self, vfs):
        super().__init__(vfs, "/", [
            ("projects", ProjectsDir, "active projects"),
            ("archive", ArchiveDir, "archived projects"),
            ("workspaces", GroupsDir, "workspaces: groups of projects and their conventions"),
            ("chats", ChatsDir, "running chats"),
            ("kb", KbRoot, "knowledgebase"),
            ("vault", KeysDir, "keys, passwords and resources, and which project may use them"),
            ("settings", SettingsDir, "services, harnesses, hosts, backup, prompts, security…"),
        ])


# ---------------------------------------------------------------------------- projects


class ProjectsDir(_DescMixin, Node):
    kind = "projects"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"
    archived = False

    async def list(self):
        projs = await self.api.projects()
        return [ProjectNode(self.vfs, self.join(p["id"]), p) for p in projs
                if bool(p.get("archived")) == self.archived]

    async def child(self, name):
        for p in await self.api.projects():
            if p["id"] == name and bool(p.get("archived")) == self.archived:
                return ProjectNode(self.vfs, self.join(name), p)
        return None

    async def remove(self):
        raise VfsError("use rm on a project folder: rm /projects/<slug>")


class ArchiveDir(ProjectsDir):
    kind = "archive"
    archived = True


class ProjectNode(Node):
    kind = "project"
    is_dir = True
    icon = "◆"
    style = "bold #e6e8ee"

    @property
    def slug(self) -> str:
        return self.meta.get("id") or self.name

    def target(self):
        return f"/{'archive' if self.meta.get('archived') else 'projects'}/{self.slug}"

    def desc(self):
        bits = []
        if self.meta.get("starred"):
            bits.append("★")
        chat = self.meta.get("chat")
        if chat:
            bits.append(f"[chat {chat.get('state') or 'open'}]")
        bits.append(self.meta.get("name") or "")
        if self.meta.get("description"):
            bits.append("— " + self.meta["description"].splitlines()[0][:60])
        return " ".join(b for b in bits if b)

    def size(self):
        return self.meta.get("total_size_human") or ""

    def mtime(self):
        return fmt_time(self.meta.get("mtime") or self.meta.get("created_at"))

    async def list(self):
        base = self.target()
        return [
            ChatDir(self.vfs, base + "/chat", self.meta),
            FilesDir(self.vfs, base + "/files", self.meta, ""),
            ProjectSettingsDir(self.vfs, base + "/settings", self.meta),
            KbDir(self.vfs, base + "/kb", prefix=f"projects/{self.slug}"),
        ]

    async def remove(self):
        await self.api.delete_project(self.slug)
        return f"deleted project {self.slug}"


# ---- chat


class ChatDir(Node):
    kind = "chat"
    is_dir = True
    icon = "✦"
    style = "bold #58d68d"

    @property
    def slug(self):
        return self.meta.get("id") or self.path.split("/")[2]

    def desc(self):
        chat = self.meta.get("chat")
        return f"chat running ({chat.get('state') or 'open'})" if chat else "chat (not running)"

    async def list(self):
        try:
            sessions = await self.api.transcripts(self.slug)
        except ApiError:
            sessions = []
        sessions = sorted(sessions, key=lambda s: s.get("mtime") or 0, reverse=True)
        return [TranscriptNode(self.vfs, self.join(s["id"][:8]), {**s, "slug": self.slug})
                for s in sessions]

    async def read(self):
        info = await self.api.chat_info(self.slug)
        h = info.get("harness") or {}
        lines = [f"harness   {h.get('label', '?')}",
                 f"running   {'yes' if info.get('running') else 'no'}"]
        if info.get("chat"):
            c = info["chat"]
            lines += [f"idle      {int(c.get('idle', 0))}s",
                      f"clients   {c.get('attached', 0)}"]
        if info.get("session_size"):
            lines.append(f"session   {human(info['session_size'])}")
        if info.get("host"):
            lines.append(f"host      {info['host']}")
        return Content("\n".join(lines), title=f"chat · {self.slug}")


class TranscriptNode(Node):
    kind = "transcript"
    icon = "≡"
    style = "#8a92a3"

    def desc(self):
        return (self.meta.get("title") or "").replace("\n", " ")[:80]

    def size(self):
        return human(self.meta.get("size"))

    def mtime(self):
        return fmt_time(self.meta.get("mtime"))

    async def read(self):
        d = await self.api.transcript(self.meta["slug"], self.meta["id"], limit=0)
        return Content(transcript_markdown(d.get("messages", [])), "markdown",
                       title=self.meta.get("title") or self.meta["id"])


def transcript_markdown(msgs: list[dict]) -> str:
    out = []
    for m in msgs:
        who = "**You**" if m.get("role") == "user" else "**Agent**"
        ts = fmt_time(m.get("ts"))
        out.append(f"### {who}  `{ts}`\n\n{m.get('text', '').strip()}\n")
    return "\n---\n\n".join(out) if out else "_(empty conversation)_"


# ---- files


class FilesDir(Node):
    kind = "files"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    def __init__(self, vfs, path, meta, rel: str):
        super().__init__(vfs, path, meta)
        self.rel = rel

    @property
    def slug(self):
        return self.meta.get("id") or self.path.split("/")[2]

    def desc(self):
        if self.rel:
            n = self.meta.get("file_count")
            return f"{n} files" if n is not None else ""
        return "project files"

    def size(self):
        return self.meta.get("size_human", "") if self.rel else ""

    def mtime(self):
        return fmt_time(self.meta.get("mtime")) if self.rel else ""

    def _make(self, f: dict) -> Node:
        rel = posixpath.join(self.rel, f["name"]) if self.rel else f["name"]
        m = {**f, "id": self.slug}
        if f.get("is_dir"):
            return FilesDir(self.vfs, self.join(f["name"]), m, rel)
        return FileNode(self.vfs, self.join(f["name"]), m, rel)

    async def list(self):
        try:
            files = await self.api.files(self.slug, self.rel)
        except ApiError as e:
            raise VfsError(f"{self.path}: {e}") from e
        return [self._make(f) for f in files]

    async def mkdir(self, name):
        d = await self.api.new_folder(self.slug, self.rel, name)
        return f"created folder {d.get('path', name)}"

    async def touch(self, name):
        d = await self.api.new_file(self.slug, self.rel, name)
        return f"created {d.get('path', name)}"

    def new_child(self, name):
        rel = posixpath.join(self.rel, name) if self.rel else name
        return FileNode(self.vfs, self.join(name), {"id": self.slug, "new": True}, rel)

    async def remove(self):
        if not self.rel:
            raise VfsError("cannot remove the project folder itself (rm the project instead)")
        await self.api.delete_file(self.slug, self.rel)
        return f"deleted folder {self.rel}"


class FileNode(Node):
    kind = "file"
    icon = " "
    style = "#e6e8ee"

    def __init__(self, vfs, path, meta, rel: str):
        super().__init__(vfs, path, meta)
        self.rel = rel

    @property
    def slug(self):
        return self.meta.get("id") or self.path.split("/")[2]

    def size(self):
        return self.meta.get("size_human") or human(self.meta.get("size"))

    def mtime(self):
        return fmt_time(self.meta.get("mtime"))

    async def read(self):
        if self.meta.get("new"):
            return Content("", language_for(self.name), title=self.rel, editable=True)
        try:
            d = await self.api.file_content(self.slug, self.rel)
        except ApiError as e:
            raise VfsError(f"{self.rel}: {e}") from e
        text = d.get("content", "")
        if is_binary(text):
            raise VfsError(f"{self.rel}: binary file ({human(d.get('size'))}); "
                           f"use `download {self.name}`")
        return Content(text, language_for(self.name), title=self.rel, editable=True)

    async def write(self, text, base=None):
        if self.meta.get("new"):
            folder, _, name = self.rel.rpartition("/")
            await self.api.new_file(self.slug, folder, name)
        d = await self.api.save_file(self.slug, self.rel, text)
        return f"saved {self.rel} ({human(d.get('size'))})"

    async def remove(self):
        await self.api.delete_file(self.slug, self.rel)
        return f"deleted {self.rel}"


# ---- project settings


BOOL_TRUE = {"1", "true", "yes", "y", "on"}
BOOL_FALSE = {"0", "false", "no", "n", "off", ""}


def parse_bool(text: str) -> bool:
    t = text.strip().lower()
    if t in BOOL_TRUE:
        return True
    if t in BOOL_FALSE:
        return False
    raise VfsError(f"expected yes/no, got {text.strip()!r}")


class ProjectSettingsDir(Node):
    kind = "psettings"
    is_dir = True
    icon = "⚙"
    style = "bold #f0b44c"
    FIELDS = [
        ("name", "project name", True),
        ("description", "shown on the home card", True),
        ("group", "workspace name (empty = none)", True),
        ("starred", "favourite (yes/no)", True),
        ("archived", "archived (yes/no): hides the project and closes its chat", True),
        ("harness", "coding agent and its configuration", False),
        ("host", "remote host (empty = this server)", False),
    ]

    @property
    def slug(self):
        return self.meta.get("id") or self.path.split("/")[2]

    def desc(self):
        return "name, description, workspace, star, archive…"

    async def list(self):
        return [ProjectSettingNode(self.vfs, self.join(n), self.meta, n, d, w)
                for n, d, w in self.FIELDS]


class ProjectSettingNode(Node):
    kind = "psetting"
    icon = "•"
    style = "#e6e8ee"

    def __init__(self, vfs, path, meta, field_name, description, writable):
        super().__init__(vfs, path, meta)
        self.field, self._d, self.writable = field_name, description, writable

    @property
    def slug(self):
        return self.meta.get("id")

    def desc(self):
        return self._d

    async def value(self) -> str:
        p = await self.api.project(self.slug)
        f = self.field
        if f in ("starred", "archived"):
            return "yes" if p.get(f) else "no"
        if f == "group":
            gid = p.get("group_id")
            if not gid:
                return ""
            for g in await self.api.groups():
                if g["id"] == gid:
                    return g["name"]
            return gid
        if f == "harness":
            cfg = p.get("harness_config") or "{}"
            try:
                cfg = json.loads(cfg) if isinstance(cfg, str) else cfg
            except ValueError:
                pass
            extra = "  " + json.dumps(cfg) if cfg else ""
            return f"{p.get('harness', '')}{extra}"
        if f == "host":
            h = p.get("host")
            if not h:
                return ""
            return f"{h.get('name', '')} ({h.get('user', '')}@{h.get('host', '')}) " \
                   f"{p.get('remote_dir') or ''}".strip()
        return str(p.get(f) or "")

    async def read(self):
        return Content(await self.value(), title=f"{self.slug} · {self.field}",
                       editable=self.writable)

    async def write(self, text, base=None):
        if not self.writable:
            raise VfsError(f"{self.field} cannot be changed after creation")
        f, v = self.field, text.strip() if self.field != "description" else text.rstrip("\n")
        if f == "name":
            if not v:
                raise VfsError("the name cannot be empty")
            await self.api.update_project(self.slug, name=v)
        elif f == "description":
            await self.api.update_project(self.slug, description=v)
        elif f in ("starred", "archived"):
            await self.api.update_project(self.slug, **{f: parse_bool(v)})
        elif f == "group":
            gid = None
            if v:
                gid = await self.vfs.group_id(v)
                if not gid:
                    raise VfsError(f"no workspace named {v!r} (mkdir /workspaces/{slugify(v)} to create it)")
            await self.api.set_project_group(self.slug, gid)
        self.api.invalidate()
        return f"{self.slug}: {f} = {v or '(none)'}"


# ---------------------------------------------------------------------------- groups


class GroupsDir(_DescMixin, Node):
    kind = "groups"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    async def list(self):
        return [GroupNode(self.vfs, self.join(slugify(g["name"])), g)
                for g in await self.api.groups()]

    async def mkdir(self, name):
        g = await self.api.create_group(name)
        return f"created workspace {g['name']}"


class GroupNode(Node):
    kind = "group"
    is_dir = True
    icon = "◈"
    style = "bold #c792ea"

    @property
    def gid(self):
        return self.meta["id"]

    def desc(self):
        return f"{self.meta.get('icon') or ''} {self.meta.get('name', '')}".strip()

    async def list(self):
        projs = [p for p in await self.api.projects() if p.get("group_id") == self.gid]
        out: list[Node] = [GroupContextNode(self.vfs, self.join("context.md"), self.meta)]
        out += [ProjectLink(self.vfs, self.join(p["id"]), p) for p in projs]
        return out

    async def remove(self):
        await self.api.delete_group(self.gid)
        return f"deleted workspace {self.meta.get('name')}"


class ProjectLink(ProjectNode):
    """A project seen from a workspace: `cd` goes to its canonical path."""
    kind = "projectlink"
    icon = "↪"

    def desc(self):
        return f"→ {self.target()}  {super().desc()}"

    async def remove(self):
        await self.api.set_project_group(self.slug, None)
        return f"removed {self.slug} from the workspace"


class GroupContextNode(Node):
    kind = "groupcontext"
    icon = "≡"
    style = "#f0b44c"

    def desc(self):
        return "conventions copied into every project of the workspace"

    async def read(self):
        return Content(await self.api.group_context(self.meta["id"]), "markdown",
                       title=f"workspace context · {self.meta.get('name')}", editable=True)

    async def write(self, text, base=None):
        await self.api.set_group_context(self.meta["id"], text)
        return f"saved the context of workspace {self.meta.get('name')}"


# ---------------------------------------------------------------------------- chats


class ChatsDir(_DescMixin, Node):
    kind = "chats"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    async def list(self):
        svc = await self.api.services()
        act = await self.api.chats()
        out = []
        for c in svc.get("chats", []):
            slug = c.get("slug")
            out.append(RunningChat(self.vfs, self.join(slug), {**c, **(act.get(slug) or {})}))
        known = {n.name for n in out}
        for slug, a in act.items():
            if slug not in known:
                out.append(RunningChat(self.vfs, self.join(slug), {"slug": slug, **a}))
        return out


class RunningChat(Node):
    kind = "runningchat"
    icon = "✦"
    style = "#58d68d"

    def target(self):
        return f"/projects/{self.name}/chat"

    def desc(self):
        m = self.meta
        bits = [m.get("state") or "", f"idle {int(m.get('idle', 0))}s"]
        if m.get("attached"):
            bits.append(f"{m['attached']} viewer(s)")
        if m.get("memory"):
            bits.append(human(m["memory"]))
        return "  ".join(b for b in bits if b)

    async def read(self):
        return Content(json.dumps(self.meta, indent=2), "json", title=f"chat {self.name}")

    async def remove(self):
        await self.api.close_chat(self.name)
        return f"closed the chat of {self.name}"


# ---------------------------------------------------------------------------- knowledgebase


class KbDir(Node):
    """A folder of the knowledgebase (prefix '' = the root)."""
    kind = "kbdir"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    def __init__(self, vfs, path, prefix: str = "", meta=None):
        super().__init__(vfs, path, meta)
        self.prefix = prefix.strip("/")

    def desc(self):
        return self.meta.get("desc", "knowledgebase" if not self.prefix else "")

    async def list(self):
        # the server refuses prefix "projects" (it wants projects/<slug>): list all, filter
        tree = await self.api.kb_tree(self.prefix if self.prefix != "projects" else "")
        pre = self.prefix + "/" if self.prefix else ""
        dirs: dict[str, int] = {}
        docs: list[Node] = []
        for d in tree.get("docs", []):
            p = d["path"]
            if not p.startswith(pre):
                continue
            rest = p[len(pre):]
            if "/" in rest:
                top = rest.split("/", 1)[0]
                dirs[top] = dirs.get(top, 0) + 1
            else:
                docs.append(KbDoc(self.vfs, self.join(rest), d))
        if self.prefix == "projects":
            for pr in tree.get("projects", []):
                dirs.setdefault(pr["slug"], 0)
        if not self.prefix:
            dirs.setdefault("ork", 0)
            dirs.setdefault("projects", 0)
        out: list[Node] = [KbDir(self.vfs, self.join(n), pre + n, {"desc": f"{c} pages"})
                           for n, c in sorted(dirs.items())]
        return out + sorted(docs, key=lambda n: n.name)

    def new_child(self, name):
        if not name.endswith(".md"):
            name += ".md"
        p = (self.prefix + "/" if self.prefix else "") + name
        return KbDoc(self.vfs, self.join(name), {"path": p, "new": True})

    async def mkdir(self, name):
        raise VfsError("knowledgebase folders exist through their pages: "
                       f"edit {posixpath.join(self.path, name, 'index.md')}")


class KbRoot(_DescMixin, KbDir):
    kind = "kbdir"

    def __init__(self, vfs, path):
        super().__init__(vfs, path, "")


class KbDoc(Node):
    kind = "kbdoc"
    icon = "≡"
    style = "#e6e8ee"

    @property
    def kbpath(self) -> str:
        return self.meta["path"]

    def desc(self):
        return self.meta.get("title", "")

    def size(self):
        return human(self.meta.get("size"))

    def mtime(self):
        return fmt_time(self.meta.get("updated"))

    async def read(self):
        if self.meta.get("new"):
            title = posixpath.splitext(self.name)[0].replace("-", " ").title()
            return Content(f"# {title}\n\n", "markdown", title=self.kbpath, editable=True)
        try:
            d = await self.api.kb_doc(self.kbpath)
        except ApiError as e:
            raise VfsError(f"{self.kbpath}: {e}") from e
        return Content(d.get("content", ""), "markdown", title=d.get("title") or self.kbpath,
                       editable=bool(d.get("writable", True)), etag=d.get("etag"))

    async def write(self, text, base=None):
        try:
            r = await self.api.kb_write(self.kbpath, text, base=base)
        except ApiError as e:
            if e.status == 409:
                raise VfsError(f"{self.kbpath} changed meanwhile on the server: "
                               "reopen it and redo the edit") from e
            raise VfsError(f"{self.kbpath}: {e}") from e
        what = "created" if r.get("created") else ("saved" if r.get("changed") else "unchanged")
        extra = f" (broken links: {', '.join(r['broken'])})" if r.get("broken") else ""
        return f"{what} {self.kbpath}{extra}"

    async def remove(self):
        r = await self.api.kb_delete(self.kbpath)
        stale = r.get("stale_backlinks") or []
        return f"deleted {self.kbpath}" + (f" (linked from {', '.join(stale)})" if stale else "")


# ---------------------------------------------------------------------------- settings


class SettingsDir(Node):
    kind = "settings"
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"
    _static_desc = ""

    def desc(self):
        return self._static_desc

    async def list(self):
        return [
            ServicesDir(self.vfs, self.join("services"), desc="apps, Ork, knowledgebase (systemd)"),
            HarnessesDir(self.vfs, self.join("harnesses"), desc="coding agents"),
            HostsDir(self.vfs, self.join("hosts"), desc="remote machines"),
            BackupDir(self.vfs, self.join("backup"), desc="snapshots on an offsite NFS share"),
            PromptsDir(self.vfs, self.join("prompts"), desc="texts given to every chat"),
            VariablesDir(self.vfs, self.join("variables"), desc="placeholders of the prompts"),
            KbAccessDir(self.vfs, self.join("kb-access"),
                        desc="knowledgebase tokens of the projects, shared-pages writers"),
            SecurityNode(self.vfs, self.join("security")),
            UpdateNode(self.vfs, self.join("update")),
        ]


class UpdateNode(Node):
    """Ork's own release updates (`upgrade` checks and starts them)."""
    kind = "update"
    icon = "↻"
    style = "#e6e8ee"

    def desc(self):
        return "Ork releases: installed, newest, last update (upgrade [check|run])"

    async def read(self):
        try:
            d = await self.api.update_status()
        except ApiError as e:
            if e.status == 404:
                raise VfsError("this Ork has no release updates (older version)") from e
            raise
        return Content(render_update(d), title="Ork update")


def render_update(d: dict) -> str:
    lines = [f"{'installed':<12} {d.get('current') or '?'}",
             f"{'newest':<12} {d.get('latest') or '(not checked yet: upgrade check)'}"
             + ("   ← update available" if d.get("available") else ""),
             f"{'checked':<12} {fmt_time(d.get('checked_at')) or 'never'}"]
    if d.get("error"):
        lines.append(f"{'check error':<12} {d['error']}")
    if d.get("unavailable"):
        lines.append(f"{'unavailable':<12} {d['unavailable']}")
    if d.get("running"):
        lines.append(f"{'running':<12} an update is running")
    last = d.get("last") or {}
    if last:
        lines.append(f"{'last run':<12} {last.get('state', '?')}  {last.get('from', '')} → "
                     f"{last.get('to', '')}  {fmt_time(last.get('at'))}")
        if last.get("message"):
            lines.append(f"{'':<12} {last['message']}")
    if d.get("log"):
        lines += ["", "--- log of the last run ---", d["log"]]
    return "\n".join(lines)


class _ListDir(Node):
    is_dir = True
    icon = "▸"
    style = "bold #7aa2ff"

    def __init__(self, vfs, path, meta=None, desc: str = ""):
        super().__init__(vfs, path, meta)
        self._d = desc

    def desc(self):
        return self._d


class ServicesDir(_ListDir):
    kind = "services"

    async def list(self):
        d = await self.api.services()
        return [ServiceNode(self.vfs, self.join(s["name"]), s) for s in d.get("services", [])]


class ServiceNode(Node):
    kind = "service"
    icon = "⚙"

    @property
    def style(self):
        a = self.meta.get("active")
        return "#58d68d" if a == "active" else ("#ef5b6b" if a == "failed" else "#8a92a3")

    def desc(self):
        m = self.meta
        bits = [f"{m.get('active')}/{m.get('sub')}"]
        if m.get("project"):
            bits.append(f"project {m['project']}")
        if m.get("ports"):
            bits.append("ports " + ",".join(str(p) for p in m["ports"]))
        if m.get("memory"):
            bits.append(human(m["memory"]))
        if m.get("health") is not None:
            bits.append(f"health {m['health']}")
        return "  ".join(bits)

    async def read(self):
        info = json.dumps(self.meta, indent=2)
        try:
            logs = await self.api.service_logs(self.name)
            text = logs.get("logs") or logs.get("text") or logs.get("lines") or logs
            if isinstance(text, list):
                text = "\n".join(map(str, text))
            elif isinstance(text, dict):
                text = json.dumps(text, indent=2)
        except ApiError as e:
            text = f"(logs unavailable: {e})"
        return Content(f"{info}\n\n--- logs ---\n{text}", title=f"service {self.name}")


class HarnessesDir(_ListDir):
    kind = "harnesses"

    async def list(self):
        d = await self.api.harnesses()
        return [HarnessNode(self.vfs, self.join(h["id"]), h) for h in d.get("harnesses", [])]


class HarnessNode(Node):
    kind = "harness"
    icon = "◎"

    @property
    def style(self):
        return "#58d68d" if (self.meta.get("detect") or {}).get("installed") else "#8a92a3"

    def desc(self):
        m = self.meta
        det = m.get("detect") or {}
        state = f"installed {det.get('version') or ''}".strip() if det.get("installed") \
            else "not installed"
        return f"{m.get('label')} ({m.get('provider')}) — {state}; {m.get('projects', 0)} projects"

    async def read(self):
        return Content(json.dumps(self.meta, indent=2), "json", title=self.meta.get("label", ""))


class HostsDir(_ListDir):
    kind = "hosts"

    async def list(self):
        return [HostNode(self.vfs, self.join(slugify(h.get("name") or h["id"])), h)
                for h in await self.api.hosts()]


class HostNode(Node):
    """A remote machine; as a directory it browses the host's folders (from /)."""
    kind = "host"
    is_dir = True
    icon = "⌂"
    style = "bold #e6e8ee"

    @property
    def hid(self) -> str:
        return self.meta["id"]

    def remote_path(self) -> str:
        return "/"

    def desc(self):
        m = self.meta
        return f"{m.get('user')}@{m.get('host')}:{m.get('port')}  {m.get('name', '')}"

    async def list(self):
        try:
            d = await self.api.host_dirs(self.hid, self.remote_path())
        except ApiError as e:
            raise VfsError(f"{self.path}: {e}") from e
        base = d.get("path") or self.remote_path()
        return [RemoteDir(self.vfs, self.join(n), self.meta, posixpath.join(base, n))
                for n in d.get("dirs", [])]

    async def child(self, name):
        return RemoteDir(self.vfs, self.join(name), self.meta,
                         posixpath.join(self.remote_path(), name))

    async def read(self):
        info = dict(self.meta)
        try:
            info["info"] = await self.api.host_info(self.hid)
        except ApiError as e:
            info["info"] = f"unreachable: {e}"
        return Content(json.dumps(info, indent=2), "json", title=f"host {self.meta.get('name')}")

    async def mkdir(self, name):
        p = await self.api.host_mkdir(self.hid, posixpath.join(self.remote_path(), name))
        return f"created {p.get('path')} on {self.meta.get('name')}"

    async def remove(self):
        await self.api.delete_host(self.hid)
        return f"removed host {self.meta.get('name')}"


class RemoteDir(HostNode):
    kind = "remotedir"
    icon = "▸"
    style = "bold #7aa2ff"

    def __init__(self, vfs, path, meta, rpath: str):
        super().__init__(vfs, path, meta)
        self.rpath = rpath

    def remote_path(self) -> str:
        return self.rpath

    def desc(self):
        return f"{self.meta.get('name')}:{self.rpath}"

    async def read(self):
        try:
            d = await self.api.host_size(self.hid, self.rpath)
        except ApiError as e:
            raise VfsError(f"{self.rpath}: {e}") from e
        return Content(json.dumps(d, indent=2), "json", title=f"{self.meta.get('name')}:{self.rpath}")

    async def remove(self):
        raise VfsError("remote folders are not deleted from Ork")


def split_projects(value: Any) -> list[str]:
    """A vault entry's `projects` as a list: ["*"] = every project, [] = none. Accepts the
    canonical form ("*", "a,b", "") and older free text ("a, b", "all", "tutti")."""
    if isinstance(value, list):
        items = [str(v).strip() for v in value]
    else:
        items = re.split(r"[\s,;]+", str(value or ""))
    items = [i for i in items if i]
    if any(i.lower() in ("*", "all", "tutti") for i in items):
        return ["*"]
    return sorted(set(items))


def assignment(value: Any) -> tuple[str, str]:
    """(text, style) describing where a vault entry is usable."""
    ps = split_projects(value)
    if ps == ["*"]:
        return "all projects", "#58d68d"
    if not ps:
        return "no project: not usable from chats or apps", "#f0b44c"
    return ", ".join(ps), "#c0c6d4"


class KeysDir(_ListDir):
    kind = "keys"

    async def list(self):
        out: list[Node] = [KeyLogNode(self.vfs, self.join("recent-use"))]
        out += [KeyNode(self.vfs, self.join(s["name"]), s) for s in await self.api.secrets()]
        return out


class KeyLogNode(Node):
    """Which project used which vault entry, and whether Ork served or refused it."""
    kind = "keylog"
    icon = "≡"
    style = "#7aa2ff"

    def desc(self):
        return "recent use of the keys by projects (served / refused)"

    async def read(self):
        try:
            log = await self.api.secrets_log()
        except ApiError as e:
            if e.status == 404:
                raise VfsError("this Ork does not log the use of keys (older version)") from e
            raise
        lines = [f"{'when':<16}  {'project':<20} {'key':<28} {'op':<5} result"]
        for r in log:
            lines.append(f"{fmt_time(r.get('ts')):<16}  {r.get('project') or '':<20} "
                         f"{r.get('name') or '':<28} {r.get('op') or '':<5} "
                         f"{'served' if r.get('ok') else 'REFUSED (not assigned or unknown)'}")
        if not log:
            lines.append("(no use by projects yet)")
        return Content("\n".join(lines), title="vault: recent use by projects")

    async def remove(self):
        raise VfsError("the log of key use cannot be deleted")


class KeyNode(Node):
    kind = "key"
    icon = "⚿"
    FIELDS = ("name", "label", "provider", "projects", "notes")

    @property
    def style(self):          # type: ignore[override]
        return "#f0b44c" if split_projects(self.meta.get("projects")) else "#8a92a3"

    def desc(self):
        m = self.meta
        val = "(resource, no value)" if m.get("empty") else m.get("masked", "")
        where, _ = assignment(m.get("projects"))
        by = f" · made by {m['created_by']}" if m.get("created_by") else ""
        return f"{val:<14} → {where} · {m.get('provider', '')} · {m.get('label', '')}{by}"

    def mtime(self):
        return fmt_time(self.meta.get("updated_at"))

    async def read(self):
        m = self.meta
        lines = [f"{k:<9} {m.get(k, '')}" for k in ("name", "label", "provider")]
        lines.append(f"{'usable':<9} {assignment(m.get('projects'))[0]}")
        if m.get("created_by"):
            lines.append(f"{'made by':<9} project {m['created_by']} (it may change or delete it)")
        lines.append(f"{'value':<9} {'(none: resource)' if m.get('empty') else m.get('masked')}")
        if m.get("notes"):
            lines += ["", m["notes"]]
        return Content("\n".join(lines), title=f"key {m.get('name')}")

    async def remove(self):
        await self.api.delete_secret(self.meta["id"])
        return f"deleted key {self.meta.get('name')}"


class BackupDir(_ListDir):
    kind = "backup"

    async def list(self):
        try:
            problem = (await self.api.backup()).get("mount_problem") or ""
        except ApiError:
            problem = ""
        return [
            BackupNode(self.vfs, self.join("config"), {"what": "config", "problem": problem}),
            BackupNode(self.vfs, self.join("status"), {"what": "status"}),
            BackupNode(self.vfs, self.join("log"), {"what": "log"}),
            SnapshotsDir(self.vfs, self.join("snapshots"), desc="dated snapshots"),
        ]


class BackupNode(Node):
    kind = "backupitem"
    icon = "•"
    DESC = {"config": "NFS share, schedule, retention, what to include (JSON)",
            "status": "last and next run", "log": "output of the last run"}

    @property
    def style(self):          # type: ignore[override]
        return "#f0b44c" if self.meta.get("problem") else "#e6e8ee"

    def desc(self):
        if self.meta.get("problem"):
            return "⚠ " + self.meta["problem"]
        return self.DESC[self.meta["what"]]

    async def read(self):
        d = await self.api.backup()
        w = self.meta["what"]
        if w == "config":
            return Content(json.dumps(d.get("config", {}), indent=2), "json",
                           title="backup config", editable=True)
        if w == "status":
            st = {k: v for k, v in d.items() if k not in ("config", "log")}
            return Content(json.dumps(st, indent=2), "json", title="backup status")
        return Content(d.get("log") or "(no log)", title="backup log")

    async def write(self, text, base=None):
        if self.meta["what"] != "config":
            raise VfsError("read-only")
        try:
            cfg = json.loads(text)
        except ValueError as e:
            raise VfsError(f"invalid JSON: {e}") from e
        await self.api.backup_config(cfg)
        return "saved the backup configuration"


class SnapshotsDir(_ListDir):
    kind = "snapshots"

    async def list(self):
        snaps = await self.api.backup_snapshots()
        out = []
        for s in snaps:
            name = s if isinstance(s, str) else (s.get("name") or s.get("id") or str(s))
            out.append(SnapshotNode(self.vfs, self.join(name),
                                    s if isinstance(s, dict) else {"name": s}))
        return out


class SnapshotNode(Node):
    kind = "snapshot"
    icon = "◷"
    style = "#e6e8ee"

    def desc(self):
        return " ".join(f"{k}={v}" for k, v in self.meta.items() if k != "name")[:80]

    async def read(self):
        return Content(json.dumps(self.meta, indent=2), "json", title=f"snapshot {self.name}")


class PromptsDir(_ListDir):
    kind = "prompts"

    async def list(self):
        return [PromptNode(self.vfs, self.join(p["id"]), p) for p in await self.api.prompts()]


class PromptNode(Node):
    kind = "prompt"
    icon = "≡"

    @property
    def style(self):
        return "#f0b44c" if self.meta.get("custom") else "#e6e8ee"

    def desc(self):
        return (("[edited] " if self.meta.get("custom") else "") + self.meta.get("title", ""))

    async def read(self):
        d = await self.api.prompt(self.name)
        return Content(d.get("text", ""), "markdown", title=d.get("title", self.name),
                       editable=True)

    async def write(self, text, base=None):
        await self.api.save_prompt(self.name, text)
        return f"saved prompt {self.name}"

    async def remove(self):
        await self.api.reset_prompt(self.name)
        return f"prompt {self.name} restored to its default"


class VariablesDir(_ListDir):
    kind = "variables"

    async def list(self):
        d = await self.api.system()
        return [VariableNode(self.vfs, self.join(v["key"]), v) for v in d.get("variables", [])]

    def new_child(self, name):
        return VariableNode(self.vfs, self.join(name), {"key": name, "kind": "custom",
                                                       "new": True, "value": ""})


class VariableNode(Node):
    kind = "variable"
    icon = "$"

    @property
    def style(self):
        return "#8a92a3" if self.meta.get("kind") == "constant" else "#e6e8ee"

    def desc(self):
        m = self.meta
        v = str(m.get("value", ""))
        v = v if len(v) < 40 else v[:37] + "…"
        return f"{v:<40} {m.get('kind', '')}"

    async def read(self):
        return Content(str(self.meta.get("value", "")), title=f"{{{self.name}}}",
                       editable=self.meta.get("kind") != "constant")

    async def write(self, text, base=None):
        if self.meta.get("kind") == "constant":
            raise VfsError(f"{self.name} is a constant (detected from the host)")
        await self.api.set_variable(self.name, text.strip(),
                                    self.meta.get("desc") if not self.meta.get("new") else "",
                                    create=bool(self.meta.get("new")))
        return f"{{{self.name}}} = {text.strip() or '(default)'}"

    async def remove(self):
        if self.meta.get("kind") != "custom":
            raise VfsError(f"{self.name} is built in: set it empty to restore its default")
        await self.api.delete_variable(self.name)
        return f"deleted variable {self.name}"


class KbAccessDir(_ListDir):
    kind = "kbaccess"

    async def list(self):
        return [KbAccessNode(self.vfs, self.join(p["slug"]), p)
                for p in await self.api.kb_access()]


class KbAccessNode(Node):
    """`cat`: the project's kb access; `write … yes|no`: may it write the shared ork/ pages."""
    kind = "kbaccessitem"
    icon = "⚿"

    @property
    def style(self):
        return "#f0b44c" if self.meta.get("can_write_shared") else "#e6e8ee"

    def desc(self):
        m = self.meta
        tok = f"token since {fmt_time(m.get('since'))}" if m.get("token") else "no token"
        return f"{tok}  ·  writes ork/: {'yes' if m.get('can_write_shared') else 'no'}"

    async def read(self):
        return Content("yes" if self.meta.get("can_write_shared") else "no",
                       title=f"{self.name} may write the shared ork/ pages", editable=True)

    async def write(self, text, base=None):
        v = parse_bool(text)
        await self.api.kb_access_set(self.name, can_write_shared=v)
        return f"{self.name}: writes ork/ = {'yes' if v else 'no'}"


class SecurityNode(Node):
    kind = "security"
    icon = "⚿"
    style = "#f0b44c"

    def desc(self):
        return "password and two-factor login (passwd, 2fa)"

    async def read(self):
        me = await self.api.me()
        tfa = me.get("twofa") or {}
        lines = [f"user        {me.get('username')}",
                 f"two-factor  {'on' if tfa.get('enabled') else 'off'}"]
        if tfa.get("enabled"):
            lines.append(f"recovery    {tfa.get('recovery_left', 0)} codes left")
        lines += ["", "commands: passwd · 2fa setup · 2fa disable"]
        return Content("\n".join(lines), title="security")


# ---------------------------------------------------------------------------- resolver


LEGACY_PATHS = (("/settings/keys", "/vault"), ("/groups", "/workspaces"))


class VFS:
    def __init__(self, api: "Client"):
        self.api = api
        self.root = Root(self)

    @staticmethod
    def normalize(path: str, cwd: str = "/") -> str:
        if not path or path == "~":
            return "/"
        if path.startswith("~/"):
            path = "/" + path[2:]
        if not path.startswith("/"):
            path = posixpath.join(cwd, path)
        out = posixpath.normpath(path)
        out = "/" if out in (".", "//") else out.replace("//", "/")
        for old, new in LEGACY_PATHS:      # names used before Ork 0.1.0
            if out == old or out.startswith(old + "/"):
                return new + out[len(old):]
        return out

    async def resolve(self, path: str, cwd: str = "/", allow_new: bool = False) -> Node:
        """Node at `path`. With allow_new, a missing last component may be a creatable child."""
        full = self.normalize(path, cwd)
        node: Node = self.root
        parts = [p for p in full.split("/") if p]
        for i, part in enumerate(parts):
            if not node.is_dir:
                raise VfsError(f"{node.path}: not a directory")
            nxt = await node.child(part)
            if nxt is None:
                if allow_new and i == len(parts) - 1:
                    nxt = node.new_child(part)
                if nxt is None:
                    raise VfsError(f"{posixpath.join(node.path, part)}: no such file or directory")
            node = nxt
        return node

    async def group_id(self, name: str) -> str | None:
        for g in await self.api.groups():
            if g["name"] == name or slugify(g["name"]) == slugify(name) or g["id"] == name:
                return g["id"]
        return None

    async def complete(self, partial: str, cwd: str, dirs_only: bool = False) -> list[str]:
        """Completions of a path argument (as typed: relative or absolute)."""
        head, _, tail = partial.rpartition("/")
        base = head + "/" if _ else ""
        try:
            d = await self.resolve(head or ("/" if partial.startswith("/") else "."), cwd)
            entries = await d.list() if d.is_dir else []
        except (VfsError, ApiError):
            return []
        out = []
        for n in entries:
            if n.name.startswith(tail) and (n.is_dir or not dirs_only):
                out.append(base + n.name + ("/" if n.is_dir else ""))
        return sorted(out)
