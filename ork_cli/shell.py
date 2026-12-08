"""The ork-cli shell: cd / ls / cat / edit … over the Ork virtual filesystem.

UI-independent: the Textual app, the plain REPL and `ork-cli -c` all drive the same Shell.
"""

from __future__ import annotations

import json
import os
import posixpath
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from rich.columns import Columns
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from . import logo
from .api import ApiError, AuthRequired, Client
from .ui_base import UI, Field
from .vfs import (VFS, ChatDir, Content, FileNode, FilesDir, KbDir, KbDoc, KeyNode, KeysDir,
                  render_update, split_projects,
                  HostsDir, Node, ProjectNode, ProjectsDir, VfsError, human, slugify)


class ShellError(Exception):
    pass


@dataclass
class Command:
    name: str
    fn: Callable[["Shell", list[str]], Awaitable[Any]]
    usage: str
    help: str
    section: str
    aliases: tuple[str, ...] = ()
    args: str = "path"            # completion: path | dir | command | none


COMMANDS: dict[str, Command] = {}
ALIASES: dict[str, str] = {}


def command(name, usage, help, section, aliases=(), args="path"):
    def deco(fn):
        COMMANDS[name] = Command(name, fn, usage, help, section, tuple(aliases), args)
        for a in aliases:
            ALIASES[a] = name
        return fn
    return deco


def flags(args: list[str], known: str) -> tuple[set[str], list[str]]:
    """Split single-letter flags (-l, -rf) from positional arguments."""
    fl: set[str] = set()
    rest = []
    for a in args:
        if a.startswith("-") and len(a) > 1 and not a.startswith("--") and a[1:].isalpha():
            for ch in a[1:]:
                if ch not in known:
                    raise ShellError(f"unknown option -{ch}")
                fl.add(ch)
        elif a.startswith("--") and len(a) > 2:
            fl.add(a[2:])
        else:
            rest.append(a)
    return fl, rest


NAV_COMMANDS = {"ls", "ll", "cd", "pwd", "tree"}


class Shell:
    """`navigation=False` (the TUI): no ls/cd/pwd/tree and no autocd; the location is changed
    by the menus through `set_cwd`, and commands still take paths relative to it."""

    def __init__(self, api: Client, ui: UI, navigation: bool = True):
        self.api, self.ui = api, ui
        self.navigation = navigation
        self.vfs = VFS(api)
        self.cwd = "/"
        self.prev = "/"
        self.node: Node = self.vfs.root

    # ------------------------------------------------------------------ helpers
    def prompt(self) -> str:
        user = self.api.username or "?"
        return f"{user}@ork:{self.cwd}$ "

    async def resolve(self, path: str, allow_new: bool = False) -> Node:
        try:
            return await self.vfs.resolve(path, self.cwd, allow_new=allow_new)
        except VfsError:
            # bare project slug from anywhere: `cd myproject`
            if "/" not in path and path not in (".", ".."):
                for base in ("/projects/", "/archive/"):
                    try:
                        return await self.vfs.resolve(base + path)
                    except VfsError:
                        pass
            raise

    def project_of(self, node: Node | None = None) -> str | None:
        return (node or self.node).project_slug()

    async def need_project(self, arg: str | None) -> str:
        if arg:
            n = await self.resolve(arg)
            slug = n.project_slug() or (n.slug if isinstance(n, ProjectNode) else None)
            if not slug:
                raise ShellError(f"{arg}: not a project")
            return slug
        slug = self.project_of()
        if not slug:
            raise ShellError("not inside a project: open one or name it")
        return slug

    async def set_cwd(self, node: Node) -> None:
        target = node.target()
        if target != node.path:
            node = await self.vfs.resolve(target)
        if not node.is_dir:
            raise ShellError(f"{node.path}: not a directory")
        if node.path != self.cwd:
            self.prev = self.cwd
        self.cwd, self.node = node.path, node
        self.ui.cwd_changed(self.cwd, node)

    async def refresh_cwd(self) -> None:
        """Re-resolve the current directory (after renames, archive…); climb if it vanished."""
        self.api.invalidate()
        path = self.cwd
        while True:
            try:
                node = await self.vfs.resolve(path)
                break
            except (VfsError, ApiError):
                if path == "/":
                    node = self.vfs.root
                    break
                path = posixpath.dirname(path)
        self.cwd, self.node = node.path, node
        self.ui.cwd_changed(self.cwd, node)

    # ------------------------------------------------------------------ running
    async def run(self, line: str) -> bool:
        """Run one command line. Returns False when the shell should exit."""
        line = line.strip()
        if not line or line.startswith("#"):
            return True
        for part in self._split_chain(line):
            try:
                argv = shlex.split(part)
            except ValueError as e:
                self.ui.error(f"syntax: {e}")
                return True
            if not argv:
                continue
            name = ALIASES.get(argv[0], argv[0])
            cmd = COMMANDS.get(name)
            if cmd and not self.navigation and name in NAV_COMMANDS:
                self.ui.error(f"{argv[0]}: not available here: move with the menus "
                              "(Tab switches window, arrows move, Enter opens)")
                return True
            if not cmd and self.navigation:
                # a bare path that is a directory: cd into it (zsh's autocd)
                try:
                    n = await self.resolve(argv[0])
                    if len(argv) == 1 and n.is_dir:
                        await self.set_cwd(n)
                        continue
                except (VfsError, ApiError):
                    pass
            if not cmd:
                self.ui.error(f"{argv[0]}: unknown command (type `help`)")
                return True
            try:
                res = await cmd.fn(self, argv[1:])
                if res is False:
                    return False
            except (ShellError, VfsError) as e:
                self.ui.error(str(e))
                return True
            except AuthRequired:
                raise
            except ApiError as e:
                self.ui.error(f"{name}: {e}")
                return True
        return True

    @staticmethod
    def _split_chain(line: str) -> list[str]:
        """Split on ';' outside quotes."""
        out, cur, quote = [], [], ""
        for ch in line:
            if quote:
                if ch == quote:
                    quote = ""
            elif ch in "'\"":
                quote = ch
            elif ch == ";":
                out.append("".join(cur))
                cur = []
                continue
            cur.append(ch)
        out.append("".join(cur))
        return [p for p in out if p.strip()]

    # ------------------------------------------------------------------ completion
    def command_names(self) -> list[str]:
        names = set(COMMANDS) | set(ALIASES)
        if not self.navigation:
            names = {n for n in names if ALIASES.get(n, n) not in NAV_COMMANDS}
        return sorted(names)

    async def complete(self, line: str) -> list[str]:
        """Completions for the last word of `line` (whole replacement words)."""
        try:
            words = shlex.split(line) if line.strip() else []
        except ValueError:
            return []
        if line.endswith(" ") or not words:
            words.append("")
        if len(words) == 1:
            w = words[0]
            out = [n for n in self.command_names() if n.startswith(w)]
            if self.navigation and ("/" in w or not out):
                out += await self.vfs.complete(w, self.cwd, dirs_only=True)
            return out
        name = ALIASES.get(words[0], words[0])
        cmd = COMMANDS.get(name)
        if cmd and cmd.args == "command":
            return [n for n in self.command_names() if n in COMMANDS
                    and n.startswith(words[-1])]
        if cmd and cmd.args == "none":
            return []
        return await self.vfs.complete(words[-1], self.cwd,
                                       dirs_only=bool(cmd and cmd.args == "dir"))

    # ------------------------------------------------------------------ rendering
    @staticmethod
    def styled_name(n: Node) -> Text:
        t = Text()
        t.append(n.icon + " ", style="#8a92a3")
        t.append(n.name + ("/" if n.is_dir else ""), style=n.style or "")
        return t

    def render_listing(self, nodes: list[Node], long: bool) -> Any:
        if not nodes:
            return Text("(empty)", style="#8a92a3 italic")
        if not long:
            return Columns([self.styled_name(n) for n in nodes], padding=(0, 3), equal=False)
        t = Table(box=None, show_header=True, header_style="bold #8a92a3", pad_edge=False,
                  padding=(0, 2), expand=False)
        wname = max(len(n.name) for n in nodes) + 3
        t.add_column("name", no_wrap=True, min_width=min(wname, 40))
        t.add_column("size", justify="right", style="#8a92a3", no_wrap=True,
                     min_width=max([len(n.size()) for n in nodes] + [4]))
        t.add_column("modified", style="#8a92a3", no_wrap=True,
                     min_width=16 if any(n.mtime() for n in nodes) else 8)
        t.add_column("description", overflow="ellipsis", no_wrap=True, max_width=90)
        for n in nodes:
            t.add_row(self.styled_name(n), n.size(), n.mtime(), escape(n.desc()))
        return t


