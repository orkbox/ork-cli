"""`ork` (also installed as `ork-cli`) entry point.

    ork                             the TUI, starting on the server list
    ork <server>                    the TUI, straight to a saved server (its name in the list)
    ork --plain                     a plain readline shell instead of the TUI
    ork -c "ls /projects"           run commands and exit (separate them with ';')
    ork chat <project> [--new]      attach straight to a project's chat
    ork login | logout | servers
    ork self-update [check]         update ork-cli to its newest release (tags vX.Y.Z)
Options: --profile NAME (= <server>), --server URL, --user NAME, -y (confirm everything
in -c mode). Environment: ORK_CLI_PASSWORD (non-interactive login), ORK_CLI_CONFIG.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from rich.console import Console

from . import __version__
from .api import ApiError, AuthRequired, Client, NeedCode, normalize_url
from .config import Profile, Settings


def parse(argv=None):
    p = argparse.ArgumentParser(prog="ork", description="Terminal UI for Ork.",
                                usage="ork [server] [options] | ork login|logout|servers|"
                                      "chat <project>")
    p.add_argument("--profile", help="saved server name (default: the last used)")
    p.add_argument("--server", help="Ork URL, e.g. https://ork.example.com")
    p.add_argument("--user", help="Ork username")
    p.add_argument("--plain", action="store_true", help="plain shell instead of the TUI")
    p.add_argument("-c", dest="command", help="run shell commands and exit")
    p.add_argument("-y", "--yes", action="store_true", help="answer yes to confirmations (-c)")
    p.add_argument("--version", action="version", version=f"ork {__version__}")
    p.add_argument("action", nargs="?", help=argparse.SUPPRESS)
    p.add_argument("rest", nargs="*", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.action == "profiles":
        args.action = "servers"
    if args.action and args.action not in ACTIONS:
        # `ork prod`: a saved server's name
        if args.profile or args.rest:
            p.error(f"unknown command {args.action!r}")
        args.profile, args.action = args.action, None
    return args


ACTIONS = ("login", "logout", "chat", "servers", "self-update")


def resolve_profile(args, settings: Settings) -> Profile:
    prof = settings.profile(args.profile)
    if args.server:
        url = normalize_url(args.server)
        if prof.url and prof.url != url and not args.profile:
            # a different server without an explicit profile: find or name one by host
            from urllib.parse import urlparse
            name = urlparse(url).hostname or "default"
            prof = next((p for p in settings.profiles() if p.url == url),
                        Profile(name=name))
        prof.url = url
    if args.user:
        prof.username = args.user
    return prof


async def terminal_login(client: Client, prof: Profile, console: Console,
                         interactive: bool) -> bool:
    """Log in on the terminal (or from ORK_CLI_PASSWORD). Returns success."""
    env_pw = os.environ.get("ORK_CLI_PASSWORD")
    if not interactive and not env_pw:
        console.print("[bold #ef5b6b]✗[/] not logged in: run `ork login` "
                      "(or set ORK_CLI_PASSWORD)")
        return False
    if not prof.url:
        prof.url = normalize_url(input("Ork URL: ").strip())
        client.base_url = prof.url
        client._http.base_url = prof.url
    if not prof.username:
        prof.username = (input("Username [admin]: ").strip() or "admin") if interactive \
            else "admin"
    for attempt in range(3):
        pw = env_pw or getpass.getpass(f"Password for {prof.username}@{prof.url}: ")
        code = ""
        while True:
            try:
                await client.login(prof.username, pw, code)
                prof.save_session(client.token)
                return True
            except NeedCode as e:
                if not interactive:
                    console.print(f"[bold #ef5b6b]✗[/] {e} (2FA needs an interactive login)")
                    return False
                if code:
                    console.print(f"[#ef5b6b]{e}[/]")
                code = input("Authenticator code: ").strip()
                if not code:
                    return False
            except ApiError as e:
                console.print(f"[bold #ef5b6b]✗[/] {e}")
                break
        if env_pw:
            return False
    return False


async def connect(args, settings: Settings, console: Console, interactive: bool,
                  force_login: bool = False) -> tuple[Client, Profile] | None:
    prof = resolve_profile(args, settings)
    if not prof.url:
        if not interactive:
            console.print("[bold #ef5b6b]✗[/] no server configured: ork --server URL login")
            return None
        prof.url = normalize_url(input("Ork URL (e.g. https://ork.example.com): ").strip())
    client = Client(prof.url, prof.load_session())
    if client.token and not force_login:
        try:
            await client.me()
            settings.save_profile(prof)
            return client, prof
        except AuthRequired:
            prof.clear_session()
        except ApiError as e:
            console.print(f"[bold #ef5b6b]✗[/] {e}")
            await client.aclose()
            return None
    if not await terminal_login(client, prof, console, interactive):
        await client.aclose()
        return None
    await client.me()
    settings.save_profile(prof)
    return client, prof


async def run_plain(args, settings: Settings) -> int:
    from .plain import PlainUI, repl
    from .shell import Shell

    console = Console(highlight=False)
    interactive = args.command is None and sys.stdin.isatty()
    one_shot = args.command is not None
    conn = await connect(args, settings, console, interactive or (one_shot and sys.stdin.isatty()),
                         force_login=args.action == "login")
    if not conn:
        return 1
    client, prof = conn
    try:
        if args.action == "login":
            console.print(f"[#58d68d]✓[/] logged in as {client.username} at {client.base_url} "
                          f"(profile {prof.name})")
            return 0
        if args.action == "logout":
            await client.logout()
            prof.clear_session()
            console.print("[#58d68d]✓[/] logged out")
            return 0
        ui = PlainUI(console, interactive=sys.stdin.isatty(), assume_yes=args.yes)
        ui.api = client
        ui.settings = settings
        shell = Shell(client, ui)
        shell.on_logout = lambda: prof.clear_session()
        shell.on_new_session = lambda: prof.save_session(client.token)
        shell.settings = settings
        shell.on_servers = lambda: (print_servers(settings),
                                    console.print("[#8a92a3]restart with `ork <name>` "
                                                  "to use another one[/]"))
        if args.action == "chat":
            if not args.rest:
                console.print("usage: ork chat <project> [--new]")
                return 2
            line = "chat " + " ".join(args.rest)
            return 0 if await shell.run(line) else 0
        if one_shot:
            ui.interactive = sys.stdin.isatty() and sys.stdout.isatty()
            for line in args.command.split("\n"):
                if not await shell.run(line):
                    break
            return 0
        await repl(shell, ui, settings.history_file())
        return 0
    finally:
        await client.aclose()


def print_servers(settings: Settings) -> None:
    cur = settings.data.get("default")
    if not settings.profiles():
        print("no server yet: ork --server URL login (or just `ork`)")
    for p in settings.profiles():
        star = "*" if p.name == cur else " "
        logged = "logged in" if p.load_session() else "-"
        print(f"{star} {p.name:<16} {p.url:<40} {p.username:<12} {logged}")


def main(argv=None) -> int:
    args = parse(argv)
    settings = Settings()
    if args.action == "servers":
        print_servers(settings)
        return 0
    if args.action == "self-update":
        from .selfupdate import self_update
        return self_update(check_only=args.rest[:1] == ["check"])
    if args.plain or args.command is not None or args.action in ("login", "logout", "chat") \
            or not sys.stdout.isatty():
        try:
            return asyncio.run(run_plain(args, settings))
        except KeyboardInterrupt:
            return 130
    from .tui.app import run_tui
    return run_tui(args, settings)


if __name__ == "__main__":
    sys.exit(main())
