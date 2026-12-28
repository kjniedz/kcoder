# kcoder

```
██╗  ██╗ ██████╗ ██████╗ ██████╗ ███████╗██████╗
██║ ██╔╝██╔════╝██╔═══██╗██╔══██╗██╔════╝██╔══██╗
█████╔╝ ██║     ██║   ██║██║  ██║█████╗  ██████╔╝
██╔═██╗ ██║     ██║   ██║██║  ██║██╔══╝  ██╔══██╗
██║  ██╗╚██████╗╚██████╔╝██████╔╝███████╗██║  ██║
╚═╝  ╚═╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚══════╝╚═╝  ╚═╝
```

**kcoder runs several coding agents at once on your own computer**, on your
Claude subscription, each in its own copy of a project, and shows you all of
them in one window. Its home is [kcoder.app](https://kcoder.app). Developed by
Kyle Niedzwiecki.

- Every session reads and writes files and runs commands in a real folder on
  your machine; nothing is simulated.
- Sessions live in a small background service (`kcoderd`), so they keep
  working when you close the window, and you can watch them from the app or
  from a terminal.
- Claude sessions run on your Claude plan only. kcoder never uses an API key
  or extra-usage credits for them: at a plan limit the turn stops.
- Each session works on its own git branch in its own worktree, with a diff
  review, secret scanning, checkpoints you can undo to, and one-click
  draft PRs, all as your own GitHub account. A worktree can have its own
  ports, secrets and database, so several copies of the app run side by side.
- "Done" comes with proof: kcoder records which tests, builds and lints a
  session really ran, on exactly which files, and says so beside the session
  and at the top of the review.
- A project gets a page: what needs you, next steps from reports that write
  themselves, and, once you connect them, its errors (with a fix button),
  revenue, visitors and uptime. Errors, outages and hooks can start a
  session by themselves if you switch that on.
- Every session is on your phone too, sealed end to end, with approvals,
  push notifications and a voice conversation.
- Sessions can also run on Codex, Antigravity or OpenCode with your own
  sign-in, and carry on there when the Claude plan is at its limit (a
  setting, off by default).

![Three sessions side by side: one working with the live status line, one whose background job is still running, each with its "where we left off" recap](docs/chat-3-panes.png)

<table>
<tr>
<td width="50%"><img src="docs/sessions.png" alt="The sessions grid: every live session as a pane"><br><sub><b>Sessions</b>: every live session as a pane, or 1 to 4 side by side</sub></td>
<td width="50%"><img src="docs/changes.png" alt="Diff review: the check that passed on exactly these files, then accept, edit or reject each hunk and approve, merge or open a draft PR"><br><sub><b>Diff review</b>: the check that passed on these files, then accept, edit or reject each hunk</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/stats.png" alt="Stats: tokens, lines of code, commits, sessions, cache use and more"><br><sub><b>Stats</b>: tokens, lines of code, commits, cache use, activity</sub></td>
<td width="50%"><img src="docs/phone.png" alt="kcoder on a phone: the list of sessions, the working one on top"><br><sub><b>Phone</b>: every session on your iPhone through the relay, with push notifications</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/today.png" alt="The projects tab: revenue and visitors in one line, next steps, errors with a fix button, what needs you, the reports and the routines"><br><sub><b>Projects</b>: numbers, next steps, errors with a fix button, reports and routines</sub></td>
<td width="50%"><img src="docs/report.png" alt="A morning brief: what needs you today, what changed since yesterday, three things worth doing"><br><sub><b>Reports</b>: a morning brief, a weekly review and loose ends, written for you</sub></td>
</tr>
</table>

The projects in the screenshots are made up for the demo.

## Get kcoder

One command installs everything: paste it into a terminal and press Enter.
You need nothing in place first. It sets up what is missing, clones kcoder
into your home folder (so `kcoder update` can pull new commits later),
installs it and opens the app. If it stops, it says which step failed and
what to do; running the same command again is always safe and picks up where
it stopped.

**Mac.** Open the Terminal app (Cmd+Space, type Terminal, Enter) and paste:

```bash
curl -fsSL https://kcoder.app/install.sh | bash
```

Two things can come up on a Mac that has never run developer tools. If git is
missing, a window from macOS offers to install Apple's command line tools:
click Install, wait for it to finish, the installer carries on by itself. And
kcoder runs on its own copy of Python from python.org: if that is not there
yet the installer downloads it and your Mac asks for your login password once
(nothing shows while you type it). It does this even when another Python is
around, because the ones Homebrew and Apple ship refuse to install packages.
The installer then puts **kcoder.app** in your Applications folder and opens
it. Pin it: right-click the kcoder icon in the Dock, choose Options, then Keep
in Dock. From then on you launch kcoder like any other app.

**Windows 10 / 11.** Open PowerShell (Start, type PowerShell, Enter) and
paste:

```powershell
irm https://kcoder.app/install.ps1 | iex
```

It installs Git and Python with winget if they are missing, clones kcoder to
`%USERPROFILE%\kcoder`, installs kcoder into its own Python environment, adds
the `kcoder` command to your PATH, puts **kcoder** in the Start Menu and on
the Desktop, and opens it. Pin it: right-click kcoder in the Start Menu, Pin
to taskbar. Files live in `%LOCALAPPDATA%\kcoder`, settings and keys in
`%APPDATA%\kcoder`.

**Linux.** The Mac command works the same way: kcoder goes into its own
environment in `~/.local/share/kcoder-venv` and the command into
`~/.local/bin`. On a machine with no screen, `kcoder daemon install` makes
kcoder a service that starts with the machine and `kcoder phone on` draws
the pairing code in the terminal
([more](docs/terminal.md#on-a-computer-with-no-screen)).

**Rather look first?** Download the repo (green **Code** button, **Download
ZIP**, unzip) and run the installer from that folder: on a Mac
`bash ~/Downloads/kcoder-main/install.sh`, on Windows open the unzipped
folder, type `powershell` in its address bar and run
`powershell -ExecutionPolicy Bypass -File .\install.ps1`. Run from a git
checkout, the installer installs that checkout instead of cloning a new one.

**"kcoder is not recognized as the name of a cmdlet"** (or `command not
found`) means the `kcoder` command was never installed, or the terminal was
opened before the installer added it to your PATH. Downloading the repo by
itself installs nothing: run the installer, then open a **new** terminal
window. The full path works from anywhere:
`%LOCALAPPDATA%\Programs\kcoder\venv\Scripts\kcoder.exe app` on Windows,
`python3 -P -m kcoder app` on a Mac.

**"externally-managed-environment"**, with a note to "try brew install xyz"
or to use a virtual environment, means pip was run with Homebrew's (or a Linux
distribution's) Python, which refuses to install anything on its own. That
happened with an older copy of the installer, or with `pip install` typed by
hand. Nothing is wrong with your Mac: run the one-line installer above again.
It ignores that Python, installs kcoder's own copy from python.org if it is
not there yet, and finishes the install with it.

**"Failed building wheel for cryptography"**, with "error originates from a
subprocess" and lines about Rust or OpenSSL, means pip found no ready build of
the cryptography package for this machine and tried to compile it. Since June
2026 cryptography ships ready builds only for Apple Silicon Macs and 64-bit
Windows, so this happens on an Intel Mac. Nothing is wrong with the Mac and no
compiler is needed: run the one-line installer above again. Since November 2026
it takes the newest version that has a ready build for the machine. (The
installer's closing note lists "Could not resolve host" among the usual causes
of a failed step; that line is advice, not a second error, unless it appears
above it in red.)

**"cannot import name '__version__' from 'kcoder' (unknown location)"** means
Python was started as `python3 -m kcoder…` without `-P` from a folder that
holds a bare `kcoder` folder, usually the home folder with the checkout in
`~/kcoder`: Python takes that folder for the package. The installer passes
`-P` since October 2026; with an older copy, run `git -C ~/kcoder pull` and
then `bash ~/kcoder/install.sh` again, or start it as `python3 -P -m kcoder app`.

## First run

The first time the app opens it asks you to **connect your AI**:

- **Claude, on your claude.ai subscription (recommended).** Click "Install
  Claude Code and sign in". A Terminal (PowerShell on Windows) window installs
  Claude Code, then your browser opens so you can sign in to your Claude
  account. Come back to the app; it notices by itself. No API key, no
  per-token billing. Signing in again later never needs the Terminal: type
  `/login` in any chat (or click **Reconnect Claude**) and the sign-in link
  appears in the app, with a field for the code the page shows.
- **Another agent** (Codex, Antigravity, OpenCode). Install it and sign in
  to it the way its maker says; kcoder finds it and shows it in the same
  dialog. No key is asked for.
- **An API key instead** (Anthropic API, DeepSeek, Qwen, Kimi, GLM, MiniMax,
  Xiaomi MiMo). Click the "Get a key" link, paste the key, click Connect. The
  key is checked against the provider and saved on your computer only
  (`~/.config/kcoder/credentials.json`, mode 600; on Windows
  `%APPDATA%\kcoder\credentials.json`).

Then **connect GitHub** in the same dialog. Every commit kcoder makes,
including commits Claude Code makes, is authored as the GitHub account signed
into `gh` on that machine: never as kcoder, never as an AI, never as whatever
your global git config says. Until GitHub is connected, commits are refused
with a plain message rather than made under a fallback identity. The email
defaults to your GitHub noreply address; a public email can be chosen in the
dialog. No AI co-author trailers unless you set `ai_trailer`.

Now click **+ new**, pick a folder or one of your GitHub repos, type what you
want built, and watch it work.

## The guide

Everything else is in `docs/`:

- [The app](docs/app.md): sessions, panes, the background tab, skills, the
  inbox, stats, settings and the extras (the fun tab and the conditions
  accent, both off until you turn them on).
- [Working safely](docs/safety.md): trust levels, review, proof of what
  was tested, checkpoints, secrets, what a worktree needs to run the app,
  sessions that know about each other, plan-only billing, more than one
  Claude account.
- [Automation](docs/automation.md): projects and their reports, errors and
  numbers from your services, work that starts by itself, hooks, routines,
  model routing, previews, the phone, a Mac that wakes for its routines.
- [The terminal client](docs/terminal.md), the other agents and AI
  providers, and kcoder on a computer with no screen.
- [Updates, uninstall, troubleshooting](docs/troubleshooting.md).
- [For developers](docs/developing.md).

What changed between versions is in [CHANGELOG.md](CHANGELOG.md). How to
report a security problem is in [SECURITY.md](SECURITY.md).

## What kcoder contacts

kcoder has no account, no analytics and no telemetry. Your code, your chats
and your settings stay on your computer. These are the only outside services
it talks to, and when:

| Service | When | What is sent |
|---|---|---|
| Claude (through the Claude Code CLI) | every turn of a Claude session | the conversation, as with Claude Code itself |
| Another AI provider's API | only for sessions on a provider you added a key for | the conversation |
| GitHub (`git`, `gh`, api.github.com) | clone, push, PRs, issues, checks, and the daily check for a kcoder update | what those commands send, as your GitHub account |
| Codex, Antigravity or OpenCode (their own programs) | only for sessions you start on one, or after a plan limit with "go on with another agent" switched on | the conversation, as that program sends it on your sign-in there |
| The phone relay | only after you pair a phone | sealed messages the relay cannot read, and push notifications |
| The phone relay, for hooks | only for a hook address you made | the body the outside service posted, readable by the relay, kept for up to a day while the computer is off |
| Sentry, PostHog, Stripe, RevenueCat | only for a project you connected to one, with a read-only key you pasted | requests for that project's errors and numbers |
| A web address you asked kcoder to watch | every five minutes | a plain request, to see whether it answers |
| The package managers' audits (`npm audit`, `pip-audit` and the like) | only in the weekly dependency report | what those tools send |
| Railway, Supabase, Cloudflare CLIs | only in a project that uses one, to show its deploy status | what those CLIs send, as your account there |
| Google Fonts | only with the montserrat style chosen under Customize | a request for the font |
| ipinfo.io, ipapi.co, ipwho.is | only with the conditions accent on and following your location | a request from your IP address, to find your city |
| Open-Meteo | only with the conditions accent on (snow) | a latitude and longitude |
| CoinGecko, Binance | only with the conditions accent on (bitcoin) | nothing about you |

The conditions accent is off on a new install.

## Licence

kcoder is open source under the [Apache License 2.0](LICENSE). The pieces it
bundles from other projects are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