# ============================================================================ commands
# ---------------------------------------------------------------- navigation

@command("ls", "ls [-l] [path…]", "List a directory (-l: details)", "navigate",
         aliases=("dir",))
async def cmd_ls(sh: Shell, args):
    fl, paths = flags(args, "la1")
    long = "l" in fl
    for i, p in enumerate(paths or ["."]):
        n = await sh.resolve(p)
        if n.target() != n.path and n.is_dir:
            n = await sh.vfs.resolve(n.target())
        if len(paths) > 1:
            sh.ui.print(Text(("\n" if i else "") + n.path + ":", style="bold"))
        if not n.is_dir:
            sh.ui.print(sh.render_listing([n], long))
            continue
        sh.ui.print(sh.render_listing(await n.list(), long))


async def _ll(sh: Shell, args):
    return await cmd_ls(sh, ["-l", *args])
COMMANDS["ll"] = Command("ll", _ll, "ll [path…]", "Same as ls -l", "navigate")


@command("cd", "cd [path|-]", "Change directory (`cd -` = previous, bare slug = that project)",
         "navigate", args="dir")
async def cmd_cd(sh: Shell, args):
    p = args[0] if args else "/"
    if p == "-":
        p = sh.prev
    await sh.set_cwd(await sh.resolve(p))


@command("pwd", "pwd", "Print the current directory", "navigate", args="none")
async def cmd_pwd(sh: Shell, args):
    sh.ui.print(sh.cwd)


@command("tree", "tree [path] [-L depth]", "Show a directory tree (default depth 2)",
         "navigate", args="dir")
async def cmd_tree(sh: Shell, args):
    depth = 2
    if "-L" in args:
        i = args.index("-L")
        try:
            depth = int(args[i + 1])
        except (IndexError, ValueError):
            raise ShellError("usage: tree [path] [-L depth]")
        args = args[:i] + args[i + 2:]
    root = await sh.resolve(args[0] if args else ".")
    from rich.tree import Tree
    tree = Tree(sh.styled_name(root))

    async def walk(node: Node, branch, level):
        if level >= depth or not node.is_dir:
            return
        try:
            kids = await node.list()
        except (VfsError, ApiError) as e:
            branch.add(Text(f"({e})", style="#ef5b6b"))
            return
        for k in kids[:200]:
            b = branch.add(sh.styled_name(k))
            if k.target() == k.path:
                await walk(k, b, level + 1)
    await walk(root, tree, 0)
    sh.ui.print(tree)


@command("find", "find <text> [path]", "Find entries whose name contains <text> (depth 4)",
         "files")
async def cmd_find(sh: Shell, args):
    if not args:
        raise ShellError("usage: find <text> [path]")
    needle = args[0].lower()
    root = await sh.resolve(args[1] if len(args) > 1 else ".")
    hits: list[Node] = []

    async def walk(node: Node, level):
        if level > 4 or not node.is_dir or len(hits) > 300:
            return
        try:
            kids = await node.list()
        except (VfsError, ApiError):
            return
        for k in kids:
            if needle in k.name.lower():
                hits.append(k)
            if k.is_dir and k.target() == k.path:
                await walk(k, level + 1)
    await walk(root, 0)
    for h in hits:
        sh.ui.print(Text(h.path + ("/" if h.is_dir else ""), style=h.style or ""))
    if not hits:
        sh.ui.print(Text("no match", style="#8a92a3"))


# ---------------------------------------------------------------- reading / writing

@command("cat", "cat <path…>", "Print a file, page, transcript, setting…", "files")
async def cmd_cat(sh: Shell, args):
    if not args:
        raise ShellError("usage: cat <path…>")
    for p in args:
        c = await (await sh.resolve(p)).read()
        if c.language and c.language not in ("markdown",) and sh.ui.interactive:
            from rich.syntax import Syntax
            sh.ui.print(Syntax(c.text, c.language, theme="monokai", background_color="default",
                               word_wrap=True))
        else:
            sh.ui.print(Text(c.text))


@command("open", "open <path>", "Open in the viewer (directories: go there; chat: attach)", "files",
         aliases=("view", "less", "more"))
async def cmd_open(sh: Shell, args):
    if not args:
        raise ShellError("usage: open <path>")
    n = await sh.resolve(args[0])
    if isinstance(n, ChatDir) or n.kind == "runningchat":
        slug = n.project_slug() or n.name
        await sh.ui.attach_chat(slug)
        return
    if n.is_dir:
        await sh.set_cwd(n)
        return
    await sh.ui.view(await n.read(), n)


@command("edit", "edit <path>", "Edit a file, page, prompt, setting… (creates files and pages)",
         "files", aliases=("vi", "vim", "nano"))
