import json



from .conftest import needs_server

pytestmark = needs_server


async def test_root_and_projects(sh, project):
    await sh.run("ls")
    out = sh.ui.take()
    for d in ("projects/", "archive/", "workspaces/", "chats/", "kb/", "vault/", "settings/"):
        assert d in out
    await sh.run("ls -l /projects")
    assert project in sh.ui.take()


async def test_cd_into_project_and_tabs(sh, project):
    await sh.run(f"cd {project}")          # bare slug from anywhere
    assert sh.cwd == f"/projects/{project}"
    await sh.run("ls")
    out = sh.ui.take()
    assert all(x in out for x in ("chat/", "files/", "settings/", "kb/"))
    await sh.run("cd files; pwd")
    assert sh.ui.take().strip().endswith(f"/projects/{project}/files")
    await sh.run("cd -")
    assert sh.cwd == f"/projects/{project}"
    await sh.run("settings")               # autocd
    assert sh.cwd.endswith("/settings")


async def test_files_roundtrip(sh, project, tmp_path):
    await sh.run(f"cd /projects/{project}/files; mkdir docs; touch docs/a.md")
    await sh.run("write docs/a.md hello world")
    await sh.run("cat docs/a.md")
    assert "hello world" in sh.ui.take()
    sh.ui.edits.append("edited\n")
    await sh.run("edit docs/a.md")
    assert "saved docs/a.md" in sh.ui.take()
    await sh.run("cat docs/a.md")
    assert "edited" in sh.ui.take()
    # upload / download
    f = tmp_path / "up.txt"
    f.write_text("uploaded content")
    await sh.run(f"upload {f} -d docs")
    await sh.run(f"download docs/up.txt {tmp_path / 'down.txt'}")
    assert (tmp_path / "down.txt").read_text() == "uploaded content"
    # cp into another folder, mv, rm (confirmed)
    await sh.run("mkdir other; cp docs/a.md other; mv docs/up.txt other")
    await sh.run("ls other")
    out = sh.ui.take()
    assert "a.md" in out and "up.txt" in out
    sh.ui.confirms.append(True)
    await sh.run("rm other/a.md")
    assert "deleted other/a.md" in sh.ui.take()
    await sh.run("ls other")
    assert "a.md" not in sh.ui.take()
    # new file through edit of a missing path
    sh.ui.edits.append("print(1)\n")
    await sh.run("edit new.py")
    await sh.run("cat new.py")
    assert "print(1)" in sh.ui.take()


async def test_rm_refused_without_confirmation(sh, project):
    await sh.run(f"cd /projects/{project}/files; touch keep.txt")
    sh.ui.confirms.append(False)
    await sh.run("rm keep.txt")
    assert "cancelled" in sh.ui.take()
    await sh.run("ls")
    assert "keep.txt" in sh.ui.take()


async def test_project_settings(sh, api, project):
    await sh.run(f"cd /projects/{project}")
    await sh.run("set description from the shell")
    await sh.run("star")
    p = await api.project(project)
    assert p["description"] == "from the shell" and p["starred"]
    await sh.run("cat settings/starred")
    assert "yes" in sh.ui.take()
    await sh.run("archive")
    assert sh.cwd.startswith(f"/archive/{project}") or sh.cwd == "/projects"
    await sh.run(f"unarchive /archive/{project}")
    assert not (await api.project(project))["archived"]


async def test_groups(sh, api, project):
    await sh.run("mkdir /workspaces/pytest-group")
    await sh.run(f"group pytest-group /projects/{project}")
    await sh.run("ls /workspaces/pytest-group")
    assert project in sh.ui.take()
    sh.ui.edits.append("# conventions\n")
    await sh.run("edit /groups/pytest-group/context.md")
    await sh.run("cat /groups/pytest-group/context.md")
    assert "conventions" in sh.ui.take()
    await sh.run("cd /groups/pytest-group/" + project)   # link → canonical path
    assert sh.cwd == f"/projects/{project}"
    sh.ui.confirms.append(True)
    await sh.run("rm /groups/pytest-group")
    assert all(g["name"] != "pytest-group" for g in await api.groups())


async def test_kb(sh, api, project):
    sh.ui.edits.append("# Notes\n\nSee [[ork/ork-guide]].\n")
    await sh.run(f"edit /projects/{project}/kb/notes.md")
    assert "created" in sh.ui.take()
    await sh.run(f"cat /kb/projects/{project}/notes.md")
    assert "ork-guide" in sh.ui.take()
    await sh.run(f"links /kb/projects/{project}/notes.md")
    assert "ork/ork-guide.md" in sh.ui.take()
    await sh.run(f"history /kb/projects/{project}/notes.md")
    assert "Create" in sh.ui.take()
    await sh.run(f"mv /kb/projects/{project}/notes.md /kb/projects/{project}/moved.md")
    await sh.run(f"ls /projects/{project}/kb")
    assert "moved.md" in sh.ui.take()
    await sh.run("search guide")
    assert "/kb/ork/ork-guide.md" in sh.ui.take()
    sh.ui.confirms.append(True)
    await sh.run(f"rm /kb/projects/{project}/moved.md")
    assert "deleted" in sh.ui.take()


async def test_settings_tree(sh, api):
    for d in ("services", "harnesses", "hosts", "keys", "backup", "prompts", "variables",
              "kb-access", "security"):
        await sh.run(f"ls /settings/{d}")
        assert "✗" not in sh.ui.take(), d
    await sh.run("cat /settings/prompts/shared")
    assert "shared context" in sh.ui.take().lower()
    await sh.run("cat /settings/backup/config")
    assert json.loads(sh.ui.take())["keep_daily"] >= 0


