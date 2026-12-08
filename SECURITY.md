# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately:

- with GitHub's [private vulnerability reporting](https://github.com/orkbox/ork-cli/security/advisories/new), or
- by email to **ork@orkbox.com**.

Include what you found, how to reproduce it, the ork-cli version (`ork --version` or the
release tag) and the Ork server version. You get an answer within a week; fixes are released
as a new tag and noted in the [changelog](CHANGELOG.md).

Problems in the Ork server itself belong to [orkbox/ork](https://github.com/orkbox/ork/security).

## Supported versions

Only the latest release receives security fixes.

## Scope

ork-cli is a client: it stores your server list and session tokens in `~/.config/ork-cli/`
(files mode 0600) and talks only to the Ork servers you add. Relevant reports include leaks of
those tokens or of vault values, TLS handling, and terminal escape injection from server data.