async def cmd_edit(sh: Shell, args):
    if not args:
        raise ShellError("usage: edit <path>")
    path = args[0]
    try:
        n = await sh.resolve(path, allow_new=True)
    except VfsError:
        parent = await sh.resolve(posixpath.dirname(path) or ".")
        if isinstance(parent, KeysDir):
            return await key_form(sh, None, posixpath.basename(path))
        raise
    if isinstance(n, KeyNode):
        return await key_form(sh, n.meta, n.name)
    if n.is_dir:
        raise ShellError(f"{n.path}: is a directory")
    c = await n.read()
    if not c.editable:
        raise ShellError(f"{n.path}: read-only")
    text = await sh.ui.edit(c, n)
    if text is None:
        sh.ui.print(Text("not saved", style="#8a92a3"))
        return
    if text == c.text and not n.meta.get("new"):
        sh.ui.print(Text("unchanged", style="#8a92a3"))
        return
    sh.ui.ok(await n.write(text, base=c.etag))
    if n.kind in ("psetting",):
        await sh.refresh_cwd()
    sh.ui.refresh_view()


@command("write", "write <path> <text…>", "Replace a file/setting with the given text",
         "files")
async def cmd_write(sh: Shell, args):
    if len(args) < 2:
        raise ShellError("usage: write <path> <text…>")
    n = await sh.resolve(args[0], allow_new=True)
    text = " ".join(args[1:])
    base = None
    if isinstance(n, KbDoc) and not n.meta.get("new"):
        base = (await n.read()).etag
    sh.ui.ok(await n.write(text + ("\n" if isinstance(n, (FileNode, KbDoc)) else ""), base))
    if n.kind == "psetting":
        await sh.refresh_cwd()
    sh.ui.refresh_view()


@command("set", "set <setting|variable> <value…>",
         "Set a project setting (in settings/) or a prompt variable", "files")
async def cmd_set(sh: Shell, args):
    if len(args) < 1:
        raise ShellError("usage: set <name> <value…>")
    name, value = args[0], " ".join(args[1:])
    try:
        n = await sh.resolve(name)
    except VfsError:
        slug = sh.project_of()
        cand = f"/projects/{slug}/settings/{name}" if slug else f"/settings/variables/{name}"
        try:
            n = await sh.resolve(cand, allow_new=not slug)
        except VfsError:
            n = await sh.resolve(f"/settings/variables/{name}", allow_new=True)
    sh.ui.ok(await n.write(value))
    await sh.refresh_cwd()


@command("mkdir", "mkdir <name>", "Create a folder (files), a workspace (/workspaces) or a project "
         "(/projects)", "files")
async def cmd_mkdir(sh: Shell, args):
    if not args:
        raise ShellError("usage: mkdir <name>")
    for a in args:
        parent = await sh.resolve(posixpath.dirname(a) or ".")
        name = posixpath.basename(a.rstrip("/"))
        if isinstance(parent, ProjectsDir) and not parent.archived:
            p = await sh.api.create_project(name=name, description="")
            sh.ui.ok(f"created project {p['id']}")
        else:
            sh.ui.ok(await parent.mkdir(name))
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("touch", "touch <name>", "Create an empty file (or a vault key / host form)", "files")
async def cmd_touch(sh: Shell, args):
    if not args:
        raise ShellError("usage: touch <name>")
    for a in args:
        parent = await sh.resolve(posixpath.dirname(a) or ".")
        name = posixpath.basename(a)
        if isinstance(parent, KeysDir):
            await key_form(sh, None, name)
        elif isinstance(parent, HostsDir):
            await host_form(sh, name)
        elif isinstance(parent, KbDir):
            n = parent.new_child(name)
            sh.ui.ok(await n.write((await n.read()).text))
        else:
            sh.ui.ok(await parent.touch(name))
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("rm", "rm [-f] <path…>", "Delete files, folders, pages, keys, projects (asks first)",
         "files", aliases=("del", "rmdir"))
async def cmd_rm(sh: Shell, args):
    fl, paths = flags(args, "frR")
    if not paths:
        raise ShellError("usage: rm [-f] <path…>")
    for p in paths:
        n = await sh.resolve(p)
        what = {"project": "project (folder, chat, history: everything)",
                "projectlink": "project from its workspace", "group": "workspace",
                "key": "vault key", "host": "remote host", "runningchat": "running chat",
                "prompt": "custom prompt (restores the default)"}.get(n.kind, "")
        label = f"{what} {n.path}".strip() if what else n.path
        if "f" not in fl:
            if n.kind == "project":
                ans = await sh.ui.ask(f"Delete {label}? Type the slug to confirm")
                if ans != n.slug:
                    sh.ui.print(Text("cancelled", style="#8a92a3"))
                    continue
            elif not await sh.ui.confirm(f"Delete {label}?"):
                sh.ui.print(Text("cancelled", style="#8a92a3"))
                continue
        sh.ui.ok(await n.remove())
    await sh.refresh_cwd()


async def _copy_or_move(sh: Shell, args, move: bool):
    if len(args) != 2:
        raise ShellError(f"usage: {'mv' if move else 'cp'} <src> <dest-folder>")
    src = await sh.resolve(args[0])
    if isinstance(src, KbDoc):
        if not move:
            c = await src.read()
            dst = await sh.resolve(args[1], allow_new=True)
            if dst.is_dir:
                dst = dst.new_child(src.name)
            sh.ui.ok(await dst.write(c.text))
            return
        dpath = sh.vfs.normalize(args[1], sh.cwd)
        try:
            d = await sh.vfs.resolve(dpath)
            if isinstance(d, KbDir):
                dpath = posixpath.join(d.path, src.name)
        except VfsError:
            pass
        kb = dpath.split("/kb/", 1)
        if dpath.startswith("/kb/"):
            dst_kb = dpath[len("/kb/"):]
        elif len(kb) == 2 and dpath.startswith(("/projects/", "/archive/")):
            dst_kb = f"projects/{dpath.split('/')[2]}/{kb[1]}"
        else:
            raise ShellError("the destination must be inside a knowledgebase folder")
        if not dst_kb.endswith(".md"):
            dst_kb += ".md"
        r = await sh.api.kb_move(src.kbpath, dst_kb)
        sh.ui.ok(f"moved {src.kbpath} → {r.get('path', dst_kb)}")
        return
    if not isinstance(src, (FileNode, FilesDir)) or (isinstance(src, FilesDir) and not src.rel):
        raise ShellError(f"{src.path}: only project files and kb pages can be copied/moved")
    dst = await sh.resolve(args[1])
    if not isinstance(dst, FilesDir):
        raise ShellError(f"{args[1]}: the destination must be a folder of a project "
                         "(renaming is not supported by Ork)")
    d = await sh.api.copy_file(src.slug, src.rel, dst.slug, dst.rel, move=move)
    if d.get("unchanged"):
        sh.ui.print(Text("already there", style="#8a92a3"))
    else:
        sh.ui.ok(f"{'moved' if move else 'copied'} {src.rel} → {dst.slug}:"
                 f"{posixpath.join(dst.rel, d.get('copied', ''))}")


@command("cp", "cp <src> <dest-folder>", "Copy a file/folder (also across projects), or a page",
         "files")
async def cmd_cp(sh: Shell, args):
    await _copy_or_move(sh, args, False)
    sh.ui.refresh_view()


@command("mv", "mv <src> <dest-folder>", "Move a file/folder into a folder, or move/rename a page",
         "files")