async def test_keys(sh, api, project):
    key = {"name": "PYTEST_KEY", "label": "t", "provider": "p", "value": "secret-value-123",
           "notes": ""}
    # a typo in the projects is refused before anything is saved
    sh.ui.forms.append({**key, "projects": ["no-such-project"]})
    await sh.run("new key")
    assert "no such project: no-such-project" in sh.ui.take()
    assert all(s["name"] != "PYTEST_KEY" for s in await api.secrets())
    # no project: only after confirming (declined here)
    sh.ui.forms.append({**key, "projects": []})
    sh.ui.confirms.append(False)
    await sh.run("new key")
    assert "nothing saved" in sh.ui.take()
    # assigned to one project: sent as a list, stored canonical, shown in the listing
    sh.ui.forms.append({**key, "projects": [project]})
    await sh.run("new key")
    meta = next(s for s in await api.secrets() if s["name"] == "PYTEST_KEY")
    assert meta["projects"] == project
    await sh.run("ls -l /vault")
    out = sh.ui.take()
    assert "PYTEST_KEY" in out and project in out and "recent-use" in out
    # edit: the form starts from the current assignment; "*" = every project
    sh.ui.forms.append({**key, "value": "", "projects": ["*", project]})
    await sh.run("edit /vault/PYTEST_KEY")
    meta = next(s for s in await api.secrets() if s["name"] == "PYTEST_KEY")
    assert meta["projects"] == "*"
    await sh.run("cat /settings/keys/PYTEST_KEY")
    assert "all projects" in sh.ui.take()
    await sh.run("reveal PYTEST_KEY")
    assert "secret-value-123" in sh.ui.take()
    await sh.run("cat /vault/recent-use")
    log = sh.ui.take()              # may be empty on a test server, but must not fail
    assert "project" in log and "✗" not in log
    sh.ui.confirms.append(True)
    await sh.run("rm /vault/PYTEST_KEY")
    assert all(s["name"] != "PYTEST_KEY" for s in await api.secrets())


async def test_server_info(sh):
    await sh.run("status")
    assert "runs as" in sh.ui.take()
    await sh.run("upgrade")
    assert "installed" in sh.ui.take()
    await sh.run("cat /settings/update")
    assert "installed" in sh.ui.take()


async def test_variables(sh, api):
    await sh.run("set pytest_var 42")
    await sh.run("cat /settings/variables/pytest_var")
    assert "42" in sh.ui.take()
    sh.ui.confirms.append(True)
    await sh.run("rm /settings/variables/pytest_var")
    sysinfo = await api.system()
    assert all(v["key"] != "pytest_var" for v in sysinfo["variables"])


async def test_chat_commands(sh, project):
    await sh.run(f"cd {project}; chat")
    assert sh.ui.attached == [(project, False)]
    await sh.run("chat --new")
    assert sh.ui.attached[-1] == (project, True)
    await sh.run("cat chat")
    assert "harness" in sh.ui.take()


async def test_completion(sh, project):
    assert "cd " not in await sh.complete("c")      # command names, not lines
    assert "cd" in await sh.complete("c")
    opts = await sh.complete(f"cd /projects/{project[:4]}")
    assert f"/projects/{project}/" in opts
    await sh.run(f"cd /projects/{project}")
    assert "files/" in await sh.complete("ls fi")


async def test_errors_are_reported(sh):
    await sh.run("cd /nope")
    assert "no such file" in sh.ui.take()
    await sh.run("frobnicate")
    assert "unknown command" in sh.ui.take()
    await sh.run("cat /projects")
    assert "is a directory" in sh.ui.take()


async def test_chat_attach_real_terminal(api, project):
    """A real bridge to the chat's ttyd, in a pseudo-terminal: keys reach the (fake) harness and
    Ctrl-] detaches. Ork >= 0.1.0 closes the WebSocket without ttyd's token (1008)."""
    import os
    import pty
    import select
    import time

    from ork_cli import chat

    await api.start_terminal(project)
    tok = await api.terminal_token(project)
    ws, sess = api.ws_url(project), api.token

    def run(auth_token: str) -> tuple[str, str]:
        pid, fd = pty.fork()
        if pid == 0:        # child: the bridge owns this pseudo-terminal
            import sys
            sys.stdin = open(0, closefd=False)            # pytest replaced them
            sys.stdout = open(1, "w", closefd=False)
            try:
                why = chat.attach(ws, sess, project, auth_token=auth_token)
            except Exception as e:      # noqa: BLE001
                why = f"error {e}"
            os.write(1, f"\r\nWHY={why}\r\n".encode())
            os._exit(0)
        buf, t0, step = b"", time.monotonic(), 0
        while time.monotonic() - t0 < 20 and b"WHY=" not in buf:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                buf += data
            if step == 0 and b"fake claude" in buf:
                os.write(fd, b"echo MARK-$((6*7))\r")
                step = 1
            elif step == 1 and b"MARK-42" in buf:
                os.write(fd, chat.DETACH)
                step = 2
        os.waitpid(pid, 0)
        os.close(fd)
        txt = buf.decode(errors="replace")
        why = txt.rsplit("WHY=", 1)[-1].splitlines()[0] if "WHY=" in txt else "(no end)"
        return txt, why

    txt, why = run(tok)
    assert "MARK-42" in txt and why == "detached", txt[-500:]
    if tok:      # the server protects ttyd: an empty token must be refused, and said so
        _txt, why = run("")
        assert "authentication failed" in why
    await api.close_chat(project)
