"""Main-area views. Moving around (Enter, Backspace, tabs) changes the location directly;
every other action a view offers is a shell command, echoed in the shell pane, so the menus
and the typed commands always do exactly the same thing."""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import (Button, ContentSwitcher, DataTable, Input, Label, Select, Static,
                             Switch, Tab, Tabs, TextArea)

from .. import logo
from ..api import ApiError
from ..vfs import Node, VfsError, fmt_time, human

if TYPE_CHECKING:
    from .app import OrkApp


def qp(path: str) -> str:
    return shlex.quote(path)


# key → (label, command template); {path} is the highlighted entry, {dir} the listed folder
ROW_ACTIONS: dict[str, list[tuple[str, str, str]]] = {
    "file": [("e", "edit", "edit {path}"), ("d", "download", "download {path}"),
             ("a", "ask in chat", "ask {path}"), ("y", "copy", "copy {path}")],
    "files": [("a", "ask in chat", "ask {path}")],
    "kbdoc": [("e", "edit", "edit {path}"), ("h", "history", "history {path}"),
              ("l", "links", "links {path}"), ("y", "copy", "copy {path}")],
    "service": [("s", "start", "start {path}"), ("S", "stop", "stop {path}"),
                ("r", "restart", "restart {path}"), ("l", "logs", "logs {path}")],
    "harness": [("i", "install", "install {path}"), ("u", "update", "update {path}"),
                ("U", "uninstall", "uninstall {path}"), ("l", "install log", "hlog {path}")],
    "key": [("e", "edit", "edit {path}"), ("v", "reveal+copy", "reveal {path}")],
    "prompt": [("e", "edit", "edit {path}"), ("R", "reset", "reset {path}")],
    "variable": [("e", "edit", "edit {path}")],
    "psetting": [("e", "edit", "edit {path}")],
    "groupcontext": [("e", "edit", "edit {path}")],
    "backupitem": [("e", "edit", "edit {path}")],
    "project": [("c", "chat", "chat {path}"), ("s", "star", "star {path}"),
                ("S", "unstar", "unstar {path}"), ("A", "archive", "archive {path}")],
    "projectlink": [("c", "chat", "chat {path}")],
    "runningchat": [("c", "attach", "open {path}")],
    "transcript": [("y", "copy", "copy {path}")],
    "kbaccessitem": [("w", "toggle ork/ writing", "edit {path}"),
                     ("R", "rotate token", "kbtoken {path} rotate")],
    "host": [("i", "info", "cat {path}")],
    "remotedir": [("i", "size", "cat {path}")],
}
DIR_ACTIONS: dict[str, list[tuple[str, str, str]]] = {
    "files": [("n", "new file", "touch {dir}/{ask:File name}"),
              ("N", "new folder", "mkdir {dir}/{ask:Folder name}"),
              ("u", "upload", "upload {ask:Local path to upload} -d {dir}")],
    "kbdir": [("n", "new page", "edit {dir}/{ask:Page name (e.g. notes.md)}")],
    "keys": [("n", "new key", "new key")],
    "hosts": [("n", "add host", "new host")],
    "groups": [("n", "new workspace", "mkdir {dir}/{ask:Workspace name}")],
    "group": [("n", "new project here", "new project")],
    "projects": [("n", "new project", "new project")],
    "variables": [("n", "new variable", "edit {dir}/{ask:Variable name (lowercase)}")],
    "snapshots": [],
    "host": [("N", "new folder", "mkdir {dir}/{ask:Folder name}")],
    "remotedir": [("N", "new folder", "mkdir {dir}/{ask:Folder name}")],
}


class FieldSelect(Select, inherit_bindings=False):
    """A Select that leaves ↑/↓ to move between fields (Enter/Space open it)."""
    BINDINGS = [Binding("enter,space", "show_overlay", show=False)]


class FormScroll(VerticalScroll, inherit_bindings=False):
    """A scrolling form: the arrows move between fields (focus scrolls), not the page."""
    can_focus = False


