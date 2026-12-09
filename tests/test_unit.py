import pytest
from rich.console import Console

from ork_cli import logo
from ork_cli.api import normalize_url, q
from ork_cli.qr import qr_text
from ork_cli.shell import Shell, ShellError, flags
from ork_cli.vfs import VFS, is_binary, language_for, slugify, transcript_markdown


@pytest.mark.parametrize("path,cwd,expected", [
    ("", "/x", "/"), ("~", "/x", "/"), ("..", "/projects/a", "/projects"),
    ("files/../kb", "/projects/a", "/projects/a/kb"), ("/kb//ork/", "/", "/kb/ork"),
    ("~/settings", "/x", "/settings"), ("../..", "/a", "/"),
])
def test_normalize(path, cwd, expected):
    assert VFS.normalize(path, cwd) == expected


def test_flags():
    assert flags(["-la", "x", "--new"], "la") == ({"l", "a", "new"}, ["x"])
    with pytest.raises(ShellError):
        flags(["-z"], "l")


def test_split_chain():
    assert Shell._split_chain("cd a; ls 'x;y' ; pwd") == ["cd a", " ls 'x;y' ", " pwd"]


def test_helpers():
    assert slugify("Team B!") == "team-b"
    assert language_for("a/b.PY") == "python"
    assert is_binary("ab\x00c") and not is_binary("hello")
    assert normalize_url("ork.example.com/") == "https://ork.example.com"
    assert normalize_url("127.0.0.1:8888") == "http://127.0.0.1:8888"
    assert q("/a b/c.md") == "a%20b/c.md"
    md = transcript_markdown([{"role": "user", "text": "hi"}, {"role": "assistant",
                                                              "text": "hello"}])
    assert "**You**" in md and "**Agent**" in md


def test_logo_renders():
    c = Console(width=100, color_system=None, record=True)
    c.print(logo.banner())
    txt = c.export_text()
    assert "██████╗" in txt and "orchestrator" in txt
    assert len(txt.splitlines()) >= 8
    assert "ORK" in logo.mini().plain


def test_qr():
    t = qr_text("otpauth://totp/Ork:dev?secret=JBSWY3DPEHPK3PXP&issuer=Ork")
    lines = t.plain.splitlines()
    assert len(lines) > 10 and all(len(l) == len(lines[0]) for l in lines)


def test_parse_server_name():
    from ork_cli.__main__ import parse
    a = parse(["prod"])
    assert a.profile == "prod" and a.action is None
    a = parse(["chat", "myproj"])
    assert a.action == "chat" and a.rest == ["myproj"]
    assert parse(["profiles"]).action == "servers"


def test_split_projects():
    from ork_cli.vfs import assignment, split_projects
    assert split_projects("*") == ["*"]
    assert split_projects("b,a") == ["a", "b"]
    assert split_projects("web, api-server") == ["api-server", "web"]
    assert split_projects("tutti") == ["*"]
    assert split_projects("") == [] and split_projects(None) == []
    assert split_projects(["a", "*"]) == ["*"]
    assert assignment("")[0].startswith("no project")
    assert assignment("*")[0] == "all projects"


async def test_status_and_backup_in_user_mode():
    """What a server without root reports: run mode, the backup mount problem."""
    from ork_cli.shell import Shell
    from .conftest import CaptureUI

    class FakeApi:
        username = "dev"
        async def services(self):
            return {"host": {}, "services": [], "chats": []}
        async def system(self):
            return {"run": {"mode": "user", "service_user": "ork", "harness_user": "ork-harness"},
                    "version": "0.1.0", "hostname": "box"}
        async def info(self):
            return {"name": "ork", "version": "0.1.0", "api": 1, "web_ui": True}
        async def compat_warning(self):
            return ""
        async def backup(self):
            return {"config": {}, "status": {},
                    "mount_problem": "the share is not in /etc/fstab: sudo install.sh --backup-mount"}

    ui = CaptureUI()
    sh = Shell(FakeApi(), ui)
    await sh.run("status")
    out = ui.take()
    assert "ork (chats and apps as ork-harness), without root" in out
    assert "0.1.0 (API 1) on box" in out
    await sh.run("backup")
    assert "⚠ the share is not in /etc/fstab" in ui.take()


def test_selfupdate_tags_and_commands(monkeypatch):
    from ork_cli import selfupdate as su
    out = "a\trefs/tags/v0.1.0\nb\trefs/tags/v0.10.0\nc\trefs/tags/v0.2.0\nd\trefs/tags/nightly\n"
    assert su.parse_tags(out) == ["0.10.0", "0.2.0", "0.1.0"]
    assert su.newer("0.10.0", "0.9.9") and not su.newer("0.1.0", "0.1.0")
    monkeypatch.setattr(su, "install_method", lambda: ("pipx", ""))
    assert su.update_command("0.2.0", "https://x/r")[-3:] == ["install", "--force",
                                                             "git+https://x/r@v0.2.0"]
    monkeypatch.setattr(su, "install_method", lambda: ("uv", ""))
    assert su.update_command("0.2.0", "https://x/r")[-4:] == ["tool", "install", "--force",
                                                             "git+https://x/r@v0.2.0"]
    monkeypatch.setattr(su, "install_method", lambda: ("pip", ""))
    assert su.update_command("0.2.0", "https://x/r")[-2:] == ["--upgrade", "git+https://x/r@v0.2.0"]
    monkeypatch.setattr(su, "install_method", lambda: ("dev", "/src"))
    assert su.update_command("0.2.0") is None