async def cmd_mv(sh: Shell, args):
    await _copy_or_move(sh, args, True)
    await sh.refresh_cwd()


@command("upload", "upload <local-path…> [-d folder]",
         "Upload local files or folders into the current project folder", "files")
async def cmd_upload(sh: Shell, args):
    dest = "."
    if "-d" in args:
        i = args.index("-d")
        if i + 1 >= len(args):
            raise ShellError("usage: upload <local…> [-d folder]")
        dest = args[i + 1]
        args = args[:i] + args[i + 2:]
    if not args:
        raise ShellError("usage: upload <local-path…> [-d folder]")
    d = await sh.resolve(dest)
    if not isinstance(d, FilesDir):
        raise ShellError("upload into a project's files/ folder (go there or use -d)")
    total = 0
    for a in args:
        p = Path(os.path.expanduser(a))
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file():
                    sub = str(f.parent.relative_to(p.parent))
                    await sh.api.upload(d.slug, f, d.rel, sub=sub)
                    total += 1
        elif p.is_file():
            saved = await sh.api.upload(d.slug, p, d.rel)
            total += 1
            if saved and saved[0] != p.name:
                sh.ui.print(Text(f"{p.name} saved as {saved[0]}", style="#8a92a3"))
        else:
            raise ShellError(f"{a}: no such local file")
    sh.ui.ok(f"uploaded {total} file(s) to {d.slug}:/{d.rel}")
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("download", "download <path> [local-dest]", "Download a project file to this machine",
         "files", aliases=("get",))
async def cmd_download(sh: Shell, args):
    if not args:
        raise ShellError("usage: download <path> [local-dest]")
    n = await sh.resolve(args[0])
    if not isinstance(n, FileNode):
        raise ShellError(f"{n.path}: only project files can be downloaded")
    dest = Path(os.path.expanduser(args[1] if len(args) > 1 else n.name))
    if dest.is_dir():
        dest = dest / n.name
    size = await sh.api.download(n.slug, n.rel, dest)
    sh.ui.ok(f"downloaded {n.rel} → {dest} ({human(size)})")


@command("ask", "ask <file>", "Type \"File `path`: \" into the project's chat prompt", "chat")
async def cmd_ask(sh: Shell, args):
    if not args:
        raise ShellError("usage: ask <file>")
    n = await sh.resolve(args[0])
    if not isinstance(n, (FileNode, FilesDir)):
        raise ShellError("ask works on project files")
    d = await sh.api.ask(n.slug, n.rel)
    sh.ui.ok(f"chat: {d.get('status')}  (attach with `chat`)")


@command("copy", "copy <path> | copy last", "Copy content to the clipboard (OSC 52); "
         "`copy last` = the agent's last reply", "files")
async def cmd_copy(sh: Shell, args):
    if not args:
        raise ShellError("usage: copy <path> | copy last [project]")
    if args[0] == "last":
        slug = await sh.need_project(args[1] if len(args) > 1 else None)
        sessions = sorted(await sh.api.transcripts(slug), key=lambda s: s.get("mtime") or 0)
        if not sessions:
            raise ShellError("no conversation yet")
        msgs = (await sh.api.transcript(slug, sessions[-1]["id"], limit=50))["messages"]
        last = next((m for m in reversed(msgs) if m.get("role") == "assistant"), None)
        if not last:
            raise ShellError("no reply yet")
        sh.ui.copy(last["text"])
        sh.ui.print(Text(last["text"]))
        sh.ui.ok("copied the last reply")
        return
    c = await (await sh.resolve(args[0])).read()
    sh.ui.copy(c.text)
    sh.ui.ok(f"copied {len(c.text)} characters")


# ---------------------------------------------------------------- chat

@command("chat", "chat [project] [--new]", "Attach to the project's chat (Ctrl-] detaches); "
         "--new starts a fresh conversation", "chat", aliases=("attach",), args="dir")
async def cmd_chat(sh: Shell, args):
    fl, rest = flags(args, "n")
    slug = await sh.need_project(rest[0] if rest else None)
    await sh.ui.attach_chat(slug, new=bool({"n", "new"} & fl))
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("newchat", "newchat [project]", "Close the current conversation and attach to a new one",
         "chat", args="dir")
async def cmd_newchat(sh: Shell, args):
    slug = await sh.need_project(args[0] if args else None)
    if sh.ui.interactive and not await sh.ui.confirm(
            f"Start a new conversation in {slug}? (the current one stays in the history)"):
        return
    await sh.ui.attach_chat(slug, new=True)
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("close", "close [project]", "Close a running chat", "chat", args="dir")
async def cmd_close(sh: Shell, args):
    slug = await sh.need_project(args[0] if args else None)
    await sh.api.close_chat(slug)
    sh.ui.ok(f"closed the chat of {slug}")
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("chats", "chats", "List running chats", "chat", args="none")
async def cmd_chats(sh: Shell, args):
    await cmd_ls(sh, ["-l", "/chats"])


@command("sync", "sync [project] [--flush]", "Remote project: sync state (--flush forces a sync)",
         "chat", args="dir")
async def cmd_sync(sh: Shell, args):
    fl, rest = flags(args, "f")
    slug = await sh.need_project(rest[0] if rest else None)
    if fl & {"f", "flush"}:
        d = await sh.api.remote_flush(slug)
    else:
        d = await sh.api.remote(slug)
    sh.ui.print(Text(json.dumps(d, indent=2)))


# ---------------------------------------------------------------- projects

async def _project_flag(sh: Shell, args, **fields):
    slug = await sh.need_project(args[0] if args else None)
    await sh.api.update_project(slug, **fields)
    sh.ui.ok(f"{slug}: " + ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in fields.items()))
    await sh.refresh_cwd()


@command("star", "star [project]", "Mark a project as favourite", "projects", args="dir")
async def cmd_star(sh, args):
    await _project_flag(sh, args, starred=True)


@command("unstar", "unstar [project]", "Remove the favourite mark", "projects", args="dir")
async def cmd_unstar(sh, args):
    await _project_flag(sh, args, starred=False)


@command("archive", "archive [project]", "Archive a project (closes its chat)", "projects",
         args="dir")
async def cmd_archive(sh, args):
    await _project_flag(sh, args, archived=True)


@command("unarchive", "unarchive [project]", "Bring a project back from the archive",
         "projects", args="dir")
async def cmd_unarchive(sh, args):
    await _project_flag(sh, args, archived=False)


@command("rename", "rename <new name>", "Rename the current project (display name)", "projects",
         args="none")
async def cmd_rename(sh, args):
    if not args:
        raise ShellError("usage: rename <new name>")
    slug = await sh.need_project(None)
    await sh.api.update_project(slug, name=" ".join(args))
    sh.ui.ok(f"{slug} renamed to {' '.join(args)}")
    await sh.refresh_cwd()


@command("workspace", "workspace <workspace|-> [project]", "Put a project in a workspace (- = none)",
         "projects", aliases=("group",), args="none")
