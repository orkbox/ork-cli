"""Modal screens: login, viewer, editor, form, confirm, ask."""

from __future__ import annotations

from rich.syntax import Syntax
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (Button, Footer, Input, Label, MarkdownViewer, Select,
                             SelectionList, Static, Switch, TextArea)
from textual.widgets.selection_list import Selection

from .. import logo
from ..ui_base import Field
from ..vfs import Content


# ---------------------------------------------------------------------------- login


class LoginScreen(Screen):
    """Server, name, username, password, then the authenticator code if Ork asks for one."""

    BINDINGS = [Binding("escape", "back", "Back")]

    def __init__(self, url: str = "", username: str = "", error: str = "", name: str = ""):
        super().__init__()
        self.url, self.username, self.error, self.prof_name = url, username, error, name
        self.need_code = False

    def action_back(self) -> None:
        if len(self.app.screen_stack) > 2 and isinstance(self.app.screen_stack[-2],
                                                         ServersScreen):
            self.app.pop_screen()
        else:
            self.app.exit()

    def compose(self) -> ComposeResult:
        with Vertical(id="login-box"):
            yield Static(logo.banner(), id="login-logo")
            yield Label("Server")
            yield Input(self.url, placeholder="https://ork.example.com", id="login-url")
            yield Label("Name in the server list")
            yield Input(self.prof_name, placeholder="(default: the server's host name)",
                        id="login-name")
            yield Label("Username")
            yield Input(self.username or "admin", id="login-user")
            yield Label("Password")
            yield Input(password=True, id="login-pw")
            yield Label("Authenticator code", id="login-code-label", classes="hidden")
            yield Input(placeholder="123456 or a recovery code", id="login-code",
                        classes="hidden")
            yield Static(self.error, id="login-error")
            yield Button("Log in", variant="primary", id="login-go")
        yield Footer()

    def on_mount(self) -> None:
        target = "#login-pw" if self.url else "#login-url"
        self.query_one(target, Input).focus()

    @on(Input.Submitted)
    def _submitted(self, ev: Input.Submitted) -> None:
        order = ["login-url", "login-name", "login-user", "login-pw"] + (
            ["login-code"] if self.need_code else [])
        i = order.index(ev.input.id) if ev.input.id in order else len(order) - 1
        if i < len(order) - 1 and (order[i + 1] == "login-name"
                                   or not self.query_one(f"#{order[i + 1]}", Input).value):
            self.query_one(f"#{order[i + 1]}", Input).focus()
        else:
            self._go()

    @on(Button.Pressed, "#login-go")
    def _go(self) -> None:
        vals = {k: self.query_one(f"#login-{k}", Input).value.strip()
                for k in ("url", "name", "user", "code")}
        vals["pw"] = self.query_one("#login-pw", Input).value
        if not vals["url"] or not vals["user"] or not vals["pw"]:
            self.show_error("server, username and password are needed")
            return
        self.query_one("#login-go", Button).disabled = True
        self.app.do_login(vals["name"], vals["url"], vals["user"], vals["pw"], vals["code"])

    def show_error(self, msg: str) -> None:
        self.query_one("#login-error", Static).update(f"[#ef5b6b]{msg}[/]")
        self.query_one("#login-go", Button).disabled = False

    def ask_code(self, msg: str) -> None:
        self.need_code = True
        for w in ("#login-code-label", "#login-code"):
            self.query_one(w).remove_class("hidden")
        self.show_error(msg)
        self.query_one("#login-code", Input).value = ""
        self.query_one("#login-code", Input).focus()


# ---------------------------------------------------------------------------- servers