class FieldArea(TextArea):
    """A TextArea where ↑ on the first line / ↓ on the last moves to the next field."""

    def action_cursor_up(self, select: bool = False) -> None:
        if not select and self.cursor_location[0] == 0:
            self.app.move_focus("up")          # type: ignore[attr-defined]
        else:
            super().action_cursor_up(select)

    def action_cursor_down(self, select: bool = False) -> None:
        if not select and self.cursor_location[0] >= self.document.line_count - 1:
            self.app.move_focus("down")        # type: ignore[attr-defined]
        else:
            super().action_cursor_down(select)


class NodeTable(DataTable):
    """A directory listing; Enter opens, Delete removes, letters run the actions above."""

    class Opened(Message):
        def __init__(self, node: Node):
            super().__init__()
            self.node = node

    def __init__(self, mode: str = "generic", **kw):
        super().__init__(cursor_type="row", zebra_stripes=False, **kw)
        self.mode = mode
        self.nodes: dict[str, Node] = {}
        self.dir: Node | None = None

    def on_mount(self) -> None:
        if self.mode == "projects":
            self.add_columns("", "name", "project", "harness", "chat", "size", "modified")
        else:
            self.add_columns("name", "size", "modified", "description")

    async def show(self, dir_node: Node, nodes: list[Node] | None = None) -> None:
        if nodes is None:
            nodes = await dir_node.list()
        keep = self.highlighted_key()
        self.dir = dir_node
        self.clear()
        self.nodes = {}
        for n in nodes:
            key = n.path
            self.nodes[key] = n
            name = Text.assemble((n.icon + " ", "#8a92a3"),
                                 (n.name + ("/" if n.is_dir else ""), n.style or ""))
            if self.mode == "projects":
                m = n.meta
                chat = m.get("chat")
                chat_t = Text(chat.get("state") or "open", style="#58d68d") if chat \
                    else Text("—", style="#4a5060")
                self.add_row(Text("★", style="#f0b44c") if m.get("starred") else "",
                             Text(m.get("name") or n.name, style="bold"),
                             Text(n.name, style="#8a92a3"), m.get("harness", ""), chat_t,
                             Text(n.size(), style="#8a92a3"), Text(n.mtime(), style="#8a92a3"),
                             key=key)
            else:
                self.add_row(name, Text(n.size(), style="#8a92a3"),
                             Text(n.mtime(), style="#8a92a3"), Text(n.desc(), style="#c0c6d4"),
                             key=key)
        if keep in self.nodes:
            idx = list(self.nodes).index(keep)
            self.move_cursor(row=idx, animate=False)

    def action_cursor_up(self) -> None:
        if self.cursor_row <= 0:
            self.app.move_focus("up")          # type: ignore[attr-defined]
        else:
            super().action_cursor_up()

    def highlighted_key(self) -> str | None:
        if not self.row_count:
            return None
        try:
            return self.coordinate_to_cell_key(self.cursor_coordinate).row_key.value
        except Exception:      # noqa: BLE001
            return None

    def highlighted(self) -> Node | None:
        k = self.highlighted_key()
        return self.nodes.get(k) if k else None

    def actions(self) -> list[tuple[str, str, str]]:
        out = []
        n = self.highlighted()
        if n is not None:
            out += ROW_ACTIONS.get(n.kind, [])
            out.append(("del", "delete" if n.kind not in ("runningchat", "prompt",
                                                          "projectlink") else
                        {"runningchat": "close", "prompt": "reset",
                         "projectlink": "remove from workspace"}[n.kind], "rm {path}"))
        if self.dir is not None:
            out += DIR_ACTIONS.get(self.dir.kind, [])
        return out

    def hint(self) -> Text:
        t = Text()
        t.append("⏎", style="bold #7aa2ff")
        t.append(" open  ", style="#8a92a3")
        t.append("⌫", style="bold #7aa2ff")
        t.append(" back  ", style="#8a92a3")
        for key, label, _ in self.actions():
            t.append(key, style="bold #7aa2ff")
            t.append(f" {label}  ", style="#8a92a3")
        t.append("tab", style="bold #7aa2ff")
        t.append(" next window", style="#8a92a3")
        return t

    @on(DataTable.RowSelected)
    def _selected(self, ev: DataTable.RowSelected) -> None:
        ev.stop()
        n = self.nodes.get(ev.row_key.value)
        if n is not None:
            self.post_message(self.Opened(n))

    async def on_key(self, event) -> None:
        if event.key == "backspace":
            event.stop()
            self.app.action_go_up()            # type: ignore[attr-defined]
            return
        key = "del" if event.key == "delete" else event.character
        if not key:
            return
        for k, _label, tpl in self.actions():
            if k == key:
                event.stop()
                n = self.highlighted()
                self.app.run_template(tpl, n.path if n else "",
                                      self.dir.path if self.dir else "/")
                return


