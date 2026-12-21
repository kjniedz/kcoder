# Security

## Reporting a problem

Please report a security problem privately, not in a public issue:

1. Open https://github.com/kjniedz/kcoder/security/advisories/new
2. Say what you found, how to reproduce it, and which version (`kcoder --version`).

You should hear back within a week. Please give a fix time to ship before
writing about the problem in public.

Anything that is not a security problem goes in a normal issue:
https://github.com/kjniedz/kcoder/issues

## What is supported

Only the newest version on the `main` branch gets fixes. `kcoder update`
brings an install up to date.

## What kcoder is trusted with

kcoder runs coding agents on your own computer, so it is worth knowing what it
can reach:

- **Your files and shell.** A session reads, writes and runs commands in the
  folder it was started in, as your user. The trust level of a session decides
  what it asks about first. `auto` never asks; new installs start on `write`,
  which asks before shell commands.
- **The background service.** `kcoderd` listens on the loopback address only,
  refuses any other host name, and needs the token in its data folder.
- **Your accounts.** Claude sessions run through the Claude Code CLI you are
  signed in to. GitHub work runs through the `gh` CLI as your own account.
  API keys you add are kept in `~/.config/kcoder/credentials.json`, readable
  by your user only.
- **The phone.** The phone reaches your computer through a relay. Messages are
  sealed on the phone and on your computer with a key the relay never sees, so
  the relay passes them on without being able to read them.
- **Updates.** An update is a `git pull` of this repository. It is not signed.

The README section "What kcoder contacts" lists every outside service.
