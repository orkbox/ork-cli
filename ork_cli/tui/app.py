"""The Textual application."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
from typing import Any

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.theme import Theme
from textual.widget import Widget
from textual.widgets import Footer, Input, Label, RichLog, Static, Tree

from .. import chat, logo
from ..api import ApiError, AuthRequired, Client, NeedCode, normalize_url
from ..config import Profile, Settings
from ..shell import Shell, ShellError
from ..ui_base import UI, Field
from ..vfs import Content, Node, VfsError
from .screens import (AskScreen, ChatNoticeScreen, ConfirmScreen, EditorScreen, FormScreen,
                      ProvisioningScreen,
                      LoginScreen, ServersScreen, ViewerScreen)
from .views import HomeView, NodeTable, ProjectView, view_class_for

ORK_THEME = Theme(
    name="ork", primary="#5b8cff", secondary="#7aa2ff", accent="#7aa2ff",
    foreground="#e6e8ee", background="#0f1115", surface="#171a21", panel="#1f232c",
    success="#58d68d", warning="#f0b44c", error="#ef5b6b", dark=True,
    variables={"border": "#2a2f3a", "footer-key-foreground": "#7aa2ff",
               "input-selection-background": "#5b8cff 35%"},
)


# ---------------------------------------------------------------------------- UI bridge


class TuiUI(UI):
    interactive = True

    def __init__(self, app: "OrkApp"):
        self.app = app

    def print(self, renderable: Any = "") -> None:
        self.app.log_write(renderable)

    def error(self, message: str) -> None:
        self.app.log_write(Text.assemble(("✗ ", "bold #ef5b6b"), (message, "#ef5b6b")))
        self.app.bell()

    def ok(self, message: str) -> None:
        self.app.log_write(Text.assemble(("✓ ", "#58d68d"), message))

    async def confirm(self, question: str) -> bool:
        return bool(await self.app.push_screen_wait(ConfirmScreen(question)))

    async def ask(self, label: str, password: bool = False, default: str = "") -> str | None:
        return await self.app.push_screen_wait(AskScreen(label, password, default))

    async def edit(self, content: Content, node: Node) -> str | None:
        return await self.app.push_screen_wait(EditorScreen(content, node.path))

    async def form(self, title: str, fields: list[Field]) -> dict | None:
        return await self.app.push_screen_wait(FormScreen(title, fields))

    async def view(self, content: Content, node: Node) -> None:
        res = await self.app.push_screen_wait(ViewerScreen(content, node.path))
        if res == "edit":
            await self.app.shell.run(f"edit {shlex.quote(node.path)}")

    async def attach_chat(self, slug: str, new: bool = False) -> None:
        api = self.app.api
        settings = self.app.settings
        if settings.option("chat_notice", True):
            try:
                harness = ((await api.chat_info(slug)).get("harness") or {}).get("label", "")
            except ApiError:
                harness = ""
            res = await self.app.push_screen_wait(ChatNoticeScreen(*chat.notice(slug, harness)))
            if res is None:
                self.app.log_write(Text(f"chat {slug}: not entered", style="#8a92a3"))
                return
            if res == "open-quiet":
                settings.set_option("chat_notice", False)
                self.app.log_write(Text("the notice before a chat is off (`notice on` brings "
                                        "it back); Ctrl-] still leaves the chat",
                                        style="#8a92a3"))
        if await chat.setup_state(api, slug):
            ok = await self.app.push_screen_wait(ProvisioningScreen(api, slug))
            if not ok:
                self.app.log_write(Text(f"chat {slug}: not entered (still being set up)",
                                        style="#8a92a3"))
                return
        await api.start_terminal(slug, new=new)
        auth = await api.terminal_token(slug)
        try:
            # blocking on purpose: nothing of the TUI may draw while the chat owns the terminal
            with self.app.suspend():
                why = chat.attach(api.ws_url(slug), api.token, slug, auth_token=auth)
        except chat.ChatError as e:
            self.error(str(e))
            return
        except Exception as e:     # noqa: BLE001 - e.g. suspend not supported
            self.error(f"cannot attach here: {e}  (try `ork chat {slug}`)")
            return
        self.app.log_write(Text(f"chat {slug}: {why}", style="#8a92a3"))

    def cwd_changed(self, cwd: str, node: Node) -> None:
        self.app.pending_node = node

    def refresh_view(self) -> None:
        self.app.pending_reload = True

    def clear(self) -> None:
        self.app.query_one("#shell-log", RichLog).clear()

    def copy(self, text: str) -> None:
        self.app.copy_to_clipboard(text)

    def quit(self) -> None:
        self.app.exit()


# ---------------------------------------------------------------------------- widgets


class ShellSuggester(Suggester):
    """Completion as ghost text: → (or End) accepts it."""

    def __init__(self, app: "OrkApp"):
        super().__init__(use_cache=False, case_sensitive=True)
        self.ork = app

    async def get_suggestion(self, value: str) -> str | None:
        if not value.strip() or not self.ork.ready:
            return None
        try:
            opts = await self.ork.shell.complete(value)
        except Exception:      # noqa: BLE001
            return None
        m = re.search(r"(\S*)$", value)
        word = m.group(1) if m else ""
        head = value[:len(value) - len(word)]
        if len(opts) == 1:
            new = opts[0] + ("" if opts[0].endswith("/") else " ")
        else:
            new = os.path.commonprefix(opts)
        if len(new) <= len(word) or not (head + new).startswith(value):
            return None
        return head + new


class PromptInput(Input):
    BINDINGS = [
        Binding("up", "history(-1)", show=False),
        Binding("down", "history(1)", show=False),
        Binding("pageup", "scroll_log(-1)", show=False),
        Binding("pagedown", "scroll_log(1)", show=False),
        Binding("ctrl+l", "app.clear_log", show=False),
    ]

    def __init__(self, history: list[str], **kw):
        super().__init__(**kw)
        self.history = history
        self.hpos = len(history)
        self.draft = ""

    def action_history(self, step: int) -> None:
        if not self.history:
            return
        if self.hpos == len(self.history):
            self.draft = self.value
        self.hpos = max(0, min(len(self.history), self.hpos + step))
        self.value = self.history[self.hpos] if self.hpos < len(self.history) else self.draft
        self.cursor_position = len(self.value)

    def action_scroll_log(self, step: int) -> None:
        log = self.app.query_one("#shell-log", RichLog)
        if step < 0:
            log.scroll_page_up()
        else:
            log.scroll_page_down()


class HeaderBar(Static):
    def show(self, api: Client | None, cwd: str, chats: int | None = None,
             profile: str = "") -> None:
        t = logo.mini()
        if api:
            t.append("  ")
            t.append(api.username or "?", style="bold #58d68d")
            t.append("@", style="#8a92a3")
            host = re.sub(r"^https?://", "", api.base_url)
            t.append(host, style="#c0c6d4")
        t.append("  ")
        parts = [p for p in cwd.split("/") if p]
        t.append("/", style="bold #7aa2ff")
        for i, p in enumerate(parts):
            t.append(p, style="bold #e6e8ee" if i == len(parts) - 1 else "#7aa2ff")
            if i < len(parts) - 1:
                t.append("/", style="#7aa2ff")
        if chats is not None:
            t.append(f"   ✦ {chats} chat{'s' if chats != 1 else ''} running",
                     style="#58d68d" if chats else "#4a5060")
        self.update(t)


class NavTree(Tree):
    """The VFS as a lazy tree (Ctrl-B toggles it)."""

    BINDINGS = [Binding("left", "collapse_or_parent", show=False),
                Binding("right", "expand_node", show=False)]

    def __init__(self, **kw):
        super().__init__(logo.mini(), data=None, **kw)
        self.auto_expand = False
        self.show_root = True

    def action_collapse_or_parent(self) -> None:
        n = self.cursor_node
        if n is None:
            return
        if n.is_expanded and n.children:
            n.collapse()
        elif n.parent is not None:
            self.move_cursor(n.parent)

    def action_expand_node(self) -> None:
        n = self.cursor_node
        if n is not None and n.allow_expand:
            if not n.is_expanded:
                n.expand()
            elif n.children:
                self.move_cursor(n.children[0])

    async def populate(self, tnode, vnode: Node) -> None:
        try:
            kids = await vnode.list()
        except (VfsError, ApiError) as e:
            tnode.add_leaf(Text(str(e), style="#ef5b6b"))
            return
        tnode.remove_children()
        for k in kids[:300]:
            label = Text.assemble((k.icon + " ", "#8a92a3"),
                                  (k.name, k.style or ""))
            if k.is_dir and k.target() == k.path:
                tnode.add(label, data=k, allow_expand=True)
            else:
                tnode.add_leaf(label, data=k)


# ---------------------------------------------------------------------------- app


class OrkApp(App):
    TITLE = "ork"
    CSS_PATH = "ork.tcss"
    BINDINGS = [
        Binding("tab", "focus_next", "Next window"),
        Binding("escape", "focus_shell", "Command line", show=False),
        Binding("up", "move('up')", show=False),
        Binding("down", "move('down')", show=False),
        Binding("left", "move('left')", show=False),
        Binding("right", "move('right')", show=False),
        Binding("backspace", "go_up", "Back"),
        Binding("ctrl+b", "toggle_tree", "Tree"),
        Binding("f2", "toggle_shell_size", "Shell size"),
        Binding("f5", "refresh", "Refresh"),
        Binding("ctrl+g", "go_home", "Home", show=False),
        Binding("f1", "help", "Help"),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, settings: Settings, profile: Profile | None = None):
        """`profile` None: start on the server list."""
        super().__init__()
        self.settings = settings
        self.start_profile = profile
        self.ui = TuiUI(self)
        self._bind(profile or settings.profile())
        self.connected = False
        self.lock = asyncio.Lock()
        self.pending_node: Node | None = None
        self.pending_reload = False
        self.view: Widget | None = None
        self.history: list[str] = self._load_history()
        self._ticks = 0
        self.ready = False
        self._view_focus: Widget | None = None

    # --- layout
    def compose(self) -> ComposeResult:
        yield HeaderBar(id="header")
        with Horizontal(id="body"):
            yield NavTree(id="sidebar")
            yield Vertical(id="view")
        with Vertical(id="shell"):
            yield RichLog(id="shell-log", wrap=True, markup=True, highlight=False,
                          max_lines=5000, min_width=40)
            with Horizontal(id="prompt-row"):
                yield Label("", id="prompt")
                yield PromptInput(self.history, id="prompt-input",
                                  suggester=ShellSuggester(self),
                                  placeholder="type a command (help) · Tab: next window")
        yield Footer()

    def _bind(self, prof: Profile, client: Client | None = None) -> None:
        """Point the app at a server: its client and a fresh shell."""
        self.profile = prof
        self.api = client or Client(prof.url or "http://127.0.0.1", prof.load_session())
        self.shell = Shell(self.api, self.ui, navigation=False)
        self.shell.on_logout = self._on_logout
        self.shell.on_new_session = lambda: self.profile.save_session(self.api.token)
        self.shell.on_servers = self.show_servers
        self.shell.settings = self.settings

    async def on_mount(self) -> None:
        self.register_theme(ORK_THEME)
        self.theme = "ork"
        if self.size.width < 110:
            self.query_one("#sidebar").display = False
        self._compact(self.size.width, self.size.height)
        self.set_interval(5, self._poll)
        if self.start_profile is None:
            self.push_screen(ServersScreen(self.settings))
        else:
            self.connect_profile(self.start_profile)

    # --- servers
    def show_servers(self) -> None:
        self.ready = False
        self.push_screen(ServersScreen(self.settings, self.profile.name))

    def servers_back(self) -> None:
        """Esc on the server list: back to the server in use, or quit."""
        if self.connected:
            while len(self.screen_stack) > 1:
                self.pop_screen()
            self.ready = True
        else:
            self.exit()

    @work(exclusive=True, group="login")
    async def connect_profile(self, prof: Profile) -> None:
        if not prof.url:
            self.push_screen(LoginScreen(name=prof.name, username=prof.username))
            return
        client = Client(prof.url, prof.load_session())
        error = ""
        if client.token:
            try:
                await client.me()
                await self._switch(prof, client)
                return
            except AuthRequired:
                prof.clear_session()
                error = "session expired: log in again"
            except ApiError as e:
                error = str(e)
        await client.aclose()
        self.push_screen(LoginScreen(prof.url, prof.username, error, name=prof.name))

    async def _switch(self, prof: Profile, client: Client) -> None:
        old = self.api
        if old is not client:
            await old.aclose()
        self._bind(prof, client)
        self.settings.save_profile(prof)
        while len(self.screen_stack) > 1:
            self.pop_screen()
        self.connected = True
        await self._start()

    def _compact(self, width: int, height: int) -> None:
        base = self.screen_stack[0] if self.screen_stack else self.screen
        base.set_class(height < 32, "short")
        base.set_class(width < 100, "narrow")

    def on_resize(self, event) -> None:
        self._compact(event.size.width, event.size.height)

    # --- login
    def do_login(self, name: str, url: str, user: str, pw: str, code: str) -> None:
        self._login(name, url, user, pw, code)

    @work(exclusive=True, group="login")
    async def _login(self, name: str, url: str, user: str, pw: str, code: str) -> None:
        from urllib.parse import urlparse
        screen = self.screen
        url = normalize_url(url)
        client = Client(url)
        try:
            await client.login(user, pw, code)
            await client.me()
        except (NeedCode, ApiError) as e:
            await client.aclose()
            if isinstance(screen, LoginScreen):
                if isinstance(e, NeedCode):
                    screen.ask_code(str(e))
                else:
                    screen.show_error(str(e))
            return
        name = name or urlparse(url).hostname or "default"
        prof = self.settings.profile(name)
        prof.url, prof.username = url, user
        prof.save_session(client.token)
        await self._switch(prof, client)

    async def _start(self) -> None:
        self.ready = True
        self.log_write(Text.assemble(
            ("● ", "#58d68d"), ("connected to ", "#8a92a3"), (self.profile.name, "bold"),
            (f"  {self.api.base_url}  ", "#8a92a3"), ("(servers: switch server)", "#4a5060")))
        self.log_write(Text.assemble(
            ("Welcome. ", "bold"), ("Tab", "bold #7aa2ff"), " switches window, ",
            ("arrows", "bold #7aa2ff"), " move, ", ("Enter", "bold #7aa2ff"), " opens, ",
            ("Backspace", "bold #7aa2ff"), " goes back. Type ", ("help", "bold #7aa2ff"),
            " for the commands."))
        await self.shell.set_cwd(self.shell.vfs.root)
        await self.sync_view()
        tree = self.query_one(NavTree)
        tree.root.data = self.shell.vfs.root
        await tree.populate(tree.root, self.shell.vfs.root)
        tree.root.expand()
        self.view.focus_main()          # type: ignore[union-attr]
        self.run_worker(self._update_notice(), group="selfupdate", exclusive=True)
        self.run_worker(self._server_check(), group="servercheck", exclusive=True)
        await self._poll()

    async def _update_notice(self) -> None:
        from .. import selfupdate
        msg = await asyncio.to_thread(selfupdate.notice)
        if msg:
            self.log_write(Text("↑ " + msg, style="#f0b44c"))
            self.notify(msg, title="ork-cli update", timeout=10)

    async def _server_check(self) -> None:
        """The server's version, and a warning when this ork-cli does not speak its API."""
        api = self.api
        try:
            info = await api.info() or {}
        except ApiError:
            info = {}
        if info.get("version"):
            self.log_write(Text(f"  Ork {info['version']} (API {info.get('api', '?')})"
                                + ("" if info.get("web_ui", True) else ", no web UI"),
                                style="#4a5060"))
        msg = await api.compat_warning()
        if msg:
            self.log_write(Text("⚠ " + msg, style="#f0b44c"))
            self.notify(msg, title="server version", severity="warning", timeout=12)

    def _on_logout(self) -> None:
        self.profile.clear_session()
        self.ready = False
        self.connected = False
        self.push_screen(ServersScreen(self.settings, self.profile.name))

    # --- shell
    def log_write(self, renderable: Any) -> None:
        try:
            log = self.query_one("#shell-log", RichLog)
            w = log.scrollable_content_region.width
            log.write(renderable, width=w - 1 if w > 20 else None, expand=False)
        except Exception:     # noqa: BLE001 - before compose / after exit
            pass

    def _update_prompt(self) -> None:
        t = Text()
        t.append(self.api.username or "?", style="bold #58d68d")
        t.append(" ❯ ", style="bold #7aa2ff")
        self.query_one("#prompt", Label).update(t)
        self.query_one(HeaderBar).show(self.api, self.shell.cwd, self._chats, self.profile.name)

    _chats: int | None = None

    @on(Input.Submitted, "#prompt-input")
    def _submitted(self, ev: Input.Submitted) -> None:
        line = ev.value
        inp = self.query_one("#prompt-input", PromptInput)
        inp.value = ""
        if line.strip() and (not self.history or self.history[-1] != line):
            self.history.append(line)
            self._save_history(line)
        inp.hpos = len(self.history)
        self.run_command(line)

    def run_command(self, line: str, echo: bool = True) -> None:
        if not self.ready:
            return
        self.run_worker(self._exec(line, echo), group="shell")

    def run_template(self, tpl: str, path: str, dir_path: str) -> None:
        self.run_worker(self._template(tpl, path, dir_path), group="shell")

    async def _template(self, tpl: str, path: str, dir_path: str) -> None:
        line = tpl.replace("{path}", shlex.quote(path)).replace("{dir}", shlex.quote(dir_path))
        for m in re.finditer(r"\{ask:([^}]*)\}", tpl):
            ans = await self.push_screen_wait(AskScreen(m.group(1)))
            if not ans:
                return
            line = line.replace(m.group(0), shlex.quote(ans), 1)
        # "{dir}/name" may have become "'/a b'/name": shlex handles adjacent quoted parts
        await self._exec(line, True)

    async def _exec(self, line: str, echo: bool = True) -> None:
        async with self.lock:
            if echo and line.strip():
                self.log_write(Text.assemble(
                    (self.shell.cwd, "#4a5060"), (" ❯ ", "#7aa2ff"), (line, "bold")))
            try:
                keep = await self.shell.run(line)
            except AuthRequired:
                self.ui.error("session expired: log in again")
                self._on_logout()
                return
            except Exception as e:     # noqa: BLE001 - keep the shell alive
                self.ui.error(f"{type(e).__name__}: {e}")
                keep = True
            await self.sync_view()
            if not keep and self.ready and line.strip().split()[0] not in ("logout",):
                self.exit()

    def navigate(self, target: "Node | str") -> None:
        """Go to a place from the menus (what `cd` used to do), without echoing a command."""
        if self.ready:
            self.run_worker(self._navigate(target), group="shell")

    async def _navigate(self, target: "Node | str") -> None:
        async with self.lock:
            try:
                node = target if isinstance(target, Node) else \
                    await self.shell.vfs.resolve(target, self.shell.cwd)
                await self.shell.set_cwd(node)
            except AuthRequired:
                self.ui.error("session expired: log in again")
                self._on_logout()
                return
            except (ApiError, VfsError, ShellError) as e:
                self.ui.error(str(e))
            await self.sync_view()

    def up_target(self) -> str | None:
        """Where Backspace goes: the parent, skipping a project's own tab folders."""
        cwd = self.shell.cwd
        if cwd == "/":
            return None
        parts = cwd.strip("/").split("/")
        if parts[0] in ("projects", "archive") and len(parts) in (2, 3):
            return "/" + parts[0]
        return "/" + "/".join(parts[:-1])

    def window_of(self, w: Widget | None) -> str | None:
        while w is not None:
            if w.id in ("sidebar", "view", "prompt-row"):
                return {"prompt-row": "prompt"}.get(w.id, w.id)
            w = w.parent          # type: ignore[assignment]
        return None

    async def sync_view(self) -> None:
        node, reload_ = self.pending_node, self.pending_reload
        self.pending_node, self.pending_reload = None, False
        self._update_prompt()
        if node is None and not reload_:
            return
        node = node or self.shell.node
        container = self.query_one("#view", Vertical)
        cls = view_class_for(node)
        in_view = self.focused is None or self.window_of(self.focused) == "view"
        try:
            if not isinstance(self.view, cls):
                await container.remove_children()
                self.view = cls(classes="main-view")
                await container.mount(self.view)
            await self.view.load(node)        # type: ignore[attr-defined]
        except AuthRequired:
            raise
        except (ApiError, VfsError) as e:
            self.ui.error(str(e))
        if self.view is not None and len(self.screen_stack) == 1 and (
                self.focused is None or (in_view and self.window_of(self.focused) != "view")):
            self.view.focus_main()          # type: ignore[attr-defined]

    # --- polling
    async def _poll(self) -> None:
        if not self.ready or self.lock.locked() or len(self.screen_stack) > 1:
            return
        self._ticks += 1
        try:
            chats = await self.api.chats()
            self._chats = len(chats)
            self.query_one(HeaderBar).show(self.api, self.shell.cwd, self._chats,
                                           self.profile.name)
            if self.lock.locked():
                return
            if isinstance(self.view, ProjectView):
                await self.view.refresh_light()
            elif isinstance(self.view, HomeView) and self._ticks % 4 == 0:
                self.api.invalidate()
                await self.view.load(self.shell.node)
        except AuthRequired:
            self._on_logout()
        except (ApiError, VfsError):
            pass

    # --- events from views
    @on(NodeTable.Opened)
    def _opened(self, ev: NodeTable.Opened) -> None:
        n = ev.node
        if n.is_dir and n.kind != "runningchat":
            self.navigate(n)
        else:
            self.run_command(f"open {shlex.quote(n.path)}")

    @on(Tree.NodeSelected, "#sidebar")
    def _tree_selected(self, ev: Tree.NodeSelected) -> None:
        n = ev.node.data
        if n is None:
            self.navigate("/")
        elif n.is_dir:
            self.navigate(n.target())
        else:
            self.run_command(f"open {shlex.quote(n.path)}")

    @on(Tree.NodeExpanded, "#sidebar")
    async def _tree_expand(self, ev: Tree.NodeExpanded) -> None:
        n = ev.node.data
        if n is not None and not ev.node.children:
            await self.query_one(NavTree).populate(ev.node, n)

    # --- actions
    def _main_screen(self) -> bool:
        return self.ready and len(self.screen_stack) == 1 \
            and not isinstance(self.screen, (LoginScreen, ModalScreen))

    def focus_window(self, win: str) -> None:
        if win == "sidebar":
            self.query_one(NavTree).focus()
        elif win == "prompt":
            self.query_one("#prompt-input").focus()
        elif self.view is not None:
            w = self._view_focus
            if w is not None and w.is_attached and w.display and w.focusable \
                    and self.window_of(w) == "view" and w.region.area:
                w.focus()
            else:
                self.view.focus_main()      # type: ignore[attr-defined]

    def _cycle(self, step: int) -> None:
        wins = ["view", "prompt"]
        if self.query_one("#sidebar").display:
            wins.insert(0, "sidebar")
        cur = self.window_of(self.focused)
        if cur == "view":
            self._view_focus = self.focused
        i = wins.index(cur) if cur in wins else -1
        self.focus_window(wins[(i + step) % len(wins)])

    def action_focus_next(self) -> None:
        if self._main_screen():
            self._cycle(1)
        else:
            self.screen.focus_next()

    def action_focus_previous(self) -> None:
        if self._main_screen():
            self._cycle(-1)
        else:
            self.screen.focus_previous()

    def action_move(self, direction: str) -> None:
        """Arrow keys the focused widget doesn't use: move to the nearest widget that way."""
        self.move_focus(direction)

    def move_focus(self, direction: str) -> bool:
        cur = self.focused
        if cur is None:
            return False
        win = self.window_of(cur) if self._main_screen() else None
        if self._main_screen() and win != "view":
            return False
        chain = [w for w in self.screen.focus_chain
                 if w is not cur and (win is None or self.window_of(w) == win)]
        r = cur.region
        best, score = None, None
        for w in chain:
            c = w.region
            if not c.area:
                continue
            if direction in ("up", "down"):
                gap = (c.y - r.bottom) if direction == "down" else (r.y - c.bottom)
                if gap < 0:
                    continue
                sc = (gap, abs(c.x - r.x))
            else:
                if c.y >= r.bottom or c.bottom <= r.y:
                    continue
                gap = (c.x - r.right) if direction == "right" else (r.x - c.right)
                if gap < 0:
                    continue
                sc = (gap, abs(c.y - r.y))
            if score is None or sc < score:
                best, score = w, sc
        if best is None and direction in ("up", "down") and cur in self.screen.focus_chain:
            # off-screen neighbours (scrolled forms): fall back to focus order
            full = [w for w in self.screen.focus_chain
                    if w is cur or win is None or self.window_of(w) == win]
            i = full.index(cur) + (1 if direction == "down" else -1)
            if 0 <= i < len(full):
                best = full[i]
        if best is None:
            return False
        best.focus()
        return True

    def action_go_up(self) -> None:
        if not self._main_screen() or self.window_of(self.focused) == "prompt":
            return
        target = self.up_target()
        if target:
            self.navigate(target)

    def action_focus_shell(self) -> None:
        if isinstance(self.screen, (LoginScreen,)):
            return
        self.query_one("#prompt-input").focus()

    def action_toggle_tree(self) -> None:
        t = self.query_one("#sidebar")
        t.display = not t.display

    def action_toggle_shell_size(self) -> None:
        sh = self.query_one("#shell")
        sh.toggle_class("tall")

    def action_clear_log(self) -> None:
        self.query_one("#shell-log", RichLog).clear()

    def action_refresh(self) -> None:
        self.run_command("refresh", echo=False)

    def action_go_home(self) -> None:
        self.navigate("/")

    def action_help(self) -> None:
        self.query_one("#shell").add_class("tall")
        self.run_command("help")

    # --- history
    def _load_history(self) -> list[str]:
        try:
            return self.settings.history_file().read_text().splitlines()[-1000:]
        except OSError:
            return []

    def _save_history(self, line: str) -> None:
        try:
            f = self.settings.history_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            with open(f, "a") as fh:
                fh.write(line.replace("\n", " ") + "\n")
        except OSError:
            pass

    async def on_unmount(self) -> None:
        await self.api.aclose()


def run_tui(args, settings: Settings) -> int:
    from ..__main__ import resolve_profile
    # a server named on the command line goes straight there; otherwise the server list
    prof = resolve_profile(args, settings) if (args.profile or args.server) else None
    app = OrkApp(settings, prof)
    app.run()
    return 0