async def cmd_group(sh, args):
    if not args:
        raise ShellError("usage: workspace <workspace|-> [project]")
    slug = await sh.need_project(args[1] if len(args) > 1 else None)
    gid = None
    if args[0] != "-":
        gid = await sh.vfs.group_id(args[0])
        if not gid:
            raise ShellError(f"no workspace {args[0]!r} (create it: mkdir /workspaces/{slugify(args[0])})")
    await sh.api.set_project_group(slug, gid)
    sh.ui.ok(f"{slug}: workspace {'none' if not gid else args[0]}")
    await sh.refresh_cwd()


@command("new", "new [project|workspace|key|host|page|file] [name]",
         "Create something (project: full form with harness, model, host, workspace)", "projects",
         aliases=("mkproject",), args="none")
async def cmd_new(sh: Shell, args):
    what = args[0] if args else "project"
    name = " ".join(args[1:])
    if what == "project":
        return await project_form(sh, name)
    if what in ("workspace", "group"):
        if not name:
            name = await sh.ui.ask("Workspace name") or ""
        if name:
            g = await sh.api.create_group(name)
            sh.ui.ok(f"created workspace {g['name']}  (/workspaces/{slugify(g['name'])})")
        return
    if what == "key":
        return await key_form(sh, None, name)
    if what == "host":
        return await host_form(sh, name)
    if what in ("file", "page"):
        if not name:
            raise ShellError(f"usage: new {what} <name>")
        return await cmd_edit(sh, [name])
    # `new <name>` = new project called <name>
    return await project_form(sh, " ".join(args))


async def project_form(sh: Shell, name: str = "", group: str | None = None):
    hs = await sh.api.harnesses()
    groups = await sh.api.groups()
    hosts = await sh.api.hosts()
    if group is None and sh.node.kind == "group":
        group = sh.node.meta.get("id")
    harness_choices = [(h["id"], f"{h['label']} ({h['provider']})"
                        + ("" if (h.get("detect") or {}).get("installed") else " — not installed"))
                       for h in hs["harnesses"] if h.get("status") == "ready"]
    fields = [
        Field("name", "Name", name, required=True),
        Field("description", "Description", "", "multiline"),
        Field("harness", "Harness", hs.get("default", "claude"), "choice", harness_choices),
        Field("model", "Model (empty = harness default; or the endpoint's model)", ""),
        Field("endpoint", "Custom endpoint URL (OpenAI-compatible; empty = none)", "",
              help="Only for harnesses that support custom endpoints (pi, opencode…)"),
        Field("login", "Endpoint key: vault entry name (empty = none)", ""),
        Field("group", "Workspace", group or "", "choice",
              [("", "(none)")] + [(g["id"], g["name"]) for g in groups]),
        Field("host", "Run on", "", "choice",
              [("", "this server")] + [(h["id"], f"{h['name']} ({h['user']}@{h['host']})")
                                       for h in hosts]),
        Field("remote_dir", "Folder on the remote host (absolute)", ""),
        Field("remote_sync", "Two-way sync with the remote folder", True, "bool"),
    ]
    vals = await sh.ui.form("New project", fields)
    if not vals:
        return
    hcfg: dict = {}
    if vals.get("endpoint"):
        hcfg = {"endpoint": vals["endpoint"], "model": vals.get("model", ""),
                "login": vals.get("login") or "none"}
    elif vals.get("model"):
        hcfg = {"model": vals["model"]}
    body = {"name": vals["name"], "description": vals.get("description", ""),
            "harness": vals["harness"], "harness_config": hcfg,
            "group_id": vals.get("group") or None, "host_id": vals.get("host") or None,
            "remote_dir": vals.get("remote_dir") or None,
            "remote_sync": bool(vals.get("remote_sync", True))}
    p = await sh.api.create_project(**body)
    sh.ui.ok(f"created project {p['id']}")
    await sh.set_cwd(await sh.vfs.resolve(f"/projects/{p['id']}"))


ALL_PROJECTS = ("*", "All projects (also future ones)")


async def key_form(sh: Shell, meta: dict | None, name: str = ""):
    m = meta or {}
    projs = sorted(await sh.api.projects(), key=lambda p: p["id"])
    choices = [ALL_PROJECTS] + [
        (p["id"], p["id"] + (f"  ({p['name']})" if p.get("name") and p["name"] != p["id"]
                             else "") + ("  [archived]" if p.get("archived") else ""))
        for p in projs]
    fields = [
        Field("name", "Name (environment variable)", m.get("name", name), required=True),
        Field("label", "Description", m.get("label", "")),
        Field("provider", "Service", m.get("provider", "")),
        Field("projects", "Usable by", split_projects(m.get("projects", "")), "multi",
              choices=choices,
              help="Only the projects chosen here can read it from their chats and apps "
                   "(vault.py inside the project folder); none = only Ork and Settings."),
        Field("value", "Value" + (" (empty = keep the current one)" if meta else
                                  " (empty = a resource without credentials)"), "", "password"),
        Field("notes", "Notes (how to use it; published to the kb for resources)",
              m.get("notes", ""), "multiline"),
    ]
    vals = await sh.ui.form("Edit key" if meta else "New key", fields)
    if not vals:
        return
    chosen = split_projects(vals.get("projects"))
    unknown = [p for p in chosen if p != "*" and p not in {c[0] for c in choices}]
    if unknown:
        raise ShellError(f"no such project: {', '.join(unknown)} (nothing saved)")
    if not chosen and not await sh.ui.confirm(
            f"{vals['name']} is assigned to no project: no chat or app will be able to use it. "
            "Save anyway?"):
        sh.ui.print(Text("nothing saved", style="#8a92a3"))
        return
    vals["projects"] = chosen
    if meta:
        if not vals.get("value"):
            vals.pop("value", None)
        await sh.api.update_secret(meta["id"], **vals)
        sh.ui.ok(f"saved key {vals['name']}")
    else:
        await sh.api.create_secret(**vals)
        sh.ui.ok(f"created key {vals['name']}")
    sh.api.invalidate()
    sh.ui.refresh_view()


async def host_form(sh: Shell, name: str = ""):
    fields = [
        Field("name", "Name", name, required=True),
        Field("host", "Address (IP or DNS name)", "", required=True),
        Field("port", "SSH port", "22"),
        Field("user", "User", "root"),
        Field("password", "Password (used once to install Ork's SSH key; empty if the key is "
              "already authorised)", "", "password"),
    ]
    vals = await sh.ui.form("Add a remote host", fields)
    if not vals:
        return
    h = await sh.api.add_host(vals["name"], vals["host"], vals.get("port") or 22,
                              vals.get("user") or "root", vals.get("password", ""))
    sh.ui.ok(f"added host {h.get('name', vals['name'])}")
    sh.api.invalidate()
    sh.ui.refresh_view()


# ---------------------------------------------------------------- knowledgebase

