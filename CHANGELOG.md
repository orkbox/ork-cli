# Changelog

All notable changes to ork-cli are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). Releases are the git tags `vX.Y.Z`.

## [Unreleased]

## [0.1.1] - 2026-12-09

For [Ork 0.1.0](https://github.com/orkbox/ork/releases/tag/v0.1.0).

### Fixed

- Attaching to a chat returned straight to the project page on Ork 0.1.0: its ttyd bridges
  require a per-chat credential, which ork-cli now fetches from `/terminal/<project>/token` and
  sends in the first WebSocket frame. When the terminal closes the connection, the reason is
  shown (e.g. "authentication failed") instead of "the chat ended".

## [0.1.0] - 2026-12-08

First public release, for [Ork 0.1.0](https://github.com/orkbox/ork/releases/tag/v0.1.0).

### Added

- Textual TUI: server list, home, project pages (Chat, Files, Settings, KB tabs), listings with
  key actions, viewer, editor, forms, login with two-factor codes.
- Keyboard model: Tab switches window (tree, view, command line), arrows move, Enter opens,
  Backspace goes back; a command line with inline completion.
- Ork as a filesystem: projects, archive, workspaces, running chats, knowledgebase, vault and every
  server setting (services, harnesses, hosts, backup, prompts, variables,
  knowledgebase access, security, Ork's own updates).
- Chat bridge: the terminal is handed to the agent's session (ttyd), Ctrl-] detaches; a notice
  before entering explains how to come back (can be turned off).
- Plain readline shell (`--plain`) with `cd`/`ls`, and `-c` to run commands and exit.
- Saved servers: `ork` opens the list, `ork <name>` connects straight to one.
- Vault keys: project checklist ("All projects" first), confirmation before saving a key usable
  by no project, recent use by projects.
- Ork without root: run mode in `status`, backup mount problems shown as the server explains them.
- Server version: `/api/info` is read at connect (warning when the server speaks a newer API, or
  predates Ork 0.1.0); `status` shows Ork's version and host.
- Remote projects: while Ork sets one up on its host, `chat` shows the setup step
  ("Provisioning…") and enters when it is ready.
- Ork 0.1.0 names: `/vault` (was `/settings/keys`), `/workspaces` (was `/groups`, command
  `workspace`, alias `group`); the old paths still work. Keys made by a project show "made by".
- `ork self-update [check]`: updates from the release tags with the tool that installed it
  (pipx, uv, pip); a daily notice when a new release is out (`ORK_CLI_NO_UPDATE_CHECK=1` turns
  it off).

[Unreleased]: https://github.com/orkbox/ork-cli/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/orkbox/ork-cli/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/orkbox/ork-cli/releases/tag/v0.1.0