class ServersScreen(Screen):
    """The saved servers: Enter connects, n adds one, d removes one."""

    BINDINGS = [Binding("n", "add", "Add server"), Binding("d,delete", "delete", "Remove"),
                Binding("escape,q", "back", "Back / quit")]

    def __init__(self, settings, current: str | None = None):
        super().__init__()
        self.settings, self.current = settings, current

    def compose(self) -> ComposeResult:
        from textual.widgets import DataTable
        with Vertical(id="servers-box"):
            yield Static(logo.banner(), id="servers-logo")
            yield Static("[b]Choose a server[/]   [#8a92a3]↑↓ move · ⏎ connect · "
                         "n add · d remove · q quit[/]", id="servers-title")
            yield DataTable(cursor_type="row", id="servers-table")
            yield Static("", id="servers-empty")
        yield Footer()

    def on_mount(self) -> None:
        from textual.widgets import DataTable
        t = self.query_one(DataTable)
        t.add_columns("name", "server", "user", "")
        self.fill()
        t.focus()
        if not self.settings.profiles():
            self.action_add()

    def fill(self) -> None:
        from rich.text import Text
        from textual.widgets import DataTable
        t = self.query_one(DataTable)
        t.clear()
        profs = self.settings.profiles()
        cur = self.current or self.settings.data.get("default")
        for p in profs:
            t.add_row(Text(p.name, style="bold"), Text(p.url, style="#c0c6d4"), p.username,
                      Text("● logged in", style="#58d68d") if p.load_session()
                      else Text("○ login needed", style="#8a92a3"), key=p.name)
        names = [p.name for p in profs]
        if cur in names:
            t.move_cursor(row=names.index(cur), animate=False)
        self.query_one("#servers-empty", Static).update(
            "" if profs else "[#8a92a3]No server yet: press [b]n[/b] to add one.[/]")

    def _selected_name(self) -> str | None:
        from textual.widgets import DataTable
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value

    def on_data_table_row_selected(self, ev) -> None:
        ev.stop()
        self.app.connect_profile(self.settings.profile(ev.row_key.value))

    def action_add(self) -> None:
        self.app.push_screen(LoginScreen())

    def action_delete(self) -> None:
        name = self._selected_name()
        if not name:
            return

        def done(yes: bool | None) -> None:
            if yes:
                self.settings.delete_profile(name)
                self.fill()
        self.app.push_screen(ConfirmScreen(f"Remove the server {name!r} from the list "
                                           "(and forget its login)?"), done)

    def action_back(self) -> None:
        self.app.servers_back()


# ---------------------------------------------------------------------------- viewer