@command("search", "search <words…>", "Search the knowledgebase (inside a project: its pages "
         "first, then all)", "kb", aliases=("grep",), args="none")
async def cmd_search(sh: Shell, args):
    if not args:
        raise ShellError("usage: search <words…>")
    words = " ".join(args)
    res = await sh.api.kb_search(words, limit=25)
    if not res:
        sh.ui.print(Text("no results", style="#8a92a3"))
        return
    t = Table(box=None, show_header=False, padding=(0, 2))
    t.add_column(no_wrap=True)
    t.add_column(style="#8a92a3")
    for r in res:
        t.add_row(Text("/kb/" + r["path"], style="bold #7aa2ff"),
                  Text(f"{r.get('title', '')} — {r.get('snippet', '')}"[:160]))
    sh.ui.print(t)


@command("recent", "recent [n]", "Latest knowledgebase changes", "kb", args="none")
async def cmd_recent(sh: Shell, args):
    n = int(args[0]) if args and args[0].isdigit() else 20
    t = Table(box=None, show_header=False, padding=(0, 2))
    for c in await sh.api.kb_recent(n):
        paths = ", ".join(f"{p['status']} {p['path']}" for p in c.get("paths", []))
        t.add_row(Text(c.get("date", "")[:16].replace("T", " "), style="#8a92a3"),
                  Text(c.get("author", ""), style="#c792ea"), Text(paths))
    sh.ui.print(t)


async def _kbnode(sh: Shell, arg: str) -> KbDoc:
    n = await sh.resolve(arg)
    if not isinstance(n, KbDoc):
        raise ShellError(f"{arg}: not a knowledgebase page")
    return n


@command("history", "history <page>", "Revisions of a knowledgebase page", "kb")
async def cmd_history(sh: Shell, args):
    if not args:
        raise ShellError("usage: history <page>")
    n = await _kbnode(sh, args[0])
    t = Table(box=None, show_header=False, padding=(0, 2))
    for h in await sh.api.kb_history(n.kbpath):
        t.add_row(Text(h["rev"][:10], style="#f0b44c"), Text(h["date"][:16].replace("T", " "),
                  style="#8a92a3"), Text(h.get("author", ""), style="#c792ea"),
                  Text(h.get("message", "")))
    sh.ui.print(t)


@command("links", "links <page>", "Links, broken links and backlinks of a page", "kb")
async def cmd_links(sh: Shell, args):
    if not args:
        raise ShellError("usage: links <page>")
    n = await _kbnode(sh, args[0])
    d = await sh.api.kb_links(n.kbpath)
    for k, style in (("links", "#7aa2ff"), ("broken", "#ef5b6b"), ("backlinks", "#58d68d")):
        sh.ui.print(Text(f"{k}:", style="bold"))
        for p in d.get(k, []) or ["(none)"]:
            sh.ui.print(Text("  " + p, style=style))


@command("rev", "rev <page> <revision>", "Show a page at an old revision", "kb")
async def cmd_rev(sh: Shell, args):
    if len(args) != 2:
        raise ShellError("usage: rev <page> <revision>")
    n = await _kbnode(sh, args[0])
    revs = [h["rev"] for h in await sh.api.kb_history(n.kbpath) if h["rev"].startswith(args[1])]
    if not revs:
        raise ShellError(f"no revision {args[1]}")
    d = await sh.api.kb_doc(n.kbpath, rev=revs[0])
    await sh.ui.view(Content(d.get("content", ""), "markdown",
                             title=f"{n.kbpath} @ {revs[0][:10]}"), n)


# ---------------------------------------------------------------- services & settings

async def _svc(sh: Shell, args, action):
    if not args:
        raise ShellError(f"usage: {action} <service>")
    unit = posixpath.basename(args[0].rstrip("/"))
    await sh.api.service_action(unit, action)
    sh.ui.ok(f"{action}: {unit}")
    sh.api.invalidate()
    sh.ui.refresh_view()


@command("start", "start <service>", "Start a service", "settings")
async def cmd_start(sh, args):
    await _svc(sh, args, "start")


@command("stop", "stop <service>", "Stop a service", "settings")
async def cmd_stop(sh, args):
    if sh.ui.interactive and args and not await sh.ui.confirm(f"Stop {args[0]}?"):
        return
    await _svc(sh, args, "stop")


@command("restart", "restart <service>", "Restart a service", "settings")
async def cmd_restart(sh, args):
    await _svc(sh, args, "restart")


@command("logs", "logs <service>", "Recent logs of a service", "settings")
async def cmd_logs(sh: Shell, args):
    if not args:
        raise ShellError("usage: logs <service>")
    unit = posixpath.basename(args[0].rstrip("/"))
    d = await sh.api.service_logs(unit)
    text = d.get("logs") if isinstance(d, dict) else d
    if isinstance(text, list):
        text = "\n".join(map(str, text))
    sh.ui.print(Text(str(text if text is not None else json.dumps(d, indent=2))))


async def _harness(sh: Shell, args, action):
    if not args:
        raise ShellError(f"usage: {action} <harness>")
    hid = posixpath.basename(args[0].rstrip("/"))
    if action == "uninstall" and sh.ui.interactive and not await sh.ui.confirm(
            f"Uninstall {hid}? (its logins and histories stay)"):
        return
    d = await sh.api.harness_action(hid, action)
    sh.ui.ok(f"{action} {hid}: started ({d.get('job', {}).get('state', 'running')}); "
             f"follow with `hlog {hid}`")


@command("install", "install <harness>", "Install a coding agent", "settings")
async def cmd_install(sh, args):
    await _harness(sh, args, "install")


@command("update", "update <harness>", "Update a coding agent", "settings")
async def cmd_update(sh, args):
    await _harness(sh, args, "update")


@command("uninstall", "uninstall <harness>", "Uninstall a coding agent", "settings")
async def cmd_uninstall(sh, args):
    await _harness(sh, args, "uninstall")


@command("hlog", "hlog <harness>", "Log of the last harness installation", "settings")
async def cmd_hlog(sh: Shell, args):
    if not args:
        raise ShellError("usage: hlog <harness>")
    d = await sh.api.harness_log(posixpath.basename(args[0].rstrip("/")))
    sh.ui.print(Text(json.dumps(d.get("job"), indent=2), style="#8a92a3"))
    sh.ui.print(Text(d.get("log") or "(empty log)"))


@command("reveal", "reveal <key>", "Show a vault value and copy it to the clipboard", "settings")
async def cmd_reveal(sh: Shell, args):
    if not args:
        raise ShellError("usage: reveal <key>")
    name = posixpath.basename(args[0].rstrip("/"))
    for s in await sh.api.secrets():
        if s["name"] == name:
            v = await sh.api.secret_value(s["id"])
            sh.ui.copy(v)
            sh.ui.print(Text(v, style="#f0b44c"))
            sh.ui.ok("copied to the clipboard")
            return
    raise ShellError(f"no key {name}")


