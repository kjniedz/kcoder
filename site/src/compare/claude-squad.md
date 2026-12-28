# kcoder vs Claude Squad

Claude Squad and kcoder both give each coding agent its own git worktree so
several can work on one repository at once. Claude Squad does it inside your
terminal; kcoder is an app with a window, a phone page and a background
service.

Everything said about Claude Squad here comes from its
[GitHub repository](https://github.com/smtg-ai/claude-squad), README and
release page, read on 27 December 2026. This page is written by the maker of
kcoder.

## At a glance

| | kcoder | Claude Squad |
|---|---|---|
| Form | Desktop app, terminal client and a phone web page | A terminal app (`cs`) that needs tmux and the GitHub CLI |
| Runs on | macOS, Windows 10 and 11, Linux | Binaries for macOS, Linux and Windows; its install script points Windows users to WSL for tmux |
| Agents | Claude Code; Codex, Antigravity and OpenCode on your own sign-in; other AI providers with your own API key | Any terminal agent: Claude Code by default, also Codex, Gemini, Aider and others |
| Isolation | A git worktree and branch per session | A tmux session and a git worktree per agent |
| Review | Per hunk: accept, edit or reject; checkpoints; secret scanning | A diff tab to look over changes before pushing |
| GitHub | Draft pull requests as your account; red checks sent back to the session | Commits and pushes the branch |
| Phone | Yes, with approvals and push notifications | None mentioned |
| Scheduled work | Routines and scheduled tasks | None mentioned |
| Price and licence | Free and open source under Apache-2.0 | Free and open source under AGPL-3.0 |
| Latest release | See the [changelog](/changelog) | v1.0.20, 20 August 2026 |

## Where Claude Squad is the better choice

- You live in the terminal and already use tmux. Claude Squad adds parallel
  agents without leaving it.
- You want changes to stay open. Claude Squad's AGPL-3.0 licence requires
  anyone who shares a changed version to publish it; kcoder's Apache-2.0
  does not.
- You mix agents. Claude Squad launches whichever terminal agent you name.
- You want something small. It is one binary with no background service.

## Where kcoder is the better choice

- You want to see every session at once, with status, in a window: a grid,
  or one to four panes side by side.
- You want to be reached away from the desk. kcoder has a phone page with an
  inbox, approvals and push notifications.
- You want more than a diff. kcoder's review accepts, edits or rejects each
  hunk, keeps checkpoints, scans for secrets and can hold a push until you
  approve.
- You want pull requests and their checks handled: kcoder opens draft pull
  requests and sends a failing check's log back to the session.
- You want work on a schedule: routines, scheduled tasks and reports.
- You are on Windows without WSL.

kcoder also has a terminal client that talks to the same sessions as the
app, for when you do want the command line.

## Try kcoder

One command installs it on Mac, Windows or Linux:
[install kcoder](/#install). To run sessions by hand first, see
[how to run Claude Code in parallel with git worktrees](/guides/claude-code-git-worktrees).