class ListingView(Vertical):
    """Generic directory view (title, table, key hints)."""

    def __init__(self, mode: str = "generic", **kw):
        super().__init__(**kw)
        self.mode = mode
        self.node: Node | None = None

    def compose(self) -> ComposeResult:
        yield Static("", classes="view-title")
        yield NodeTable(self.mode, classes="node-table")
        yield Static("", classes="hint")

    async def load(self, node: Node) -> None:
        self.node = node
        t = self.query_one(NodeTable)
        try:
            await t.show(node)
        except (VfsError, ApiError) as e:
            self.app.ui.error(str(e))
        desc = node.desc()
        self.query_one(".view-title", Static).update(
            Text.assemble((node.path, "bold #e6e8ee"), ("  " + desc if desc else "", "#8a92a3"),
                          (f"   {t.row_count} entries", "#4a5060")))
        self._hint()

    def _hint(self) -> None:
        self.query_one(".hint", Static).update(self.query_one(NodeTable).hint())

    @on(DataTable.RowHighlighted)
    def _hl(self) -> None:
        self._hint()

    def focus_main(self) -> None:
        self.query_one(NodeTable).focus()


class HomeView(Vertical):
    """/ : logo, server summary, projects."""

    def compose(self) -> ComposeResult:
        with Horizontal(id="home-top"):
            yield Static(logo.banner(), id="home-logo")
            yield Static("", id="home-stats")
        yield Static("", classes="view-title")
        yield NodeTable("projects", classes="node-table")
        yield Static("", classes="hint")

    async def load(self, node: Node) -> None:
        app: "OrkApp" = self.app      # type: ignore[assignment]
        api = app.api
        projects = await app.shell.vfs.resolve("/projects")
        nodes = await projects.list()
        nodes.sort(key=lambda n: (not n.meta.get("starred"), not n.meta.get("chat"),
                                  -(n.meta.get("mtime") or 0)))
        t = self.query_one(NodeTable)
        await t.show(projects, nodes)
        self.query_one(".view-title", Static).update(Text.assemble(
            ("Projects", "bold #e6e8ee"),
            ("  ★ first, then running chats, then recent   ·   ⏎ open", "#4a5060")))
        self.query_one(".hint", Static).update(t.hint())
        try:
            svc = await api.services()
            h = svc.get("host", {})
            used = h.get("mem_total", 0) - h.get("mem_available", 0)
            all_p = await api.projects()
            archived = sum(1 for p in all_p if p.get("archived"))
            s = Text()
            s.append(f"{api.username}", style="bold #58d68d")
            s.append(f" @ {api.base_url}\n\n", style="#8a92a3")
            rows = [("projects", f"{len(all_p) - archived} active, {archived} archived"),
                    ("chats", f"{len(svc.get('chats', []))} running"),
                    ("memory", f"{human(used)} / {human(h.get('mem_total'))}"),
                    ("disk free", f"{human(h.get('disk_free'))} / {human(h.get('disk_total'))}"),
                    ("load", " ".join(h.get("load", [])) + f"  ({h.get('cpus')} cpus)")]
            act = [x for x in svc.get("services", []) if x.get("kind") == "app"]
            if act:
                up = sum(1 for x in act if x.get("active") == "active")
                rows.append(("apps", f"{up}/{len(act)} running"))
            for k, v in rows:
                s.append(f"{k:<10}", style="#8a92a3")
                s.append(f"{v}\n", style="#e6e8ee")
            s.append("\nhelp", style="bold #7aa2ff")
            s.append(" commands  ", style="#8a92a3")
            s.append("tab", style="bold #7aa2ff")
            s.append(" next window  ", style="#8a92a3")
            s.append("↑↓←→", style="bold #7aa2ff")
            s.append(" move", style="#8a92a3")
            self.query_one("#home-stats", Static).update(s)
        except ApiError:
            pass

    @on(DataTable.RowHighlighted)
    def _hl(self) -> None:
        self.query_one(".hint", Static).update(self.query_one(NodeTable).hint())

    def focus_main(self) -> None:
        self.query_one(NodeTable).focus()