class ViewerScreen(Screen):
    BINDINGS = [
        Binding("escape,q", "close", "Close"),
        Binding("e", "edit", "Edit"),
        Binding("c", "copy", "Copy all"),
    ]

    def __init__(self, content: Content, path: str = ""):
        super().__init__()
        self.content, self.path = content, path

    def compose(self) -> ComposeResult:
        c = self.content
        yield Static(f"[b]{c.title or self.path}[/]  [#8a92a3]{self.path}[/]", id="viewer-title")
        if c.language == "markdown":
            yield MarkdownViewer(c.text, show_table_of_contents=len(c.text) > 3000,
                                 id="viewer-md")
        else:
            body = (Syntax(c.text, c.language, theme="monokai", line_numbers=True,
                           word_wrap=False, background_color="default")
                    if c.language else c.text)
            with VerticalScroll(id="viewer-scroll"):
                yield Static(body, id="viewer-text", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#viewer-md, #viewer-scroll").focus()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "edit" and not self.content.editable:
            return None          # hides the binding from the footer
        return True

    def action_close(self) -> None:
        self.dismiss(None)

    def action_edit(self) -> None:
        if self.content.editable:
            self.dismiss("edit")

    def action_copy(self) -> None:
        self.app.copy_to_clipboard(self.content.text)
        self.notify("copied to the clipboard")


# ---------------------------------------------------------------------------- editor


class EditorScreen(Screen):
    BINDINGS = [
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("escape", "cancel", "Close", priority=True),
    ]

    def __init__(self, content: Content, path: str):
        super().__init__()
        self.content, self.path = content, path

    def compose(self) -> ComposeResult:
        c = self.content
        yield Static(f"[b]editing[/] {c.title or self.path}  [#8a92a3]{self.path}  ·  "
                     f"Ctrl-S save · Esc close[/]", id="editor-title")
        lang = c.language
        ta = TextArea.code_editor(c.text, language=None, soft_wrap=lang == "markdown",
                                  id="editor-area")
        try:
            if lang and lang in ta.available_languages:
                ta.language = lang
        except Exception:      # noqa: BLE001 - highlighting is optional
            pass
        ta.theme = "monokai"
        yield ta
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(TextArea).focus()

    def action_save(self) -> None:
        self.dismiss(self.query_one(TextArea).text)

    def action_cancel(self) -> None:
        text = self.query_one(TextArea).text
        if text == self.content.text:
            self.dismiss(None)
            return

        def done(ok):
            if ok == "save":
                self.dismiss(text)
            elif ok == "discard":
                self.dismiss(None)
        self.app.push_screen(ChoiceScreen("Unsaved changes", [("save", "Save"),
                                                              ("discard", "Discard"),
                                                              ("back", "Keep editing")]), done)


# ---------------------------------------------------------------------------- small modals


class ChatNoticeScreen(ModalScreen[str | None]):
    """Before the terminal goes to the chat: how to come back. "open", "open-quiet" or None."""

    BINDINGS = [Binding("escape", "cancel", "Cancel"),
                Binding("enter", "open", "Enter the chat", priority=True)]

    def __init__(self, title: str, body: str):
        super().__init__()
        self.title_text, self.body = title, body

    def compose(self) -> ComposeResult:
        from rich.text import Text
        with Vertical(classes="dialog chat-notice"):
            yield Static(Text(self.title_text, style="bold #e6e8ee"), classes="dialog-q")
            body = Text(self.body, style="#c0c6d4")
            body.highlight_regex(r"Ctrl \+ \]", "bold reverse #7aa2ff")
            yield Static(body, classes="dialog-q")
            with Horizontal(classes="switch-row"):
                yield Switch(id="notice-quiet")
                yield Label("Don't show this again")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Enter the chat  ⏎", variant="primary", id="notice-open")
                yield Button("Cancel  Esc", id="notice-cancel")

    def on_mount(self) -> None:
        self.query_one("#notice-open", Button).focus()

    def action_open(self) -> None:
        if isinstance(self.focused, Switch):
            self.focused.toggle()
            return
        if isinstance(self.focused, Button) and self.focused.id == "notice-cancel":
            self.dismiss(None)
            return
        self.dismiss("open-quiet" if self.query_one("#notice-quiet", Switch).value else "open")

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "notice-open":
            self.action_open()
        else:
            self.dismiss(None)


class ProvisioningScreen(ModalScreen[bool]):
    """A remote project is still being set up on its host: shows the current step and closes
    with True when the setup ends (then the chat opens), False on Esc."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, api, slug: str):
        super().__init__()
        self.api, self.slug = api, slug

    def compose(self) -> ComposeResult:
        from rich.text import Text
        with Vertical(classes="dialog chat-notice"):
            yield Static(Text(f"Provisioning {self.slug}…", style="bold #e6e8ee"), classes="dialog-q")
            yield Static(Text("Ork is setting the project up on its host (folder, harness, first "
                              "copy). The chat opens by itself when it is ready.",
                              style="#c0c6d4"), classes="dialog-q")
            yield Static("", id="prov-step", classes="dialog-q")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel  Esc", id="prov-cancel")

    def on_mount(self) -> None:
        self.query_one("#prov-cancel", Button).focus()
        self.run_worker(self._wait(), exclusive=True)

    async def _wait(self) -> None:
        from rich.text import Text
        from .. import chat
        step = self.query_one("#prov-step", Static)
        await chat.wait_setup(self.api, self.slug,
                              lambda s: step.update(Text(f"⟳ {s}", style="#f0b44c")))
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(False)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape,n", "no", "No"), Binding("y", "yes", "Yes")]

    def __init__(self, question: str):
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.question, classes="dialog-q")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Yes", variant="error", id="yes")
                yield Button("No", variant="primary", id="no")

    def on_mount(self) -> None:
        self.query_one("#no", Button).focus()

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(ev.button.id == "yes")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class ChoiceScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "back", "Back")]

    def __init__(self, question: str, choices: list[tuple[str, str]]):
        super().__init__()
        self.question, self.choices = question, choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.question, classes="dialog-q")
            with Horizontal(classes="dialog-buttons"):
                for i, (k, label) in enumerate(self.choices):
                    yield Button(label, id=f"c-{k}", variant="primary" if i == 0 else "default")

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(ev.button.id[2:])

    def action_back(self) -> None:
        self.dismiss(self.choices[-1][0])


class AskScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, label: str, password: bool = False, default: str = ""):
        super().__init__()
        self.label, self.password, self.default = label, password, default

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.label, classes="dialog-q")
            yield Input(self.default, password=self.password, id="ask-input")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    @on(Input.Submitted)
    def _ok(self, ev: Input.Submitted) -> None:
        self.dismiss(ev.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class FormScreen(ModalScreen[dict | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel"),
                Binding("ctrl+s", "submit", "Save", priority=True)]

    def __init__(self, title: str, fields: list[Field]):
        super().__init__()
        self.title_text, self.fields = title, fields

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog form"):
            yield Static(f"[b]{self.title_text}[/]  [#8a92a3]Ctrl-S save · Esc cancel[/]",
                         classes="dialog-q")
            with VerticalScroll(classes="form-body"):
                for f in self.fields:
                    yield Label(f.label + (" *" if f.required else ""), classes="form-label")
                    if f.help:
                        yield Static(f.help, classes="form-help")
                    wid = f"f-{f.name}"
                    if f.kind == "choice":
                        opts = [(label, v) for v, label in f.choices]
                        values = [v for v, _ in f.choices]
                        yield Select(opts, value=f.value if f.value in values else Select.NULL,
                                     allow_blank=False, id=wid)
                    elif f.kind == "multi":
                        cur = set(f.value or [])
                        yield SelectionList[str](
                            *[Selection(label, v, v in cur) for v, label in f.choices],
                            id=wid, classes="form-choices")
                    elif f.kind == "bool":
                        yield Switch(value=bool(f.value), id=wid)
                    elif f.kind == "multiline":
                        yield TextArea(str(f.value or ""), id=wid, classes="form-multi",
                                       soft_wrap=True)
                    else:
                        yield Input(str(f.value or ""), password=f.kind == "password", id=wid)
            yield Static("", id="form-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="form-save")
                yield Button("Cancel", id="form-cancel")

    def on_mount(self) -> None:
        first = self.query(".form-body > Input, .form-body > Select, .form-body > TextArea")
        if first:
            first.first().focus()

    def values(self) -> dict:
        out = {}
        for f in self.fields:
            w = self.query_one(f"#f-{f.name}")
            if isinstance(w, SelectionList):
                out[f.name] = list(w.selected)
            elif isinstance(w, Select):
                v = w.value
                out[f.name] = "" if v is Select.NULL else v
            elif isinstance(w, Switch):
                out[f.name] = w.value
            elif isinstance(w, TextArea):
                out[f.name] = w.text
            else:
                out[f.name] = w.value
        return out

    def action_submit(self) -> None:
        vals = self.values()
        missing = [f.label for f in self.fields if f.required and not str(vals[f.name]).strip()]
        if missing:
            self.query_one("#form-error", Static).update(
                f"[#ef5b6b]required: {', '.join(missing)}[/]")
            return
        self.dismiss(vals)

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#form-save")
    def _save(self) -> None:
        self.action_submit()

    @on(Button.Pressed, "#form-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)