@command("models", "models <endpoint-url> [vault-key]",
         "List the models of an OpenAI-compatible endpoint (key read from the vault by Ork)",
         "settings", args="none")
async def cmd_models(sh: Shell, args):
    if not args:
        raise ShellError("usage: models <endpoint-url> [vault-key]")
    ids = await sh.api.endpoint_models(args[0], args[1] if len(args) > 1 else "")
    sh.ui.print(Columns([Text(i) for i in ids]) if ids else Text("no models", style="#8a92a3"))


@command("kbtoken", "kbtoken <project> [rotate|shared yes|no]",
         "Knowledgebase access of a project: rotate its token, allow writing ork/ pages",
         "kb", args="dir")
async def cmd_kbtoken(sh: Shell, args):
    if not args:
        return await cmd_ls(sh, ["-l", "/settings/kb-access"])
    slug = posixpath.basename(args[0].rstrip("/"))
    if len(args) == 1:
        return await cmd_cat(sh, [f"/settings/kb-access/{slug}"])
    if args[1] == "rotate":
        if sh.ui.interactive and not await sh.ui.confirm(
                f"Rotate the kb token of {slug}? (its running chat must re-read .ork/kb-token)"):
            return
        await sh.api.kb_access_set(slug, rotate=True)
        sh.ui.ok(f"new kb token for {slug}")
    elif args[1] == "shared" and len(args) == 3:
        n = await sh.resolve(f"/settings/kb-access/{slug}")
        sh.ui.ok(await n.write(args[2]))
    else:
        raise ShellError("usage: kbtoken <project> [rotate|shared yes|no]")
    sh.ui.refresh_view()


@command("reset", "reset <prompt>", "Restore a prompt to its default", "settings")
async def cmd_reset(sh: Shell, args):
    if not args:
        raise ShellError("usage: reset <prompt>")
    pid = posixpath.basename(args[0].rstrip("/"))
    if sh.ui.interactive and not await sh.ui.confirm(f"Restore prompt {pid} to its default?"):
        return
    await sh.api.reset_prompt(pid)
    sh.ui.ok(f"prompt {pid} restored")


@command("backup", "backup [status|run|test|snapshots|restore <snapshot> <project>]",
         "Backups: status, run now, test the share, list snapshots, restore a project",
         "settings", args="none")
async def cmd_backup(sh: Shell, args):
    sub = args[0] if args else "status"
    if sub == "status":
        d = await sh.api.backup()
        cfg = d.get("config", {})
        st = d.get("status", {})
        sh.ui.print(Text(f"enabled   {cfg.get('enabled')}\nshare     {cfg.get('server')}:"
                         f"{cfg.get('export')}\nschedule  {json.dumps(cfg.get('schedule'))}\n"
                         f"keep      {cfg.get('keep_daily')}d/{cfg.get('keep_weekly')}w/"
                         f"{cfg.get('keep_monthly')}m\nstatus    {json.dumps(st)}"))
        if d.get("mount_problem"):
            sh.ui.print(Text(f"⚠ {d['mount_problem']}", style="#f0b44c"))
    elif sub == "run":
        d = await sh.api.backup_run()
        sh.ui.ok(f"backup started ({d.get('unit')})")
    elif sub == "test":
        d = await sh.api.backup_test()
        sh.ui.print(Text(json.dumps(d, indent=2)))
    elif sub in ("snapshots", "ls"):
        await cmd_ls(sh, ["-l", "/settings/backup/snapshots"])
    elif sub == "restore":
        if len(args) != 3:
            raise ShellError("usage: backup restore <snapshot> <project>")
        if sh.ui.interactive and not await sh.ui.confirm(
                f"Restore {args[2]} from snapshot {args[1]}? (restored as a new project)"):
            return
        d = await sh.api.backup_restore(args[1], args[2])
        sh.ui.ok(f"restored as project {d.get('project')}")
    else:
        raise ShellError("usage: backup [status|run|test|snapshots|restore <snap> <project>]")


@command("upgrade", "upgrade [status|check|run]",
         "Ork's own updates: installed and newest release, check now, install the newest",
         "settings", args="none")
async def cmd_upgrade(sh: Shell, args):
    sub = args[0] if args else "status"
    if sub not in ("status", "check", "run"):
        raise ShellError("usage: upgrade [status|check|run]")
    try:
        d = await sh.api.update_status(check=sub in ("check", "run"))
    except ApiError as e:
        if e.status == 404:
            raise ShellError("this Ork has no release updates (older version)") from e
        raise
    sh.ui.print(Text(render_update({**d, "log": "" if sub == "run" else d.get("log")})))
    if sub != "run":
        return
    if d.get("unavailable"):
        raise ShellError(f"updates are not available here: {d['unavailable']}")
    if not d.get("available"):
        sh.ui.ok("already at the newest release")
        return
    pw = await sh.ui.ask("Your Ork password (to start the update)", password=True)
    if not pw:
        return
    r = await sh.api.start_update(pw)
    sh.ui.ok(f"update to {d.get('latest')} started ({r.get('unit', '')}): Ork restarts; "
             "`upgrade` shows the result")


@command("passwd", "passwd", "Change your Ork password", "settings", args="none")
async def cmd_passwd(sh: Shell, args):
    vals = await sh.ui.form("Change password", [
        Field("old", "Current password", "", "password", required=True),
        Field("new", "New password (10+ characters)", "", "password", required=True),
        Field("new2", "Repeat the new password", "", "password", required=True)])
    if not vals:
        return
    if vals["new"] != vals["new2"]:
        raise ShellError("the two new passwords do not match")
    await sh.api.change_password(vals["old"], vals["new"])
    sh.ui.ok("password updated")


@command("2fa", "2fa [status|setup|disable]", "Two-factor login (TOTP authenticator app)",
         "settings", args="none")
async def cmd_2fa(sh: Shell, args):
    sub = args[0] if args else "status"
    if sub == "status":
        c = await sh.vfs.resolve("/settings/security")
        sh.ui.print(Text((await c.read()).text))
    elif sub == "setup":
        pw = await sh.ui.ask("Your password", password=True)
        if not pw:
            return
        d = await sh.api.twofa_setup(pw)
        secret = d.get("secret", "")
        uri = d.get("uri") or d.get("otpauth") or ""
        from .qr import qr_text
        if uri:
            try:
                sh.ui.print(qr_text(uri))
            except Exception:
                pass
        sh.ui.print(Text(f"secret: {secret}\nuri:    {uri}", style="#f0b44c"))
        code = await sh.ui.ask("Code shown by the authenticator app")
        if not code:
            sh.ui.print(Text("setup not confirmed: 2FA stays off", style="#8a92a3"))
            return
        r = await sh.api.twofa_confirm(code)
        sh.ui.ok("two-factor login is on. Recovery codes (keep them safe):")
        sh.ui.print(Text("\n".join(r.get("recovery_codes", [])), style="bold"))
        sh.on_new_session()
    elif sub == "disable":
        vals = await sh.ui.form("Disable two-factor login", [
            Field("password", "Password", "", "password", required=True),
            Field("code", "Current code (or a recovery code)", "", required=True)])
        if not vals:
            return
        await sh.api.twofa_disable(vals["password"], vals["code"])
        sh.ui.ok("two-factor login is off")
        sh.on_new_session()
    else:
        raise ShellError("usage: 2fa [status|setup|disable]")


