"""The Textual app driven by Textual's pilot against the dev server."""

import pytest

from ork_cli.config import Profile, Settings
from ork_cli.tui.app import OrkApp
from ork_cli.tui.screens import ConfirmScreen, EditorScreen, FormScreen, ViewerScreen
from ork_cli.tui.views import HomeView, ProjectView

from .conftest import DEV_URL, needs_server

pytestmark = needs_server


@pytest.fixture
def app(api, tmp_path, monkeypatch):
    monkeypatch.setenv("ORK_CLI_CONFIG", str(tmp_path))
    s = Settings()
    prof = Profile(name="test", url=DEV_URL, username="dev")
    prof.save_session(api.token)
    s.save_profile(prof)
    return OrkApp(s, s.profile("test"))


async def run(app, pilot, line, wait=1.0):
    inp = app.query_one("#prompt-input")
    inp.focus()
    inp.value = line
    inp.cursor_position = len(line)
    await pilot.press("enter")
    await pilot.pause(wait)


def win(app):
    return app.window_of(app.focused)


async def test_tui_flows(app, project):
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause(1.5)
        assert isinstance(app.view, HomeView)
        # Tab cycles the windows: view → command line → tree → view
        assert win(app) == "view"
        await pilot.press("tab")
        assert win(app) == "prompt"
        await pilot.press("tab")
        assert win(app) == "sidebar"
        await pilot.press("tab")
        assert win(app) == "view"
        # completion as a suggestion, accepted with →
        inp = app.query_one("#prompt-input")
        inp.focus()
        await pilot.press("h", "e", "l")
        await pilot.pause(0.5)
        await pilot.press("right")
        assert inp.value == "help "
        inp.value = ""
        # no directory navigation by typing
        await run(app, pilot, "cd /projects")
        await run(app, pilot, "ls")
        assert app.shell.cwd == "/"
        # menus: arrows + Enter open the project
        table = app.view.query_one("NodeTable")
        table.focus()
        idx = list(table.nodes).index(f"/projects/{project}")
        for _ in range(idx):
            await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause(1.5)
        assert isinstance(app.view, ProjectView) and app.view.tab == "chat"
        assert win(app) == "view"
        # ↑ from the buttons reaches the tab bar, → switches to Files
        app.view.query_one("#chat-attach").focus()
        await pilot.press("right")
        assert app.focused.id == "chat-new"
        await pilot.press("up")
        assert app.focused.id == "proj-tabs"
        await pilot.press("right")
        await pilot.pause(1.0)
        assert app.shell.cwd == f"/projects/{project}/files"
        # file: create, view, edit, save (commands act on where you are)
        await run(app, pilot, "touch hello.py")
        await run(app, pilot, "open hello.py")
        assert isinstance(app.screen, ViewerScreen)
        await pilot.press("e")
        await pilot.pause(0.8)
        assert isinstance(app.screen, EditorScreen)
        app.screen.query_one("TextArea").text = "print('tui')\n"
        await pilot.press("ctrl+s")
        await pilot.pause(1.0)
        assert (await app.api.file_content(project, "hello.py"))["content"] == "print('tui')\n"
        # delete with confirmation dialog (answer no)
        await run(app, pilot, "rm hello.py")
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("n")
        await pilot.pause(0.5)
        assert any(f["name"] == "hello.py" for f in await app.api.files(project, "", ttl=0))
        # Tab back into the view lands in the files table; Esc goes to the command line
        await pilot.press("tab")
        assert win(app) == "sidebar"
        await pilot.press("tab")
        assert app.focused.__class__.__name__ == "NodeTable"
        await pilot.press("escape")
        assert app.focused.id == "prompt-input"
        # settings tab: ↓ moves between the fields, Save stores them
        app.view.query_one("#proj-tabs").focus()
        await pilot.press("right")
        await pilot.pause(1.0)
        assert app.shell.cwd == f"/projects/{project}/settings"
        app.view.query_one("#ps-name").focus()
        await pilot.press("down")
        assert app.focused.id == "ps-desc"
        app.view.query_one("#ps-desc").text = "set from the TUI"
        await pilot.click("#ps-save")
        await pilot.pause(1.0)
        assert (await app.api.project(project))["description"] == "set from the TUI"
        # Backspace leaves the project
        app.view.query_one("#ps-save").focus()
        await pilot.press("backspace")
        await pilot.pause(1.0)
        assert app.shell.cwd == "/projects"
        # entering a chat first explains how to come back (Ctrl-]); Esc cancels
        from ork_cli.tui.screens import ChatNoticeScreen
        await run(app, pilot, f"chat {project}")
        assert isinstance(app.screen, ChatNoticeScreen)
        assert "Ctrl + ]" in app.screen.body and project in app.screen.title_text
        await pilot.press("escape")
        await pilot.pause(0.5)
        assert not isinstance(app.screen, ChatNoticeScreen)
        assert not (await app.api.chat_info(project)).get("running")
        await run(app, pilot, "notice off", 0.3)
        assert app.settings.option("chat_notice") is False
        await run(app, pilot, "notice on", 0.3)
        assert app.settings.option("chat_notice") is True
        # key form: projects are a checklist (no typing), "All projects" first
        await run(app, pilot, "new key")
        assert isinstance(app.screen, FormScreen)
        sl = app.screen.query_one("#f-projects")
        assert sl.get_option_at_index(0).value == "*"
        assert project in [sl.get_option_at_index(i).value for i in range(sl.option_count)]
        await pilot.press("escape")
        await pilot.pause(0.3)
        # new-project form, cancelled
        await run(app, pilot, "new project")
        assert isinstance(app.screen, FormScreen)
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, FormScreen)


async def test_server_list(api, tmp_path, monkeypatch):
    from ork_cli.tui.screens import LoginScreen, ServersScreen
    monkeypatch.setenv("ORK_CLI_CONFIG", str(tmp_path))
    s = Settings()
    other = Profile(name="other", url="http://127.0.0.1:9", username="x")
    s.save_profile(other)
    prof = Profile(name="dev", url=DEV_URL, username="dev")
    prof.save_session(api.token)
    s.save_profile(prof)                      # last used → highlighted
    app = OrkApp(s, None)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.5)
        assert isinstance(app.screen, ServersScreen)
        await pilot.press("enter")
        await pilot.pause(1.5)
        assert app.connected and app.profile.name == "dev" and isinstance(app.view, HomeView)
        # back to the list from the command line, Esc returns to the server in use
        await run(app, pilot, "servers", 0.5)
        assert isinstance(app.screen, ServersScreen)
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert not isinstance(app.screen, ServersScreen) and app.ready
        # a server without a session asks for the login; Esc goes back to the list
        await run(app, pilot, "servers", 0.5)
        await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause(0.5)
        assert isinstance(app.screen, LoginScreen)
        assert app.screen.query_one("#login-name").value == "other"
        await pilot.press("escape")
        await pilot.pause(0.3)
        assert isinstance(app.screen, ServersScreen)
        # remove it
        await pilot.press("d")
        await pilot.pause(0.3)
        await pilot.press("y")
        await pilot.pause(0.3)
        assert [p.name for p in s.profiles()] == ["dev"]

