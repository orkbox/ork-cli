# Contributing

Thanks for helping improve ork-cli. Bug reports, fixes and documentation are welcome.

## Reporting issues

Open an issue with: what you did, what you expected, what happened, the ork-cli version, the
Ork server version, your terminal and OS. Remove keys, passwords, domains and IP addresses
first. Security problems: see [SECURITY.md](SECURITY.md), do not open a public issue.

## Development setup

```sh
git clone https://github.com/orkbox/ork-cli && cd ork-cli
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
git clone https://github.com/orkbox/ork upstream/ork      # a throwaway Ork for the tests
.venv/bin/pip install cryptography                         # Ork's vault needs it
scripts/devserver.sh start      # Ork on 127.0.0.1:19810, user dev / devpassword123
.venv/bin/pytest                # unit, integration and TUI tests
scripts/devserver.sh stop
PATH=.venv/bin:$PATH tools/test.sh   # what CI runs: lint (ruff, shellcheck) + unit tests
```

The chat tests need `tmux` and `ttyd`. Without a running dev server the integration tests are
skipped.

## Code style

- Plain English everywhere: code, comments, messages, UI.
- Comments say what a piece of code does and why, not its history.
- ork-cli talks only to Ork's HTTP API; it never reads the server's files or database.
- No host-specific values (domains, IP addresses, names): use `ork.example.com` and
  `127.0.0.1` in examples and tests.
- Every TUI action is also a command, so it works in `--plain` and `-c`.
- Agent notes (`CLAUDE.md`, `AGENTS.md`, `.claude/`…) and private plans stay out of the repository
  (`tools/test.sh lint` fails if one is tracked).

## Pull requests

- One topic per pull request, with a clear description and how you tested it.
- Add or update tests; CI must be green.
- Note user-visible changes under "Unreleased" in [CHANGELOG.md](CHANGELOG.md).

## License of contributions

ork-cli is licensed under the [Apache License 2.0](LICENSE). Contributions are accepted under
the same license (section 5 of the license). Sign every commit to certify the
[Developer Certificate of Origin](https://developercertificate.org):

```sh
git commit -s -m "Describe the change"
```

## Releases (maintainers)

```sh
tools/release.sh 0.2.0            # sets the version, commits, tags v0.2.0
git push origin HEAD v0.2.0       # the tag builds the GitHub release and the PyPI upload
```

Move the "Unreleased" changelog entries under the new version first.
