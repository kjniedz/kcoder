# kcoder vs Vibe Kanban

Vibe Kanban and kcoder both run coding agents in parallel in git worktrees
on your own machine, with a review of the changes. Vibe Kanban runs many
kinds of agent from a web page in your browser; kcoder is an app built
around Claude Code, with a phone page and scheduled routines.

One thing to know first. Vibe Kanban's website and README say the project is
sunsetting: the company behind it shut down in April 2026, and the project
continues as open source, maintained by its community. Its hosted cloud is
gone, and local use keeps working. Releases are still being published.

Everything said about Vibe Kanban here comes from its
[website](https://www.vibekanban.com/),
[shutdown announcement](https://www.vibekanban.com/blog/shutdown),
[documentation](https://www.vibekanban.com/docs/getting-started) and
[GitHub repository](https://github.com/BloopAI/vibe-kanban), read on
27 December 2026. This page is written by the maker of kcoder.

## At a glance

| | kcoder | Vibe Kanban |
|---|---|---|
| Form | Desktop app, terminal client and a phone web page | A local server with a web page, started with `npx vibe-kanban` |
| Runs on | macOS, Windows 10 and 11, Linux | Releases for macOS, Linux and Windows |
| Agents | Claude Code; other AI providers with your own API key | Claude Code, Codex, Gemini CLI, GitHub Copilot, Amp, Cursor, OpenCode and more |
| Isolation | A git worktree and branch per session | Git worktrees per workspace |
| Account | None | None for local use |
| Review | Per hunk: accept, edit or reject; checkpoints; secret scanning | Diffs with inline comments sent back to the agent |
| Pull requests | Draft pull requests as your account; red checks sent back to the session | Opens pull requests with generated descriptions |
| Phone | A web page through kcoder's relay, sealed end to end, with push notifications | Remote access from another device, which now needs a server and relay you host yourself |
| Scheduled work | Routines and scheduled tasks | None found in its README or getting-started pages |
| Licence | Source on GitHub, no licence chosen yet | Open source under Apache-2.0 |
| Status | Active | Sunsetting; community maintained; latest release v0.1.48 on 5 December 2026 |

## Where Vibe Kanban is the better choice

- You use many different agents. Vibe Kanban supports about ten.
- You want an open source licence. Vibe Kanban is Apache-2.0; kcoder's
  source is public but has no licence yet.
- You like its extras: a preview browser with developer tools, a VS Code
  extension and its own MCP server.
- You are able to host a server yourself for the team features.

## Where kcoder is the better choice

- You want a project that is being built on. kcoder ships changes most
  weeks; see the [changelog](/changelog).
- You want the phone to work with nothing to host. Pair by QR code and the
  relay is there, carrying messages it cannot read.
- You want work on a schedule: routines, scheduled tasks and reports that
  land in an inbox.
- You want a guarantee about billing. kcoder never moves a Claude session
  from your subscription to an API key or extra-usage credits.
- You want sessions that outlive the window, in a background service, with a
  recap of where each one left off.

## Try kcoder

One command installs it on Mac, Windows or Linux:
[install kcoder](/#install). To run sessions by hand first, see
[how to run Claude Code in parallel with git worktrees](/guides/claude-code-git-worktrees).
