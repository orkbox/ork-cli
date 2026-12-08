<div align="center">

<img src="https://raw.githubusercontent.com/orkbox/ork-cli/main/assets/logo.svg" width="96" height="96" alt="Ork logo">

# ork-cli

### The harness for your harnesses.

**The terminal client for [Ork](https://github.com/orkbox/ork).**

[![CI](https://github.com/orkbox/ork-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/orkbox/ork-cli/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/ork-cli)](https://pypi.org/project/ork-cli/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/orkbox/ork-cli/blob/main/LICENSE)

</div>

[Ork](https://github.com/orkbox/ork) is the self-hosted control room for AI coding agents. ork-cli
does what its web UI does, from a terminal: over SSH, on a small screen, keyboard only (the
experimental Graph Editor and Pools of Ork 0.1.0 come in a later release).

Ork is organised like a **filesystem**: projects, their files, chat, settings and
knowledgebase pages, the server settings. In the TUI you move through it with the menus
(Tab, arrows, Enter) and type commands for the rest (`edit notes.md`, `chat`, `start myapp`…);
the plain shell (`--plain`, `-c`) also has `cd` and `ls`.

```
/
├── projects/<slug>/          active projects
│   ├── chat/                 the chat; entries are past conversations
│   ├── files/…               the project folder
│   ├── settings/             name, description, workspace, starred, archived, harness, host
│   └── kb/…                  the project's knowledgebase pages
├── archive/<slug>/           archived projects
├── workspaces/<name>/        projects of a workspace (links) + context.md
├── chats/<slug>              running chats
├── kb/…                      the whole knowledgebase
├── vault/<NAME>              keys and passwords (+ recent-use: which project used which key)
└── settings/
    ├── services/<unit>       apps, Ork, knowledgebase: start / stop / restart / logs
    ├── harnesses/<id>        coding agents: install / update / uninstall
    ├── hosts/<name>/…        remote machines (browse their folders, mkdir)
    ├── backup/               config, status, log, snapshots/
    ├── prompts/<id>          shared context and the other prompts
    ├── variables/<key>       prompt placeholders
    ├── kb-access/<project>   knowledgebase tokens, writers of ork/ pages
    ├── security              password and two-factor login
    └── update                Ork's own releases: installed, newest, last update
```

It needs a running Ork server (any instance reachable over HTTP/HTTPS); it talks only to Ork's
own API, with your Ork login (two-factor codes supported).

## Install

```sh
pipx install ork-cli                  # or: uv tool install ork-cli
ork                                   # opens the server list: n adds a server
```

A release straight from its git tag works too:
`pipx install git+https://github.com/orkbox/ork-cli@v0.1.0`.

The command is `ork` (also installed as `ork-cli`). Python 3.10+. Dependencies: `textual`,
`httpx`, `websockets`, `segno`.

### Updates

Releases are git tags `vX.Y.Z` on github.com/orkbox/ork-cli, as for Ork itself.

```sh
ork self-update check    # is there a newer release?
ork self-update          # install it, with the tool that installed ork-cli (pipx, uv, pip)
```

ork-cli also looks for a new release once a day (cached in `~/.config/ork-cli/`) and mentions
it when it starts; `ORK_CLI_NO_UPDATE_CHECK=1` turns that off. A development checkout
(`pip install -e .`) is updated with git instead: `self-update` prints the commands.

## Use

```sh
ork                              # the server list: ↑↓ choose, Enter connects, n add, d remove
ork prod                         # straight to the saved server named "prod"
ork --server https://ork.example.com   # a server by address (added to the list on login)
ork --plain                      # a plain readline shell, same commands (last used server)
ork -c "ls -l /projects; cat /kb/ork/index.md"   # run commands and exit
ork chat myproject               # attach straight to a project's chat
ork login | logout | servers
```

Each server in the list has a name (chosen when you add it; default its host name), an
address, a username and its own saved login (`~/.config/ork-cli/`, sessions stored 0600).
Inside the TUI, the command `servers` goes back to the list (Esc returns).

### The TUI

```
 (|<) ORK  admin@ork.example.com  /projects/myapp/files   ✦ 2 chats running
┌ tree ──────┐ ┌ view: home · project page (Chat│Files│Settings│KB) · listings ─┐
│ projects   │ │                                                              │
│ archive    │ │                                                              │
│ …          │ │                                                              │
└────────────┘ └──────────────────────────────────────────────────────────────┘
 shell output …
 admin@ork:/projects/myapp/files$ _
```

- **Tab** / Shift-Tab switch window: tree (sidebar) → view → command line. Esc jumps to the
  command line.
- **Arrows** move inside a window: rows of a list, the tree (← collapses, → expands), the
  project tabs (← →), buttons and form fields (↑ ↓ ← → go to the nearest one that way).
  **Enter** opens, **Backspace** goes back (out of a folder, out of a project).
- In a list, **Delete** removes and the letters shown under it run actions (`e` edit,
  `d` download, `a` ask in chat, `s`/`S`/`r` start/stop/restart a service, `i`/`u`/`U`
  install/update/uninstall a harness, `n` new file/page/key…). Every action is a command,
  echoed in the output.
- The **command line** has no `cd`/`ls`: commands act on where you are (relative paths start
  there, absolute ones like `/kb/ork/index.md` work too). The completion appears as grey text,
  **→** accepts it; ↑/↓ history, PgUp/PgDn scroll the output.
- A **project page** has the tabs Chat, Files, Settings and KB.
- **Chat**: `chat` (or Enter on Attach) hands the whole terminal to the agent's session, the
  same one the browser shows. **Ctrl-]** detaches; the agent keeps working. Before entering,
  a notice says which agent takes over the terminal and how to come back (Enter enters, Esc
  cancels; "Don't show this again", or `notice off` / `notice on`).
- Ctrl-B tree · Ctrl-G home · F2 taller output · F5 refresh · F1 help · Ctrl-Q quit.

### Commands

| | |
|---|---|
| Navigate (plain shell only) | `ls [-l]`, `ll`, `cd [path\|-\|slug]`, `pwd`, `tree [-L n]`; a bare directory name works like `cd` |
| Search | `find <text> [path]` (names), `search <words>` (knowledgebase) |
| Files, pages, settings | `cat`, `open`, `edit` (creates files/pages), `write <path> <text>`, `set <setting> <value>`, `mkdir`, `touch`, `rm [-f]`, `cp`, `mv`, `upload <local…> [-d dir]`, `download <path> [local]`, `copy <path>` |
| Chat | `chat [project] [--new]`, `newchat`, `close`, `chats`, `notice [on\|off]`, `ask <file>`, `copy last`, `sync [--flush]` |
| Projects | `new project` (harness, model, custom endpoint, remote host, workspace), `mkdir /projects/<name>`, `star`, `unstar`, `archive`, `unarchive`, `rename`, `workspace <name\|->`, `rm /projects/<slug>` |
| Knowledgebase | `search <words>`, `recent`, `history <page>`, `rev <page> <rev>`, `links <page>`, `kbtoken <project> [rotate\|shared yes\|no]` |
| Server | `upgrade [check\|run]` (Ork's own update), `start/stop/restart/logs <service>`, `install/update/uninstall/hlog <harness>`, `new key`, `reveal <key>`, `new host`, `models <url> [key]`, `reset <prompt>`, `backup [run\|test\|snapshots\|restore]`, `passwd`, `2fa [setup\|disable]` |
| Session | `servers` (switch server), `status`, `whoami`, `refresh`, `clear`, `logo`, `logout`, `exit`, `help [cmd]` |

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" cryptography
git clone https://github.com/orkbox/ork upstream/ork   # the server, for the dev instance
scripts/devserver.sh start      # throwaway Ork on 127.0.0.1:19810 (user dev / devpassword123)
.venv/bin/pytest                # unit + integration (against the dev server) + TUI pilot tests
scripts/devserver.sh stop       # always stop it afterwards
```

The dev instance keeps its data in `.dev/` and uses a fake `claude` harness (an interactive
bash) so the chat bridge can be tested (needs `tmux` and `ttyd`); `ORK_PORT`, `ORK_KB_PORT`,
`ORK_DEV_DIR` and `ORK_SRC` move it elsewhere. To test against Ork without root
(user mode, the default of Ork 0.2) there is `scripts/usermode-test.sh install | test |
uninstall`: a real `install.sh` installation in `/opt/ork-cli-test` on 127.0.0.1:19820, which
needs root and creates two system users and a sudoers rule until it is uninstalled.

Layout: `ork_cli/api.py` (HTTP client) · `vfs.py` (the filesystem) · `shell.py` (commands) ·
`chat.py` (terminal ↔ ttyd WebSocket bridge) · `tui/` (Textual app) · `plain.py` (readline
shell, `-c`) · `logo.py` (the logo, rasterised from Ork's SVG).

### Vault keys and projects

A key is usable by a project's chats and apps (`vault.py get NAME` inside that project's
folder) **only if it is assigned to that project**. The key form (`new key`, `edit
/vault/NAME`) lists the projects to tick, with "All projects" first; a key assigned to
no project is saved only after a confirmation, and the listing shows it in grey as "no project:
not usable from chats or apps". `cat /vault/recent-use` shows which project used which
key and whether Ork served or refused it. Keys a project made itself show "made by <project>".

### Ork without root

Ork runs without root by default. `status` shows how the server runs, its version and host.
In that mode NFS backups need a line in `/etc/fstab`: ork-cli shows the server's explanation
(`backup`, `/settings/backup`) as it is.

### Server versions

ork-cli reads `/api/info` when it connects and warns when the server speaks a newer API than it
knows (then `ork self-update`) or predates Ork 0.1.0. Paths renamed in Ork 0.1.0 still work:
`/groups/…` is `/workspaces/…`, `/settings/keys/…` is `/vault/…`.

### Remote projects

While Ork sets a new remote project up on its host, `chat` shows the setup step ("Provisioning…")
and enters the chat when it is ready (Esc / Ctrl-C stops waiting).

### Known limits (from Ork's API)

- No rename of project files (`mv` moves into a folder; Ork has no rename endpoint).
- The project's instruction file (`CLAUDE.md` / `AGENTS.md`) is not exposed by the API.
- Remote projects keep their chat history on the host: no transcripts for them.

## Contributing, security, license

- [CONTRIBUTING.md](CONTRIBUTING.md) (setup, tests, releases with `tools/release.sh`),
  [CHANGELOG.md](CHANGELOG.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- Security problems: [SECURITY.md](SECURITY.md) (private reporting, not issues).
- ork-cli is licensed under the [Apache License 2.0](LICENSE). The Ork server is a separate
  project with its own license ([orkbox/ork](https://github.com/orkbox/ork)). "Ork" and its logo
  identify the Ork project; see [NOTICE](NOTICE).