# ---------------------------------------------------------------- session & misc

@command("whoami", "whoami", "Current user and server", "session", args="none")
async def cmd_whoami(sh: Shell, args):
    me = await sh.api.me()
    sh.ui.print(f"{me['username']} @ {sh.api.base_url}  (2FA "
                f"{'on' if (me.get('twofa') or {}).get('enabled') else 'off'})")


@command("status", "status", "Server resources, running chats, services summary", "session",
         aliases=("top",), args="none")
async def cmd_status(sh: Shell, args):
    d = await sh.api.services()
    h = d.get("host", {})
    mem_used = (h.get("mem_total", 0) - h.get("mem_available", 0))
    t = Table(box=None, show_header=False, padding=(0, 2))
    t.add_row("memory", f"{human(mem_used)} / {human(h.get('mem_total'))}")
    t.add_row("disk free", f"{human(h.get('disk_free'))} / {human(h.get('disk_total'))}")
    t.add_row("load", " ".join(h.get("load", [])) + f"  ({h.get('cpus')} cpus)")
    svcs = d.get("services", [])
    act = sum(1 for s in svcs if s.get("active") == "active")
    t.add_row("services", f"{act}/{len(svcs)} active")
    t.add_row("chats", str(len(d.get("chats", []))))
    try:
        sysinfo = await sh.api.system()
    except ApiError:
        sysinfo = {}
    run = sysinfo.get("run") or {}
    try:
        info = await sh.api.info() or {}
    except ApiError:
        info = {}
    version = info.get("version") or sysinfo.get("version")
    if version:
        t.add_row("ork", f"{version} (API {info.get('api', '?')})"
                         + (f" on {sysinfo['hostname']}" if sysinfo.get("hostname") else ""))
    if run.get("mode") == "user":
        t.add_row("runs as", f"{run.get('service_user')} (chats and apps as "
                             f"{run.get('harness_user')}), without root")
    elif run.get("mode"):
        t.add_row("runs as", "root")
    if d.get("dead_routes"):
        t.add_row("dead routes", ", ".join(map(str, d["dead_routes"])))
    sh.ui.print(t)
    warn = await sh.api.compat_warning()
    if warn:
        sh.ui.warn(warn)


@command("clear", "clear", "Clear the output", "session", aliases=("cls",), args="none")
async def cmd_clear(sh: Shell, args):
    sh.ui.clear()


@command("refresh", "refresh", "Reload the current view from the server", "session",
         aliases=("r",), args="none")
async def cmd_refresh(sh: Shell, args):
    await sh.refresh_cwd()
    sh.ui.refresh_view()


@command("logo", "logo", "Show the Ork logo", "session", args="none")
async def cmd_logo(sh: Shell, args):
    sh.ui.print(logo.banner())


@command("servers", "servers", "Switch to another Ork server (the server list)", "session",
         aliases=("server", "switch"), args="none")
async def cmd_servers(sh: Shell, args):
    sh.on_servers()


@command("notice", "notice [on|off]",
         "The message before entering a chat (how to come back with Ctrl-])", "chat",
         args="none")
async def cmd_notice(sh: Shell, args):
    settings = sh.settings
    if settings is None:
        raise ShellError("no settings here")
    if args and args[0] in ("on", "off"):
        settings.set_option("chat_notice", args[0] == "on")
    elif args:
        raise ShellError("usage: notice [on|off]")
    on = settings.option("chat_notice", True)
    sh.ui.print(Text(f"notice before entering a chat: {'on' if on else 'off'}"
                     + ("" if on else "  (Ctrl-] still leaves a chat)"), style="#8a92a3"))


@command("logout", "logout", "Log out of this server (forget the session)", "session",
         args="none")
async def cmd_logout(sh: Shell, args):
    await sh.api.logout()
    sh.on_logout()
    return False


@command("exit", "exit", "Quit ork-cli (chats keep running on the server)", "session",
         aliases=("quit", "q"), args="none")
async def cmd_exit(sh: Shell, args):
    sh.ui.quit()
    return False


SECTIONS = [("navigate", "Navigation"), ("files", "Files, pages and settings"),
            ("chat", "Chat"), ("projects", "Projects"), ("kb", "Knowledgebase"),
            ("settings", "Server settings"), ("session", "Session")]


@command("help", "help [command]", "This help", "session", aliases=("?", "man"),
         args="command")
async def cmd_help(sh: Shell, args):
    if args:
        name = ALIASES.get(args[0], args[0])
        c = COMMANDS.get(name)
        if not c:
            raise ShellError(f"no command {args[0]}")
        al = f"  (aliases: {', '.join(c.aliases)})" if c.aliases else ""
        sh.ui.print(Text.assemble((c.usage, "bold #7aa2ff"), al, "\n  ", c.help))
        return
    if not sh.navigation:
        sh.ui.print(Text.assemble(
            ("Move with the menus: ", "bold"), ("Tab", "bold #7aa2ff"),
            " switches window (tree, view, command line), ", ("arrows", "bold #7aa2ff"),
            " move, ", ("Enter", "bold #7aa2ff"), " opens, ", ("Backspace", "bold #7aa2ff"),
            " goes back. Commands act on where you are (paths are relative to it);\n",
            ("→", "bold #7aa2ff"), " accepts the suggested completion, ↑/↓ recall history."))
    else:
        sh.ui.print(Text.assemble(
        ("Ork as a filesystem. ", "bold"),
        "Start with ", ("ls", "bold #7aa2ff"), ", ", ("cd projects", "bold #7aa2ff"), ", ",
        ("cd <slug>", "bold #7aa2ff"), ". Inside a project: ", ("chat/ files/ settings/ kb/",
                                                               "bold"),
        ".\nTab completes commands and paths; a bare directory name works like cd."))
    for sec, title in SECTIONS:
        if sec == "navigate" and not sh.navigation:
            continue
        t = Table(box=None, show_header=False, padding=(0, 2), title=title, title_justify="left",
                  title_style="bold #f0b44c")
        t.add_column(style="#7aa2ff", no_wrap=True, min_width=34)
        t.add_column()
        for c in COMMANDS.values():
            if c.section == sec:
                t.add_row(c.usage, c.help)
        sh.ui.print(t)


# hooks the front-ends override
def _noop(*a, **k):
    pass


Shell.on_logout = _noop          # type: ignore[attr-defined]
Shell.on_new_session = _noop     # type: ignore[attr-defined]
Shell.on_servers = _noop         # type: ignore[attr-defined]
Shell.settings = None            # type: ignore[attr-defined]  (config.Settings, set by front-ends)