def test_this_checkout_is_dev():
    from ork_cli import selfupdate as su
    assert su.install_method()[0] == "dev"


async def test_compat_warning():
    from ork_cli.api import Client, ApiError, SUPPORTED_API

    class C(Client):
        def __init__(self, answer):
            self.answer = answer
        async def get(self, path, **kw):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    assert await C({"api": SUPPORTED_API, "version": "0.1.0"}).compat_warning() == ""
    w = await C({"api": SUPPORTED_API + 1, "version": "9.0.0"}).compat_warning()
    assert "ork self-update" in w and "9.0.0" in w
    assert "older than 0.1.0" in await C(ApiError(404, "not found")).compat_warning()
    assert await C(ApiError(500, "boom")).compat_warning() == ""


def test_legacy_paths():
    from ork_cli.vfs import VFS
    assert VFS.normalize("/groups/x/context.md") == "/workspaces/x/context.md"
    assert VFS.normalize("/settings/keys") == "/vault"
    assert VFS.normalize("keys/A", "/settings") == "/vault/A"
    assert VFS.normalize("/settings/keystore") == "/settings/keystore"
    assert VFS.normalize("/groupsx") == "/groupsx"


async def test_wait_setup():
    from ork_cli import chat

    class Api:
        def __init__(self):
            self.answers = [{"setup": {"state": "running", "step": "copying"}},
                            {"setup": {"state": "running", "step": "copying"}},
                            {"setup": {"state": "running", "step": "installing harness"}},
                            {"setup": {"state": "done", "step": "ready"}}]
        async def remote(self, slug):
            return self.answers.pop(0)

    api = Api()
    assert await chat.setup_state(api, "p") == {"state": "running", "step": "copying"}
    steps = []
    await chat.wait_setup(api, "p", steps.append, poll=0)
    assert steps == ["copying", "installing harness"]

    class Local:
        async def remote(self, slug):
            raise RuntimeError("not a remote project")
    assert await chat.setup_state(Local(), "p") == {}


async def test_provisioning_screen():
    """The dialog shows the remote setup's step and closes with True when it ends; Esc = False."""
    from textual.app import App
    from ork_cli.tui.screens import ProvisioningScreen

    class Api:
        def __init__(self, n):
            self.n = n
        async def remote(self, slug):
            self.n -= 1
            return {"setup": {"state": "running" if self.n > 0 else "done", "step": "copying files"}}

    results = []

    class T(App):
        def __init__(self, api):
            super().__init__()
            self.api = api
        def on_mount(self):
            self.push_screen(ProvisioningScreen(self.api, "remote-p"), results.append)

    from ork_cli import chat
    real_wait = chat.wait_setup
    chat.wait_setup = lambda api, slug, report, poll=2.0: real_wait(api, slug, report, poll=0.05)
    try:
        app = T(Api(3))
        async with app.run_test() as pilot:
            for _ in range(40):
                await pilot.pause(0.05)
                if results:
                    break
        assert results == [True]
        results.clear()
        app = T(Api(10_000))
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            assert "copying files" in str(app.screen.query_one("#prov-step").render())
            await pilot.press("escape")
            await pilot.pause(0.1)
        assert results == [False]
    finally:
        chat.wait_setup = real_wait


async def test_terminal_token():
    """Ork >= 0.1.0 protects each chat's ttyd with a credential handed out at /token: without
    it ttyd closes the WebSocket at once (the attach bounced back to the TUI)."""
    import httpx

    from ork_cli.api import Client

    def handler(req):
        if req.url.path == "/terminal/demo/token":
            assert "ork_sess=s3" in req.headers.get("cookie", "")
            return httpx.Response(200, json={"token": "b3JrOnh5eg=="})
        return httpx.Response(404, json={"error": "not found"})

    c = Client("http://127.0.0.1:1", token="s3")
    c._http = httpx.AsyncClient(base_url=c.base_url, transport=httpx.MockTransport(handler))
    assert await c.terminal_token("demo") == "b3JrOnh5eg=="
    assert await c.terminal_token("other") == ""        # older Ork: no token, send ""
    await c.aclose()


def test_closed_why():
    from websockets.exceptions import ConnectionClosed
    from websockets.frames import Close

    from ork_cli.chat import _closed_why
    assert _closed_why(ConnectionClosed(Close(1000, ""), None)) == "the chat ended"
    assert _closed_why(ConnectionClosed(None, None)) == "the chat ended"
    assert "authentication failed" in _closed_why(ConnectionClosed(Close(1008, ""), None))
    assert "code 1011" in _closed_why(ConnectionClosed(Close(1011, "boom"), None))
