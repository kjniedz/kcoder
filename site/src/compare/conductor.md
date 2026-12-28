# kcoder vs Conductor

Conductor and kcoder both run several coding agents side by side, each in
its own git worktree, and let you review the changes before they merge. They
differ in where they run, which agents they run and where your sessions
live.

Everything said about Conductor here comes from Conductor's own website,
documentation and changelog, read on 27 December 2026. Conductor ships
often, so check its site for what is current. This page is written by the
maker of kcoder.

## At a glance

| | kcoder | Conductor |
|---|---|---|
| Runs on | macOS, Windows 10 and 11, Linux | macOS; its install page says Windows and Linux are not available yet |
| Form | Desktop app, terminal client and a phone web page | Mac desktop app, plus an iOS app |
| Agents | Claude Code; Codex, Antigravity and OpenCode on your own sign-in; other AI providers with your own API key | Claude Code, Codex, Cursor and others listed in its docs |
| Isolation | A git worktree and branch per session, on your computer | Git worktrees on your Mac; cloud workspaces as an option |
| Claude billing | Your Claude subscription through the Claude Code sign-in; never moved to an API key | Whatever Claude Code is signed in with on your Mac, subscription or API key |
| Review | Per hunk: accept, edit or reject; checkpoints; secret scanning | A diff viewer with split and unified views |
| Pull requests | Draft pull requests as your GitHub account; red checks sent back to the session | The agent can open the pull request, respond to checks and reviews, and merge |
| Phone | A web page in the phone's browser, served from your computer through a relay that cannot read it | An iOS app; it works with cloud workspaces and can pair with a Mac |
| Scheduled work | Routines and scheduled tasks that run on your computer | Routines that run in its cloud, on paid plans |
| Price | Free | The local app is free; paid plans exist for the cloud |
| Source | Open source under Apache-2.0, on GitHub | No open source licence published |

Sources: [conductor.build](https://conductor.build),
[installation](https://www.conductor.build/docs/installation),
[FAQ](https://www.conductor.build/docs/faq),
[cloud FAQ](https://www.conductor.build/docs/cloud/faq) and the
[changelog](https://conductor.build/changelog).

## Where Conductor is the better choice

- You use more than one agent. Conductor runs Claude Code, Codex, Cursor and
  several others in one place; kcoder is built around Claude Code.
- You want work to continue in the cloud with your computer off. Conductor
  has cloud workspaces; kcoder sessions run only on your own machine.
- You work in a team. Conductor's cloud has shared workspaces; kcoder is for
  one person.
- You want a native iPhone app rather than a web page.

## Where kcoder is the better choice

- You are on Windows or Linux.
- You want to read, change or build on the source. kcoder is open source
  under Apache-2.0.
- You want everything on your own computer. kcoder has no account and no
  cloud: code, chats and settings stay on your machine, and the phone relay
  only carries sealed messages.
- You want a guarantee about billing. kcoder never moves a Claude session
  from your subscription to an API key or extra-usage credits; at a plan
  limit the turn stops and says when the limit resets.
- You want scheduled work without a paid plan. kcoder's routines run on your
  computer on your Claude subscription.
- You want to decide change by change. kcoder's review accepts, edits or
  rejects each hunk, keeps checkpoints to undo to, and scans commits for
  secrets.
- You do not want another app on your phone: kcoder's phone side is a web
  page.

## Try kcoder

One command installs it on Mac, Windows or Linux:
[install kcoder](/#install). To run sessions by hand first, see
[how to run Claude Code in parallel with git worktrees](/guides/claude-code-git-worktrees).