# ---------------------------------------------------------------------------- project page


TABS = ["chat", "files", "settings", "kb"]
TAB_LABELS = {"chat": "✦ Chat", "files": "▸ Files", "settings": "⚙ Settings", "kb": "≡ KB"}


class ProjectView(Vertical):
    """A project page: header + Chat / Files / Settings / KB, kept in sync with the cwd."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.slug = ""
        self.base = ""
        self.tab = "chat"
        self.meta: dict = {}
        self._syncing = False

    def compose(self) -> ComposeResult:
        yield Static("", id="proj-head")
        yield Tabs(*[Tab(TAB_LABELS[t], id=f"tab-{t}") for t in TABS], id="proj-tabs")
        with ContentSwitcher(initial="pane-chat", id="proj-panes"):
            with Vertical(id="pane-chat"):
                yield Static("", id="chat-status")
                with Horizontal(id="chat-buttons"):
                    yield Button("⏎ Attach", variant="primary", id="chat-attach")
                    yield Button("New chat", id="chat-new")
                    yield Button("Close chat", variant="error", id="chat-close")
                    yield Button("Copy last reply", id="chat-copy")
                yield Static("[b]Conversations[/]  [#8a92a3]←→ buttons · ↓ list · ⏎ read · y copy[/]",
                             classes="sub-title")
                yield NodeTable(classes="node-table", id="chat-table")
            with Vertical(id="pane-files"):
                yield Static("", classes="crumb", id="files-crumb")
                yield NodeTable(classes="node-table", id="files-table")
                yield Static("", classes="hint", id="files-hint")
            with FormScroll(id="pane-settings"):
                yield Label("Name", classes="form-label")
                yield Input(id="ps-name", compact=True)
                yield Label("Description (shown on the home card)", classes="form-label")
                yield FieldArea(id="ps-desc", soft_wrap=True, classes="form-multi",
                                compact=True)
                yield Label("Workspace", classes="form-label")
                yield FieldSelect([("(none)", "")], id="ps-group", allow_blank=False,
                                  value="", compact=True)
                with Horizontal(classes="switch-row"):
                    yield Switch(id="ps-starred")
                    yield Label("Favourite (★)")
                    yield Button("Save", variant="primary", id="ps-save")
                yield Static("", id="ps-harness", classes="info-box")
                with Horizontal(classes="switch-row danger-row"):
                    yield Button("Archive", id="ps-archive")
                    yield Button("Delete project…", variant="error", id="ps-delete")
            with Vertical(id="pane-kb"):
                yield Static("", classes="crumb", id="kb-crumb")
                yield NodeTable(classes="node-table", id="kb-table")
                yield Static("", classes="hint", id="kb-hint")

    # --- loading
    async def load(self, node: Node) -> None:
        app: "OrkApp" = self.app      # type: ignore[assignment]
        parts = node.path.strip("/").split("/")
        self.slug = parts[1]
        self.base = f"/{parts[0]}/{parts[1]}"
        tab = parts[2] if len(parts) > 2 and parts[2] in TABS else "chat"
        try:
            self.meta = await app.api.project(self.slug)
        except ApiError as e:
            app.ui.error(str(e))
            return
        self._head()
        self.tab = tab
        self._syncing = True
        self.query_one(Tabs).active = f"tab-{tab}"
        self._syncing = False
        self.query_one(ContentSwitcher).current = f"pane-{tab}"
        if tab == "chat":
            await self._load_chat(node if node.kind == "chat" else None)
        elif tab == "files":
            await self._load_listing(node, "files")
        elif tab == "settings":
            await self._load_settings()
        else:
            await self._load_listing(node, "kb")

    def _head(self) -> None:
        m = self.meta
        t = Text()
        if m.get("starred"):
            t.append("★ ", style="#f0b44c")
        t.append(m.get("name") or self.slug, style="bold #e6e8ee")
        t.append(f"  {self.base}", style="#8a92a3")
        if m.get("archived"):
            t.append("  [archived]", style="#f0b44c")
        t.append(f"\n{m.get('description') or ''}", style="#c0c6d4")
        bits = [f"harness {m.get('harness')}"]
        if m.get("host"):
            bits.append(f"host {m['host'].get('name')}")
        bits.append(f"{m.get('file_count', 0)} files, {m.get('total_size_human', '')}")
        t.append("\n" + "  ·  ".join(bits), style="#8a92a3")
        self.query_one("#proj-head", Static).update(t)

    async def _load_chat(self, node: Node | None) -> None:
        app: "OrkApp" = self.app      # type: ignore[assignment]
        info = await app.api.chat_info(self.slug)
        h = info.get("harness") or {}
        t = Text()
        if info.get("running"):
            c = info.get("chat") or {}
            act = (await app.api.chats()).get(self.slug) or {}
            t.append("● running", style="bold #58d68d")
            t.append(f"  {act.get('state') or ''}  idle {int(c.get('idle', 0))}s  "
                     f"{c.get('attached', 0)} viewer(s)", style="#8a92a3")
        else:
            t.append("○ not running", style="bold #8a92a3")
            t.append("  attaching starts it (resuming the last conversation)", style="#4a5060")
        t.append(f"\n{h.get('label', '?')}", style="#e6e8ee")
        if info.get("session_size"):
            t.append(f"  ·  session {human(info['session_size'])}", style="#8a92a3")
        if info.get("host"):
            t.append(f"  ·  remote {info['host']}", style="#f0b44c")
        t.append("\nThe chat is persistent and shared with the browser: Ctrl-] detaches, "
                 "the agent keeps working.", style="#4a5060")
        self.query_one("#chat-status", Static).update(t)
        self.query_one("#chat-close", Button).disabled = not info.get("running")
        chat_dir = node or await app.shell.vfs.resolve(self.base + "/chat")
        await self.query_one("#chat-table", NodeTable).show(chat_dir)

    async def _load_listing(self, node: Node, which: str) -> None:
        if node.kind not in ("files", "kbdir"):
            node = await self.app.shell.vfs.resolve(f"{self.base}/{which}")  # type: ignore
        table = self.query_one(f"#{which}-table", NodeTable)
        try:
            await table.show(node)
        except (VfsError, ApiError) as e:
            self.app.ui.error(str(e))       # type: ignore[attr-defined]
        rel = node.path[len(self.base) + 1:]
        crumb = Text()
        acc = self.base
        for i, part in enumerate(rel.split("/")):
            acc += "/" + part
            crumb.append(("/" if i else "") + part, style="bold #7aa2ff" if i == 0 else "#e6e8ee")
        crumb.append(f"   {table.row_count} entries", style="#4a5060")
        self.query_one(f"#{which}-crumb", Static).update(crumb)
        self.query_one(f"#{which}-hint", Static).update(table.hint())

    async def _load_settings(self) -> None:
        app: "OrkApp" = self.app      # type: ignore[assignment]
        m = self.meta
        self.query_one("#ps-name", Input).value = m.get("name", "")
        self.query_one("#ps-desc", TextArea).text = m.get("description", "")
        groups = await app.api.groups()
        sel = self.query_one("#ps-group", Select)
        sel.set_options([("(none)", "")] + [(f"{g.get('icon') or ''} {g['name']}".strip(),
                                             g["id"]) for g in groups])
        sel.value = m.get("group_id") or ""
        self.query_one("#ps-starred", Switch).value = bool(m.get("starred"))
        self.query_one("#ps-archive", Button).label = \
            "Unarchive" if m.get("archived") else "Archive"
        hc = m.get("harness_config") or "{}"
        host = m.get("host")
        info = Text()
        info.append("Harness  ", style="#8a92a3")
        info.append(f"{m.get('harness')}  {hc if hc != '{}' else ''}\n")
        info.append("Runs on  ", style="#8a92a3")
        info.append(f"{host.get('name')} {m.get('remote_dir') or ''}" if host
                    else "this server")
        info.append("\nFolder   ", style="#8a92a3")
        info.append(m.get("path", ""))
        info.append("\nCreated  ", style="#8a92a3")
        info.append(fmt_time(m.get("created_at")))
        self.query_one("#ps-harness", Static).update(info)

    async def refresh_light(self) -> None:
        if self.tab == "chat" and self.slug:
            try:
                await self._load_chat(None)
            except (ApiError, VfsError):
                pass

    # --- interaction
    @on(Tabs.TabActivated, "#proj-tabs")
    def _tab(self, ev: Tabs.TabActivated) -> None:
        if self._syncing or not self.slug:
            return
        tab = ev.tab.id.removeprefix("tab-")
        if tab != self.tab:
            self.app.navigate(self.base + "/" + tab)   # type: ignore[attr-defined]

    @on(DataTable.RowHighlighted)
    def _hl(self, ev: DataTable.RowHighlighted) -> None:
        for which in ("files", "kb"):
            if ev.data_table.id == f"{which}-table":
                self.query_one(f"#{which}-hint", Static).update(
                    self.query_one(f"#{which}-table", NodeTable).hint())

    @on(Button.Pressed)
    def _button(self, ev: Button.Pressed) -> None:
        app = self.app
        b = ev.button.id
        cmds = {"chat-attach": f"chat {self.slug}", "chat-new": f"newchat {self.slug}",
                "chat-close": f"close {self.slug}", "chat-copy": f"copy last {self.slug}",
                "ps-archive": f"{'unarchive' if self.meta.get('archived') else 'archive'} "
                              f"{self.slug}",
                "ps-delete": f"rm {qp(self.base)}"}
        if b in cmds:
            app.run_command(cmds[b])    # type: ignore[attr-defined]
        elif b == "ps-save":
            self._save_settings()

    @work(group="shell")
    async def _save_settings(self) -> None:
        app: "OrkApp" = self.app      # type: ignore[assignment]
        m = self.meta
        name = self.query_one("#ps-name", Input).value.strip()
        desc = self.query_one("#ps-desc", TextArea).text.strip()
        gid = self.query_one("#ps-group", Select).value or None
        star = self.query_one("#ps-starred", Switch).value
        try:
            fields = {}
            if name and name != m.get("name"):
                fields["name"] = name
            if desc != (m.get("description") or ""):
                fields["description"] = desc
            if star != bool(m.get("starred")):
                fields["starred"] = star
            if fields:
                await app.api.update_project(self.slug, **fields)
            if (gid or None) != (m.get("group_id") or None):
                await app.api.set_project_group(self.slug, gid)
            app.ui.ok(f"{self.slug}: settings saved" if fields or gid != m.get("group_id")
                      else "nothing changed")
            app.api.invalidate()
            self.meta = await app.api.project(self.slug)
            self._head()
        except ApiError as e:
            app.ui.error(str(e))

    def focus_main(self) -> None:
        target = {"chat": "#chat-attach", "files": "#files-table", "settings": "#ps-name",
                  "kb": "#kb-table"}[self.tab]
        self.query_one(target).focus()


class TextView(VerticalScroll):
    """A non-directory node used as cwd fallback (shouldn't happen) or info pages."""

    async def load(self, node: Node) -> None:
        await self.remove_children()
        try:
            c = await node.read()
            await self.mount(Static(c.text, markup=False))
        except (VfsError, ApiError) as e:
            await self.mount(Static(str(e)))

    def focus_main(self) -> None:
        self.focus()


def view_class_for(node: Node) -> type[Widget]:
    if node.path == "/":
        return HomeView
    if node.project_slug():
        return ProjectView
    return ListingView
