"""Integration tests run against the dev Ork instance (scripts/devserver.sh start)."""

import os
import uuid

import httpx
import pytest
import pytest_asyncio
from rich.console import Console

from ork_cli.api import Client
from ork_cli.shell import Shell
from ork_cli.ui_base import UI

DEV_URL = os.environ.get("ORK_CLI_TEST_URL", "http://127.0.0.1:19810")
DEV_USER = os.environ.get("ORK_CLI_TEST_USER", "dev")
DEV_PW = os.environ.get("ORK_CLI_TEST_PASSWORD", "devpassword123")


def dev_up() -> bool:
    try:
        return httpx.get(DEV_URL + "/", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


needs_server = pytest.mark.skipif(not dev_up(), reason="dev Ork not running "
                                  "(scripts/devserver.sh start)")


class CaptureUI(UI):
    """Records output; answers prompts from queues."""
    interactive = True

    def __init__(self):
        self.out: list[str] = []
        self.confirms: list[bool] = []
        self.asks: list[str | None] = []
        self.edits: list[str | None] = []
        self.forms: list[dict | None] = []
        self.viewed = []
        self.attached = []
        self.cwd = "/"
        self.console = Console(width=200, color_system=None, record=True)

    def print(self, renderable=""):
        with self.console.capture() as cap:
            self.console.print(renderable)
        self.out.append(cap.get())

    def text(self) -> str:
        return "".join(self.out)

    def take(self) -> str:
        t = self.text()
        self.out.clear()
        return t

    async def confirm(self, q):
        return self.confirms.pop(0) if self.confirms else False

    async def ask(self, label, password=False, default=""):
        return self.asks.pop(0) if self.asks else None

    async def edit(self, content, node):
        return self.edits.pop(0) if self.edits else None

    async def form(self, title, fields):
        return self.forms.pop(0) if self.forms else None

    async def view(self, content, node):
        self.viewed.append((content, node.path))

    async def attach_chat(self, slug, new=False):
        self.attached.append((slug, new))

    def cwd_changed(self, cwd, node):
        self.cwd = cwd


@pytest_asyncio.fixture
async def api():
    c = Client(DEV_URL)
    await c.login(DEV_USER, DEV_PW)
    yield c
    await c.aclose()


@pytest_asyncio.fixture
async def sh(api):
    ui = CaptureUI()
    return Shell(api, ui)


@pytest_asyncio.fixture
async def project(api):
    """A throwaway project, deleted afterwards."""
    name = "t-" + uuid.uuid4().hex[:8]
    p = await api.create_project(name=name, description="pytest project")
    yield p["id"]
    try:
        await api.delete_project(p["id"])
    except Exception:
        pass
