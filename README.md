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
them in one window. Developed by Kyle Niedzwiecki.

- Every session reads and writes files and runs commands in a real folder on
  your machine; nothing is simulated.
- Sessions live in a small background service (`kcoderd`), so they keep
  working when you close the window, and you can watch them from the app or
  from a terminal.
- Claude sessions run on your Claude plan only. kcoder never uses an API key
  or extra-usage credits for them: at a plan limit the turn stops.
- Each session works on its own git branch in its own worktree, with a diff
  review, secret scanning, checkpoints you can undo to, and one-click
  draft PRs, all as your own GitHub account.

![Three sessions side by side: one working with the live status line, one whose background job is still running, each with its "where we left off" recap](docs/chat-3-panes.png)

<table>
<tr>
<td width="33%"><img src="docs/sessions.png" alt="The sessions grid: every live session as a pane"><br><sub><b>Sessions</b>: every live session as a pane, or 1 to 4 side by side</sub></td>
<td width="33%"><img src="docs/changes.png" alt="Diff review: accept, edit or reject each hunk, then approve, merge or open a draft PR"><br><sub><b>Diff review</b>: accept, edit or reject each hunk, then approve, merge or open a PR</sub></td>
<td width="33%"><img src="docs/stats.png" alt="Stats: tokens, lines of code, commits, sessions, cache use and more"><br><sub><b>Stats</b>: tokens, lines of code, commits, cache use, activity</sub></td>
</tr>
<tr>
<td width="33%"><img src="docs/phone.png" alt="kcoder on a phone: a session open full screen with the composer above the keyboard"><br><sub><b>Phone</b>: every session on your iPhone through the relay, with push notifications</sub></td>
<td width="33%"><img src="docs/fun.png" alt="The fun tab: the token mine with its agents, upgrades, sprints and exchange"><br><sub><b>Fun</b>: the token mine, paid by your real turns and commits, plus 2048 and mahjong</sub></td>
<td width="33%"><img src="docs/conditions.png" alt="The snow view: the last 7 days and the next 7 at the nearest mountain"><br><sub><b>Conditions</b>: fresh snow at the nearest mountain, bitcoin and the moon, from the status bar</sub></td>
</tr>
</table>

## Contents

1. [Get kcoder](#get-kcoder) (Mac, Windows, Linux)
2. [First run](#first-run) (connect your Claude plan and GitHub)
3. [The app](#the-app) (sessions, panes, inbox, tasks, stats, settings)
4. [Working safely](#working-safely) (trust levels, review, checkpoints, secrets, plan-only billing)
5. [Automation](#automation) (model routing, previews, the phone)
6. [The terminal client](#the-terminal-client)
7. [Updates, uninstall, troubleshooting](#updates-uninstall-troubleshooting)
8. [For developers](#for-developers)

## Get kcoder

One command installs everything: paste it into a terminal and press Enter.
You need nothing in place first. It sets up what is missing, clones kcoder
into your home folder (so `kcoder update` can pull new commits later),
installs it and opens the app. If it stops, it says which step failed and
what to do; running the same command again is always safe and picks up where
it stopped.

**Mac.** Open the Terminal app (Cmd+Space, type Terminal, Enter) and paste:

```bash
curl -fsSL https://raw.githubusercontent.com/kjniedz/kcoder/main/install.sh | bash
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
irm https://raw.githubusercontent.com/kjniedz/kcoder/main/install.ps1 | iex
```

It installs Git and Python with winget if they are missing, clones kcoder to
`%USERPROFILE%\kcoder`, installs kcoder into its own Python environment, adds
the `kcoder` command to your PATH, puts **kcoder** in the Start Menu and on
the Desktop, and opens it. Pin it: right-click kcoder in the Start Menu, Pin
to taskbar. Files live in `%LOCALAPPDATA%\kcoder`, settings and keys in
`%APPDATA%\kcoder`.

**Linux.** The Mac command works the same way: kcoder goes into its own
environment in `~/.local/share/kcoder-venv` and the command into
`~/.local/bin`.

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

## The app

`kcoder app` opens kcoder in its own window (the Dock icon does the same);
`kcoder ui` opens it in a browser tab instead.

**Header**, left to right: the KCODER banner (click it for About), the
**sessions / background / stats / fun** tabs, a **search or run a command**
field (the command palette, ⌘K) and **+ new**. That is all the header ever
holds. Everything
informational sits in the one-line **status bar** at the bottom: daemon
status, active sessions, tokens and commits today, your Claude plan status
and the version. Each item clicks through to the right
place.

### Sessions

The sessions tab shows every live session as a **grid** of panes, or **1, 2, 3
or 4 sessions side by side** with the project sidebar. The `grid / 1 / 2 / 3 / 4`
picker above the sessions switches layouts (the palette does too). Drag a chat from
the sidebar onto a pane, or click the pane's name to pick one. Drag a pane by its
bar onto another to move it there (its menu has move left / right too); the moved
pane stays the selected one. The layout is remembered.

Every pane has its own input and trust picker, and a **chat /
terminal** toggle that renders the same session as a plain transcript.
The `$` button next to send (or "terminal here" in the palette)
docks a real **shell** under the chat, in the session's folder, in a grid
pane or a chat-view pane alike: the daemon's own pty through xterm.js, so
there is no Terminal window to open; ✕ or `$` again closes it. Voice input is the microphone button and "voice input" in the
palette.
**On a phone** (under 640 px wide, or the window squeezed that far) the
app runs one column: the sessions grid is a list of cards (the name, the
session's title on up to two lines, repo and branch, status and age), each
sized to its text however many sessions are open; a tap opens a session full
screen at its newest message (and it stays there through the keyboard rising
until you scroll up) with three controls at the right of its title: ⛶ hides
kcoder's header and status bar so the chat has the whole screen (tap again,
or close the session, to get them back), ⋯ opens a menu with everything the
pane's action row offers on the Mac (interrupt, a follow-up task, trust, the
view: chat, terminal, shell or preview, git status, pull, the worktree's
review, merge, PR and discard, preview, the instructions file, export,
archive), and ✕ in the corner closes it; the composer sits above the
keyboard, the status bar fits the active, token and commit counts beside the
plan button, the search field becomes a button that opens the palette,
dialogs run edge to edge, the sidebar and the 2, 3 and 4 pane layouts fold
away, and stats, the inbox, the mine and the games go single column; the
stats tables keep their name and token columns (the rest come back on a
wider screen) and the commits list is a card per commit with its subject on
two lines (tap for all of it). Add
the page to the Home Screen and it opens like an app; through the relay
the pairing rides in the page's URL, so add it from the page the QR code
opened (a Home Screen app on the iPhone keeps its own storage, apart from
Safari's).
Grid panes also cycle through a real **shell** (xterm.js in the session's
folder) and the **live preview** of a web project. Broadcast (⇶, with 2 or 3
panes) sends one prompt to every pane, handy for comparing models.

While a session works, a **live status line** shows what is going on:
`◐ Woobling… 4m 12s · ↑ 384k in · ↓ 4.8k out · thinking 12s · ctx 40% · esc
to interrupt`. The verb rotates (with a "long haul" set after ten minutes),
the time and token counts tick, the phase says whether it is thinking,
running Bash, writing or compacting, and the context figure turns
accent-coloured past 80%. Compacting, retries and approvals use plain wording.
Runs of three or more tool calls fold into one row ("▸ 15 tool calls (reading
files)") that expands on click and opens itself while a command is running.

Status is readable from across the room: working (orange), **waiting on you**
(pulsing border), done (green), **background job** (yellow: the turn is over
but a job the agent started is still running), **error**. An error shows a red note with a
**details** button (also on the sidebar badge, the pane status and the inbox)
that explains what happened, lets you **send the prompt again**, and copies a
report you can paste into a kcoder session to get it fixed.

The sidebar lists live chats only; projects with nothing running and archived
chats sit behind a "show N archived" link. Hover a chat and click its ✕ to
archive it in one click (undo is on the toast), press `e` to archive the
focused session, or click **archive N idle** at the bottom of the sidebar to
clear every chat that is not running, pinned, in a pane or the current one;
the palette offers the same per project. Right-click a chat to rename, pin,
archive, export or delete it. Transcripts are real text: select across
messages, ⌘C copies clean markdown, ⌘F finds in a session, the search field
in the sidebar searches all of them, and files dropped on a pane attach to
the prompt.

**Notifications.** Anything the daemon wants you to know (a handoff, a job
that failed, a session asking to use a connector, a deploy or CI failure,
the weekly limit) shows once as a small toast at the bottom right of the
app, or across the bottom of the phone's screen. Click or tap it, or swipe
it to either side, and it slides away; otherwise it leaves on its own after
five seconds (twelve when it carries an undo or an open button). Only one
shows at a time, so dismissing one reveals the next if more are waiting.
The same events reach Notification Center as kcoder notifications, with the
kcoder icon: the daemon posts them from the interpreter inside
~/Applications/kcoder.app rather than through Script Editor, so they are
grouped under kcoder in the Mac's notification settings. Without the app
bundle installed (`kcoder app --install` writes it) they fall back to the
plain AppleScript notification, which macOS labels Script Editor.

**Achievements.** The stats page keeps a badge wall: tokens (First Chair
10M up to Space Station 50B, Powder Day and Avalanche for a single day),
commits (Dropped In to Lifer, Double Digits and Ripper in a day), lines
(Bulldozer to Megaproject, Big Air, Marie Kondo, Clear-Cut), API
equivalent (Whale, Big Spender Day, Ten-K Club, Season Pass Paid Off, Fund
Manager, "paid for itself" 10×/50×/100× against the plan price in Settings),
agent time, sessions, streaks (Bluebird 7 days, Season Pass 30 days), habits
(Dawn Patrol, Night Shift, Long Haul, Three-Man Rope Team, Hands Off, Clean
Line, Diamond Hands, Gas Saver) and a few secret ones that appear once
earned, three of them from the conditions the daemon watches (below): a
powder day, a 10% bitcoin day and a session on a full-moon night. Every badge is backfilled from history with the day it was earned;
"next up" shows the three closest to unlocking with progress bars; the
Powder Day record (biggest token day) is earned again each time it is beaten.

**Share a session.** **export** on a pane (or `kcoder export <session>
-o chat.html`) writes one self-contained HTML page: title, project, branch,
model, dates, tokens, the whole conversation with markdown rendered, tool
calls and their output folded, the commits it made, secrets masked. It
needs no server and reads well in any browser, light or dark; send the file
or drop it in a PR. Markdown export is still there. In the app window every
export (session, transcript, stats CSV) goes through the macOS save dialog,
Downloads by default, then a toast with "Show in Finder"; in a browser tab
it is a normal download. The window itself only ever shows kcoder: a link
that would leave it (GitHub, a PR, a file) opens in your default browser,
and should it ever land on another page, a "back to kcoder" bar, Esc or ⌘[
brings the app back.

**Search across transcripts.** The sidebar box finds sessions as you type;
Enter (or ⌘K → search) opens the full search with filters: repo, date
(today, yesterday, 7 or 30 days) and who said it (you or kcoder). The query
takes words, `"phrases"`, `repo:name`, `since:2026-10-01`, `until:…`,
`date:yesterday` and `who:me`. Every hit opens the session at that message.
`kcoder search <query> [--repo] [--since] [--who]` in a terminal.

Keys, deliberately few: <kbd>⌘K</kbd> palette (everything else is in there:
new session, inbox, next item waiting, layouts, the views, voice, terminal
here, split, pop out), <kbd>⌘,</kbd> settings, <kbd>⌘F</kbd> find in a
session, <kbd>⌘A</kbd> select the transcript, <kbd>esc</kbd> back to the grid
or interrupt the focused session, <kbd>↩</kbd> send and <kbd>⇧↩</kbd> newline,
<kbd>↑</kbd>/<kbd>↓</kbd> prompt history, and the browser's own copy, cut,
paste and select all. The list sits under Settings.

**Screenshots in a message.** Paste (⌘V) or drag images into any session
composer or the task composer, several per message. Thumbnails appear
above the input: click one to view it, ✕ removes it. Oversized Retina
screenshots are scaled so the long side is 1568 px (what the model is
served anyway: a 2x screenshot of a 1440-wide window lands at 1x, text
intact; screenshots stay PNG, photos become JPEG). The images are saved
with the session (`uploads/` in its folder), show as thumbnails in the
transcript after a resume or restart, and reach Claude Code as real image
blocks. If the session's model cannot take images (DeepSeek, Qwen, GLM,
MiniMax, most Kimi models) a warning sits under the thumbnails and the
send asks first instead of failing quietly.

**Voice input.** The microphone button in the composer dictates into the
message; the words land in the input for you to edit, and nothing is ever
sent by voice. Click to start and stop, hold the button to talk, or pick
"voice input" in the palette. In the
app window the Mac's on-device speech recognition does the work (the audio
never leaves the machine; the first use asks for microphone and speech
recognition permission), biased towards your repo and branch names and
common dev terms. In a browser tab the Web Speech API is used instead. On
the phone the same microphone button works in the browser.

**Deploy status per repo.** A repo with a wrangler.toml / .json / .jsonc,
a railway.json / .toml or a supabase/config.toml gets a deploy chip in its
pane header and a dot on its sidebar project: live, building or failed with
the time of the last deploy. The state comes from the provider CLIs you are
already logged into (`wrangler`, `railway`, `supabase`), through listing
commands only: kcoder never triggers a deploy. It refreshes shortly after a
turn in that repo (a push usually starts a build), every five minutes
otherwise, every minute while something builds; the chip opens the list of
targets with site and dashboard links and a refresh. **Open in session**
loads what the CLI knows about a failed deploy (Railway build and deploy
logs; the deployment record and dashboard link for Cloudflare and Supabase,
whose CLIs expose no build log) into that repo's session so the agent can
fix it; the fix is committed, never deployed from there.

**Session timeline.** The timeline (from the pane's ⋯ menu, or the command
palette) shows a scrubber under the header, one mark per turn: height is the turn's tokens, blue means it
changed files, red means it hit an error; hover for tools, files, errors
and tokens. Click a mark to jump the transcript there and open the diff of
exactly that turn (the checkpoint before it against the one before the next
turn, or the worktree now for the last turn), with ← → to walk turns, a
file list, and **undo to here** through the existing checkpoints. Filters:
all, files, errors.

**kcoder Wrapped.** Every Monday the past week's card, on the 1st the past
month's, shown once when the app opens (also from the stats page: this week
so far, last week, this month so far, last month, and an archive of every
card kept). Tokens, lines added and removed, commits, sessions and agent
time, top repo, longest session, biggest commit, API equivalent with the
"plan paid for itself" multiple for that period's share of the plan price,
badges earned in the period, the most-shown working verb, one fun
equivalent, and the period's days as bars. **save PNG** draws the card
with the brand tokens and the KCODER banner and saves it through the save
dialog; **check on stats** opens the stats page on exactly that date range
(the stats page now takes any from / to range, and export CSV follows it),
so every number can be compared.

**Where we left off.** Opening a session that sat idle for a day, or any
session after the app restarted, shows a small recap card at the top of its
chat: a header line with how long ago the session was active and the branch
state (uncommitted files, unpushed commits, the PR and its checks, for a
session in a repo), then a few short lines on what was done and every item
still next: when the session left a set of decisions, questions or steps
waiting on you, each one is listed by name rather than counted ("show all"
opens a long list to its full height); a research, writing or reading session gets the same
recap of its sources and findings, not only code. Clicking the
title folds the card to its header line, and it stays folded until clicked
again. The recap is written by a cheap model (Haiku on your plan, no tools)
and cached; it is only written again when the session has new activity. ✕
dismisses it, ↻ rewrites it, `/recap` shows it any time (`/recap new`
rewrites). The chat itself stays pinned to the newest message: when the
recap card appears, the composer grows or an image finishes loading, a chat
that was at the bottom goes back to the bottom on its own. While a session
is working, every chat (the wall, the split view, the phone) follows its
newest output however far up you were, so you can read along; scroll up
while it works and it stays put until the next turn starts (you send a
prompt, or the session goes idle and starts working again). An idle chat
only moves when you are already at the bottom, and "jump to latest" shows
once you have scrolled up and something new arrived.

**Customize.** Click the kcoder logo, then Customize (or the command
palette): the theme (dark, light, follow the system), the style (classic:
dense, monospace, square corners; rounded: Poppins, soft corners and a
little more room; montserrat: Montserrat, a geometric sans with crisp
corners and a little tracking on labels; in both, code and the terminal
stay monospace), the
background and the accent (six swatches each per theme, or any colour;
surfaces, lines, code blocks and the banner gradient follow), the density
(comfortable or compact), the text font and size, and the conditions
accent with its live readings. All of the look is per browser. The day
(weekday and date) sits at the right of the status bar; click it for the
moon calendar.

**The inbox.** Everything waiting on you is one list: approvals, questions,
changes to review, errors. It opens from the palette ("approval inbox"); there
is no button for it in the header, since with the default trust nothing waits
for an approval. "Next item waiting on you" in the palette shows
the next one; yes / no on a pane answers it and the next comes up by itself.
In the inbox: <kbd>↑</kbd>/<kbd>↓</kbd> move, yes / no answer and the
selection moves on, <kbd>↩</kbd> opens a question, the changes view or the
error details, and an "approve all" button answers every approval at once.

### Background

The **background** tab is the one place to see what is running: every
session that is working right now with the tool call it is on (`Bash: npm
test`, `Edit: app.js`), the **subagents** it has sent out (a Claude Code
`Task` that is still open, with how long it has been at it) and the turn's
elapsed time, with an interrupt button; every **background job** (`kcoder job
run -- <command>`, see Automation) with its session, status, time, an output
button (the same log and stop button the pane shows) and a stop; and any dev
server a session has up. Click a session's name to open it. The page only
changes when something does, so a click never lands on a rebuilt button, and
the times tick by themselves. The status bar shows `▶ 2 jobs · 1 agent` while
anything runs and clicks through; `/background` and the palette open it too.

Agents and commands Claude Code sends off in the background (run in the
background, so its turn ends while they work) are listed too: under their
session with how long they have run, how many steps they have taken and the
one they are on, read from Claude Code's own transcripts. Click one (or an
agent working inside a turn) for its whole workflow: what it was asked, every
note it wrote and every tool call it made, oldest first, with a count per
tool; open a step for its input and what came back (long results are cut in
the middle), or expand them all. It stays live while the agent runs, the step
it is waiting on marked. A command shows its output instead. The session stays
yellow ("2 IN THE BACKGROUND") with a chip per agent until they finish, and a
finished one shows as done for an hour.

When Claude Code sends an agent or a job off in the background and ends its
turn ("I'll report back when they finish"), the report it writes once the
work is done lands in the chat as a turn of its own, under "background work
finished · Claude is reporting back", and the phone gets the finished push. A
message sent while that report is being written waits for it and then gets
its own answer. The session's Claude Code stays up while its background
work runs (and at least three hours after starting it), so a long agent still
has somewhere to report.

### Skills

**Skills** are custom agents kcoder hands to Claude Code with every turn
(`claude --agents`). kcoder bundles a marketing set from the MIT-licensed
[agency-agents](https://github.com/msitarzewski/agency-agents) collection,
adapted for kcoder (`kcoder/agents/`, see its ATTRIBUTION.md): the **Reddit
Community Builder** (`/reddit`), **App Store Optimizer** (`/aso`), **TikTok
Strategist** (`/tiktok`), **Instagram Curator** (`/instagram`), **YouTube
Video Optimizer** (`/youtube`), **SEO Specialist** (`/seo`), **Growth
Hacker** (`/growth`) and **Community Builder** (`/community`). In a chat,
type the command with what you want (`/reddit plan a month on r/NewSkaters
for this app`) and the turn asks Claude Code for that agent; with nothing
after it the agent reads the project's CLAUDE.md and README and proposes
where to start. You can also just ask for an agent by name. Each one is told
to ground its advice in the project it is opened on, to answer in the chat
unless asked to write files, and never to post, buy ads or create accounts:
you publish. `/skills` (also in the palette: *skills*) lists them with an on /
off switch each, an **ask in this session** button that puts the command in
the prompt, and **add a folder of agents** for your own `.md` agents in the
same format (frontmatter with `name` and `description`, then the prompt; an
`alias` line gives it a slash command). Skills that are off are listed in
config.json under `skills.off`, folders under `skills.dirs`. A change applies
from the session's next turn.

### Inbox, stats, settings

- **Inbox** (⌘K → approval inbox): every pending tool approval and every
  session waiting for an answer, from all sessions, in one list. Yes / no
  answer, "approve all" approves all. Sessions in error show here too, with
  details.
- **Stats**: pick the period at the top (today, 7, 30 or 90 days, all
  time, or any single day from the date picker, the daily table or the
  calendar) and every number on the page follows it, with today, 7-day,
  30-day and all-time figures alongside: tokens, lines of code
  (added, removed, net, files), commits, sessions, active agent time and an
  API-equivalent estimate of what plan usage would have cost; daily token and
  lines charts; breakdowns by model (aliases merged, with fresh input, cache
  reads and writes, hit rate, lines and tokens per line), provider and
  project; top sessions; an activity calendar with streaks; an hour-of-day
  heatmap; parallelism, time waiting on you, tool usage with failure rates,
  session health, records; and every commit made from a session with a GitHub
  link. Every table sorts by column; **export CSV** saves the daily table for
  the range on screen, one row per day (zeros on quiet days, money in
  cents), as `kcoder-stats-<date>-7d.csv`. Commits are
  detected from local git, so it works offline and for private repos. At
  the top, the **weekly plan limit** meter: used, reset time, how much of
  the week has passed, the pace and forecast, plan tokens per day of the
  window, the 5-hour window, and whether the quota shift is active. When
  Claude Code reports a weekly Fable limit, the meter (here and in the
  status bar, `fable wk`) follows that one, with the all-models week as a
  row under it; the quota shift still goes by the all-models week. Every
  window is updated on each turn from Claude Code's per-window report, so
  a meter falls back after its limit resets. A
  **just for fun** card lists the working verbs shown most this month, the
  period as something you can picture, the secret badges earned and a link
  to the latest Wrapped card and to the token mine.
- **Fun**: the **token mine**, a clicker. Click the KCODER banner for
  tokens and spend them on agents that mine on their own (Haiku intern,
  Sonnet builder, Opus architect, a second pane, a worktree, a cron
  schedule, the task queue, the fleet) and on fifteen upgrades in two
  chains that unlock one at a time (seven for the agents, prompt caching
  to the singularity, that multiply every agent; eight for the hand,
  mechanical keyboard to a thousand hands, that multiply clicks or add
  seconds of the mine to each), with a ×1 / ×10 / ×100 / max buy amount on
  the agents card and a "buy all affordable" button on the upgrades
  (unaffordable ones say how long they take at the current rate). An agent
  kind with a thousand hired gets an **unlock**: every one of them mines
  twice as fast, and again at every hundred more (1,100, 1,200...) with no
  last one; the agent's row says which unlock it is on and where the next
  lands, a toast marks each, and a release takes the unlocks with the
  agents. Fast clicks in a
  row build a combo up to ×5. Surprises pop up now and then in the part of
  the tab that is on screen (a free retry, a prompt cache hit, a rate limit
  lifted, the intern's stash): click one before it goes for a lump of tokens
  or a timed boost. Milestones (first hire, a million mined, night shift,
  well rested...) each add 2% to the mine for good, and once a million
  tokens have been mined all time you can cut a release: agents, upgrades
  and bank reset, stars stay, +10% each (one star at a million, ten at a
  billion). Three **sprints** a day and a hard one that triples a goal and
  its pay, new at midnight, plus one sprint for the week paid five times
  over (click, mine, catch, hire, buy an upgrade, pay in real
  turns, commits or tokens, a ×5 combo, a hundred agents in one go, cut a
  release, cut one inside your best time...). Goals scale with how much you
  usually do in a day and with the run, and every sprint pays a share of the
  stars earned on the current listing (0.4% per unit of weight, so a clean
  day pays about 2% at any size, never under a star); a day with all three
  regular sprints done extends a streak, the hard one on top makes a perfect
  day. Stars also spend in the **star shop**: a star goes for good, and its
  10% with it, for a permanent perk (head start, an away cap up to a week, a
  wider combo window and a ×6 cap, luckier surprises and longer boosts, real
  work paying double, the cron clicker, procurement that buys upgrades on
  its own, one upgrade that survives releases, bulk licensing and volume
  pricing that cut upgrade and agent prices, sponsors and the trophy case
  that raise what each star and milestone is worth, and the daemon, Mythos,
  the software factory, the founder and the board as a ninth to thirteenth
  agent), for a perk with no last level (VPs of engineering at +25% to every
  agent each, ergonomics at +25% per click, the release party for commit
  bonuses, onboarding for a bigger head start; each level costs twice the
  one before and never under 2% of the stars earned on the listing), for a
  funding round (the agents run ×2 until the next release, priced at 5% of
  the stars held and doubling within the run) or a bounty (the first open
  sprint counts as done for twice its pay), or for a change to kcoder itself
  (gold, neon, matrix, amber, monochrome and rainbow banner skins, naming
  your agents, confetti when a session commits, a status bar pet with a
  cat, a dog, a bear, a duck, a dragon and the table flipper, and pirate,
  Victorian or Minecraft working verbs). The shop is a grid of tiles, each
  the name and the price (and the level for a perk with levels) with what it
  does as the tooltip and in the confirm; what is owned folds into one line.
  With a thousand stars held you can **go public** as KCDR: every star held
  becomes shares with a 25% first-day pop (more with a secondary offering),
  and from then on the exchange card runs a market. Shares have a price in
  stars; shares × price is the market cap, and every star of it lifts the
  mine like a star held does, in full, so a listing never makes the mine
  weaker. The price drifts up on its own, jumps for good on every real
  commit and release and on clean sprint days, and news (an analyst
  upgrade, a short report, an earnings beat, a letter from the regulator,
  meme stock Monday, a flash crash, a short squeeze...) knocks it about for
  ten minutes or so before it fades: buy the dips with stars, sell the pops
  for stars to spend in the shop, at a 1% spread. The card shows the quote
  and the day's change, an hour of tape, the cap, your cost basis, the high
  and the change since listing, and buy and sell buttons for 1, 10, 100 or
  all. Shares also buy what stars cannot (the acquirer, the regulator, the
  AGI and the open-source fork as a fourteenth to seventeenth agent, an
  analyst who shows the fair value, a prime broker who narrows the spread,
  index inclusion for a faster drift, investor relations for bigger commit
  jumps, volatility, the hype machine, dividends that pay 1% of the cap per
  level on every clean day, a second wire, the buyback and the prospectus).
  Stars, releases and the release star count start over on the new
  listing, and from then on stars held past a thousand lift the mine by
  their square root rather than in full; the rank, the milestones, the
  real-work counters and everything from the shop stay. A later listing
  turns the stars held into more shares at the market's price, with the pop
  again on the stars earned on that listing. The ledger card is a grid of
  twelve figures (stars, rank, releases, the run, tokens, clicks, the best
  combo, real turns and commits, surprises) with the release button, and
  keeps the last six runs under it.
  Milestones come in families that always have a next chip (every
  thousandfold of tokens mined, releases, commits, turns, clicks, stars,
  sprints, streaks, perfect days, weeks, listings, shares, trades, the
  share price since listing, the market cap and agents). Click a milestone
  chip for its popup: what it takes to unlock, a progress bar with the
  count so far against the target (340 of 1,000 clicks, 45 of 100
  sprints, 17 of 17 kinds of agent), what it pays once earned, and the
  next one in its family. The mine can be
  beaten: seventeen agents and fifteen upgrades, and hiring every agent
  with every upgrade bought earns the "beat the mine" milestone (the total
  family still runs on past a vigintillion by powers of ten). Every count
  shows its digits up to a trillion and reads as words from there (4.52
  quadrillion, 1.34 sexvigintillion, on up to a centillion, which is past
  what a number can hold), never as 1.34e80 or forty digits, and the long
  words wrap inside their buttons and cards so the page keeps its shape.
  The rank (token miner, foreman, pit boss, token baron... the multiverse,
  the omniverse, the simulation, the heat death, the reboot and on by
  powers of ten) follows stars ever earned over every listing, with a
  public-company rank (listed, small cap... too big to fail) from the
  market cap, and shows on the stats page and the Wrapped card. A one-line wire
  under the banner reports what the agents are up to, by name if you have
  named them. Real work feeds the mine:
  every finished turn in any session pays its output tokens into the bank
  and every commit made from a session pays a bonus of a minute of mining.
  The mine keeps going for up to eight hours (a week with every longer
  shift) while the tab is away; progress lives in the browser and is
  mirrored through kcoderd so the app window and a browser tab share one
  mine.
- **The arcade**: the fun tab is a hub with a sub-tab row, the mine first
  and a game per tab after it, each game in its own file. **2048**: join the
  tiles, reach 2048, keep going; arrows, WASD or HJKL to move, U for one of
  three undos a game, N for a new game, a swipe on a phone; the board
  survives a reload. The tiles climb the kcoder palette from the blue tints
  through the accent, the working orange and the yellow to the green at
  2048 and the logo gradient past it. The games pay into the mine: the first
  1,024 in a game pays half a sprint unit of stars, a 2,048 one, a 4,096 two
  and so on, a new best tile pays the same again, and the mine's milestones
  count the first game, the best tile (2048 to 32768) and the best score
  (five figures to a million). Games, wins, best score and best tile sit on
  the stats page next to the mine and travel with the mine's save.
  **Mahjong solitaire**: clear the board two matching free tiles at a time
  (a tile is free when nothing lies on it and its left or right side is
  open; any season matches any season, any flower any flower). Three
  difficulties, each with its own layouts and tile set: **easy** is 72 tiles
  of two suits on the garden, steps or cross, **medium** 108 of three suits
  on the ridge, plaza or tower, **hard** the whole set of 144 on the classic
  turtle or the pyramid, fortress, bridge or arena; a smaller board has
  fewer kinds, each four deep, so matches come easier. Every deal is built
  in reverse removal order so it can always be cleared; the **daily deal**
  is the same all day. A wrong pick flashes red: a blocked tile on its
  own, or both tiles of a pair that does not match (the selection then
  moves to the new tile). H hints a pair, U undoes (free, but
  noted), S shuffles the rest for a 60-second penalty, N deals again; a
  timer, tiles left and pairs free sit above the board, which scales to a
  phone. A cleared board on medium pays a sprint unit of stars into the
  mine, easy half that, hard double; the daily deal pays twice, a new best
  time on a layout a unit more; the mine's
  milestones count boards cleared (one to 250) and daily deals (one, a
  week, a month). Deals, boards cleared, best time and daily deals show on
  the stats page next to the mine.
- **Settings** (⌘,): sound, default trust, model routing, effort,
  auto-publish, CI auto-fix, handoff, the plan price, daily spend cap, the
  weekly plan limit (token
  limit, reset day and hour, quota shift), plus links to your Claude plan,
  providers, GitHub and the phone, the short list of keyboard
  shortcuts, updates, restart and uninstall. About (banner click, or the
  macOS menu) shows the version and credits, with buttons for settings and
  customize.
- **Customize** (the kcoder logo, then Customize): theme, style, background
  and accent colours, density, text font and size, and the conditions
  accent (below) with what each source last read.
- **Conditions**: an ambient accent on the header that reflects real
  conditions, never covering anything. Fresh snow at the nearest mountain:
  kcoderd finds the Mac's city from its public IP (ipinfo.io, then ipapi.co,
  then ipwho.is; no key, and the IP itself is never kept) and reads the snow
  at the nearest of some 370 bundled ski areas within 300 km (Snowbird from
  Salt Lake City, Mt Lemmon from Tucson), so the mountain follows you when
  you travel; farther from any ski area it reads the snow where you are. A
  VPN puts you where the VPN exits. Turn "Nearest mountain to this Mac" off
  under customize to pin a place instead (Alta by default; the name and lat,
  lon are there too). When the last 24 h had an inch or more, a faint
  ridgeline appears under the header with a snow cap, light falling snow
  (more for a bigger dump) and a tag like `8" fresh at Alta`. Bitcoin: a 5% day either way puts a
  `₿ +6.2%` badge on the ridgeline. The moon: on
  full-moon nights, dark mode gets a small moon over the ridgeline and
  slightly cooler tones. One condition shows at a time, snow first, then a
  big bitcoin day, then the moon. The readings themselves (the inches, the
  bitcoin move, the moon's phase) sit at the right of the status bar every
  day as three separate items, so a quiet day with a plain header still
  shows they are coming in. Each opens its own view: the snow item shows
  the mountain, the last 7 days and the next 7 with the snow, all
  precipitation and the high and low; the bitcoin item the price, the 24 h
  move and the week's daily closes; the moon item tonight's phase, the next
  new moon, quarters and full moon, and a month calendar with a glyph per
  night (‹ › move months); click any night for its phase, how lit it is,
  how far into the cycle it sits and the next full or new moon from there
  (the status bar's date opens the same calendar). Customize is a button at the foot of each. The daemon reads Open-Meteo and CoinGecko (Binance
  as the fallback; all free, no keys) every 30 minutes, through certifi's
  certificate bundle and, if that is refused, the system's own trust store
  through curl, so a Mac whose python.org Python has no certificates (the
  "certificate verify failed" error) still gets its readings; a failed read keeps
  the last one, and a reading older than 12 hours counts as nothing, so an
  offline laptop fades back to the plain header by itself. One master
  toggle and one per condition; with reduced motion on, nothing moves (the
  snow sits still). `KCODER_CONDITIONS=off` turns the reads off for the
  daemon.

### Multi-monitor

Open the app in several windows and use the pin button on panes to pin them
to that window; a window with pins shows only those sessions.
`?pin=name1,name2&view=wall` in the URL does the same for bookmarks.

## Working safely

**Trust levels** per session: `auto` (never ask; the default, change it in
Settings), `write` (shell commands ask), `read` (writes and shell ask), `none`
(everything asks), `dry` (dry run). Approvals appear on the pane, in the
inbox, and on your phone if you set that up.

**Dry runs.** With trust `dry` the agent reads the repo and runs read-only
commands, but every write, edit or state-changing command comes back
unexecuted, and its reply carries the plan and the exact change as `diff`
blocks. Claude sessions run in Claude Code's plan mode. The pane shows a
**dry run · do it** chip: click it when the plan looks right and the session
switches to your default trust and carries the plan out. Pick dry run in the
new-session dialog, the trust control on the pane, or `/trust dry`.

**Worktrees.** Every session in a git repo works on its own `kcoder/<name>`
branch in its own worktree, so parallel sessions on one repo never touch each
other's files (uncheck "worktree" in the new-session dialog or pass
`--no-worktree` to work in place). A folder that is not a repo yet gets
`git init` and an initial commit. Work gets back to the main branch through
**merge** (`--no-ff`, aborts cleanly on conflict) or **open PR** (pushes and
creates a **draft** PR with a description written from the session's work);
**discard** deletes the worktree and branch. Archiving a session commits its
work as a checkpoint on the branch; resuming recreates the worktree.

**Diff review.** The **changes** view shows everything the session changed:
accept, reject (undone in the worktree) or edit each hunk, then **approve**.
The review policy (⌘K → set review policy, or `review_required` in
`~/.config/kcoder/config.json`) says when approval is required: before `push`
(default; covers merges and PRs even with trust `auto`), before every
`commit`, or `none`. It is enforced by git hooks in every worktree, so it
applies to the agent's own `git push` too. When the agent pushes something
you have not approved yet, the push waits: a **git push** request appears on
the pane, in the inbox and on your paired phone ("push to origin: 2 commits
(+129/-5): …") with **review changes**, **approve** and **decline**. Approve
within about 90 seconds and the push goes through; later than that the push
stops, the request stays in the inbox, and when you approve it kcoder tells
the session to push again (or that it was declined). Approving in the changes
view answers a waiting push too.

**Checkpoints and undo.** Before every turn the worktree is snapshotted
together with the conversation position. **↶ undo to here** on any of your
messages restores both: files go back, later commits on the branch are
undone, the conversation is cut there.

**Secrets.** Every commit and push in a worktree is scanned for API keys and
tokens, private keys, wallet seed phrases, `.env` and credential files. A hit
blocks with a message naming the file and line, secret redacted. False
positives go in `.kcoder/allowlist`. Detected secrets are masked in
transcripts and exports too.

**Plan only, never credits.** Claude sessions run on your Claude subscription
and nothing else. Before every turn kcoder checks that Claude Code is signed
in with your Claude account (not an API key or a cloud account) and strips
`ANTHROPIC_API_KEY` and friends from its environment. When Claude Code
reports a reached limit, or a turn switching to extra-usage credits, kcoder
stops the turn at once and remembers that limit until it resets (per model,
so Opus keeps working when the weekly Fable limit is used up). It never
retries onto an API key. The status bar shows how much of the plan is used
(`plan 5h 23% · wk 41%`, from the utilization Claude Code reports on every
turn; it turns amber at 80%), `plan limit` or `connect Claude`; click it for
every limit with its reset time, the share each session used (the increase
seen during its turns, approximate when sessions run in parallel), and to
reconnect or clear a limit you reset yourself. Each session's pane and
sidebar row show its own share.

**The plan's own model by default.** A Claude session in the app starts on
**default**: kcoder sends Claude Code no model flag, so it picks the model
exactly as it does in the terminal (the plan's default, or the `model` in
your own Claude Code settings) and keeps its own plan management, such as
moving to Sonnet partway through a Max window. The pane shows which model it
picked ("default → opus-4-8") and the usage log records that name. To
switch, type **/model** in a chat: the list of every provider's models opens
right above the message box, with the current one marked. Click one (or tap
it on a phone), or move with the arrow keys and press Enter; typing after
`/model` narrows the list, so `/model sonnet` and Enter still works, and a
name that is not in the list (`/model deepseek/deepseek-chat`) is used as
typed. `/trust` and `/panes` list their choices the same way. "Model" in the
pane's ⋯ menu and "switch model" in the palette open the same list as a
dialog.
`/model default` goes back to the plan's choice. A pinned model (`opus`,
`sonnet`, `haiku`, `fable`) never steps down, so it uses more of a plan than
default does; it stays pinned, across kcoderd restarts too, until you switch
again or it runs out, when the error offers **use the plan's default model**.
The terminal client's `/model` and `kcoder --model NAME` do the same.
**Effort** (Settings, `medium` by default) is passed to every Claude turn as
Claude Code's `--effort`: `low` for the quickest answers, `high` for hard
tasks, `default` to leave it to Claude Code. In a terminal: `kcoder login` and `kcoder
plan [--clear]`.

**Weekly plan limit meter.** The status bar's `wk` item shows the week's
plan allowance: a bar with the percentage used and a tick where the week
is now, the reset time, and when the forecast says you hit the limit ("hits
limit Fri 11 AM"); the stats page has the full meter. The number comes
from Claude Code's own reports when it has made one this window ("from
Claude Code"); otherwise it is an estimate from plan tokens since the
reset against a weekly token limit you set in Settings, with the reset
weekday and hour (labelled "estimate"). The forecast is linear and counts
as reliable after six hours of the window or a fifth of the limit. Toasts
and a notification warn once per window at 75% and 90%. **Quota shift**
(Settings, on by default): while the forecast says the limit runs out
before the reset, small turns in sessions on the plan default or pinned to
the provider's big model run on the cheap tier instead (Opus → Sonnet); the
status bar shows "⇣ cheaper models" the whole time it is active and each
shifted turn says so in the transcript. Sessions on `auto` already route
that way.

**Long-running work.** Shell commands get ten minutes (up to an hour when
the model asks). For anything longer, the agent runs `kcoder job run --
<command>`: kcoderd starts it in the session's folder as a background job,
the pane shows it with live output and a **stop** button, the agent gets the
output back when it finishes, or, if it has moved on, a message with the
result and the last lines of output when the job ends. While a job runs
after the turn, the session's dot, border and sidebar badge are yellow
("job running") rather than the idle green. `kcoder job ls / tail
/ wait / stop` work from the session's shell. Jobs do not survive a daemon
restart; the pane marks them lost.

**Connectors.** The Claude plan dialog (the Claude button in the status
bar) lists every MCP server Claude Code knows, the claude.ai connectors
(Google Drive, Gmail, Calendar, Linear...) and servers added by hand, each
with its health: connected, needs sign-in on claude.ai, or failed. "Manage
claude.ai connectors" opens claude.ai's Settings › Connectors, where a
connector is turned on or signed in again; "Add a server by URL" adds an
MCP server of your own (`claude mcp add --transport http`, user scope), and
a server added that way has a remove button. A new session picks up the
change; a running one keeps the connectors it started with.

**Connector approvals.** Claude sessions can use the connectors on your
claude.ai account (Gmail, Calendar, Drive, Linear and whatever else you have
connected). Reads run by themselves. Anything that sends or changes (an
email, a calendar event, a Drive file, a Linear issue, a paid generation)
waits for your approval first, with the exact call shown ("Gmail · send_email:
to=sam@example.com, subject=…") on the pane, in the inbox and on your phone.
Approve within about four minutes and it goes through; otherwise the agent is
told to wait, and a later approval lets the same call through without asking
again. Unknown connector tools ask. Off switch: ⌘K → toggle connector
approvals (`connector_approvals` in the config file).

**One `claude` process per session.** A Claude session keeps its `claude`
process up between turns and hands it each new message over stdin, so the
claude.ai connectors stay connected and a turn starts warm. (Starting a
fresh `claude --resume` for every turn, as kcoder once did, had the model
told every turn that the connectors had disconnected, then that they were
back, because Claude Code brings them up without waiting for them.) The
process is replaced when the model, effort, trust level or system prompt
changes, when the history is cleared or rewound, if it died, or after 30
minutes without a turn; `kcoder daemon stop` and archiving a session end it.

**Daemon security.** `kcoderd` can run shell commands, so it treats every
other app and web page on the machine as hostile: the CLI talks to it over a
user-only Unix socket, the app over `127.0.0.1` only, with Host and Origin
checks, `frame-ancestors 'none'`, and a per-install token
(`~/.local/share/kcoder/token`, mode 600) on every connection. API keys are
never written to logs or history.

**Session templates.** In the new-session dialog, **save as template**
keeps the repo, provider, model, trust, first task, follow-up queue and
worktree choice under a name. Starting one is a click: pick it in the
dialog, or ⌘K and `start: <name>`, or `kcoder start <name>` in a terminal
(`kcoder start` alone lists them). Templates live in `config.json`.

**Per-repo instructions.** Every turn loads the repo's `KCODER.md`, plus
`AGENTS.md` and `CLAUDE.md` when present. The pane header shows which file is
active; click it to edit or create one.

**Rules in plain English.** Bullet lines in those files that read like a
rule are enforced as checks, not just read by the model:

- `never touch migrations`, `do not change src/legacy/ or *.lock files`:
  no write, edit, commit or push touches a matching path.
- `only change files under src/ and tests/`: writes anywhere else are
  refused.
- `never commit .env files`: matching files cannot be staged or pushed.
- `never run git push --force`, `do not run rm -rf`: shell commands
  containing that text are refused.
- `run the tests before committing`, `run npm run lint before pushing`: the
  command runs in the git hook and a failure blocks the commit or push
  ("the tests" resolves to `npm test`, `pytest`, `go test`, `cargo test` or
  `make test`, whichever the repo has).

A refusal names the rule and the file so the agent explains instead of
retrying. The checks run in kcoder's own tools, in Claude Code's Edit, Write
and Bash tools, and in the worktree's git hooks. The instructions dialog lists
every rule it understood and what it does; the pane chip shows the count.

## Automation

- **Morning brief**: the first time you open kcoder each day it shows what
  every session did since yesterday (what you asked, its last reply, commits
  with files and lines, PR and checks, running jobs) and what is in review
  (changes, open PRs with their checks), plus your plan usage. Every item
  opens the session. Any time: ⌘K → brief, or `kcoder brief` (`--since 72`
  for three days); **copy** gives it as markdown.
- **Auto-fix on CI failure**: kcoder polls the checks of every open PR a
  session opened. When one goes red, it fetches the failing job's log
  (`gh run view --log-failed`) and sends it to that session with "fix the
  cause, run the tests, push to the same branch". The push goes through the
  usual review gate, so the fix lands in review, not straight on the PR.
  Once per failing commit, at most three rounds per PR; off switch in
  Settings.
- **GitHub issues in**: paste an issue URL (or `owner/name#123`) as a task,
  or as a new session's first message. kcoder reads the issue (`gh` when
  signed in, the public API otherwise), writes the task from its title, body
  and labels, and defaults the repo to the issue's. The session shows an
  issue chip; the PR it opens is titled after the issue, starts with
  `Closes #123`, and the issue gets a comment with the PR link, so GitHub
  closes it when the PR merges.
- **Model routing**: a session or task on **auto** gets a cheaper model for
  small turns and a stronger one for large work (`sonnet` / `opus` on your
  plan). A turn is judged by its own prompt (length, several files, words
  like refactor or migrate), never by how long the conversation is, so a
  short follow-up in a long session stays on the cheap tier. Claude
  sessions in the app are on **default** (the plan's own choice, above),
  not auto; `auto` is for the other providers and the terminal client.
- **Fallback**: on a rate limit or outage the turn moves to the next
  configured provider, never from your Claude plan to a paid API key, never
  to a paid provider once the daily cap is reached.
- **Live preview**: for web projects the pane's ▶ view starts the dev server
  inside the session's worktree on its own port and shows it in the pane;
  PRs of web projects get desktop and mobile screenshots.
- **The phone**: kcoder itself on your phone, every session and all, with
  nothing to install there. Opt-in (Settings › Phone, or "phone" in the
  palette). Your Mac opens no port: `kcoderd` keeps one outbound websocket
  (the tunnel) to a relay (`relay/`, a Cloudflare Worker; the default is the
  one Kyle hosts, or deploy your own; the host name alone will do, https
  is added), and the phone opens the relay's
  `/m/<install>/` page, which is kcoder's own web app served through that
  tunnel, in the phone layout. Pairing is a QR code whose URL fragment
  carries the daemon token and a 256-bit key; every frame between the phone
  and the Mac is sealed with AES-GCM under that key, and the relay only ever
  sees the key's hash (the relay token a phone shows to be let through), so
  it carries bytes it cannot read. "New key" cuts every phone off until it
  scans again; "turn off" leaves the relay. If the dialog says "not
  connected", a phone sees "your Mac is offline" until kcoderd's outbound
  websocket to the relay is up: the dialog shows the error, has a "retry
  now", and the daemon log says why (a firewall or proxy that blocks
  websockets, or a websockets package older than 13). On the phone, Settings › Phone
  allows push notifications (on iPhone after Share › Add to Home Screen):
  a push arrives when a session asks for an approval or finishes while the
  app on the Mac is closed, and tapping it opens the inbox or the session.
  The status bar on the Mac shows 📱 with how many phones are on.
- **Keep awake with the lid closed**: a MacBook sleeps when its lid
  closes, and an asleep Mac runs nothing, so the sessions stop and the
  phone says the Mac is offline. The phone dialog's "keep this Mac awake
  with the lid closed" picks off, while plugged in, or on battery too (down
  to 20%). The first time, the Mac asks for its password to add one rule,
  `/etc/sudoers.d/kcoder-awake`, that lets kcoder run `pmset -a
  disablesleep 0` and `1` and nothing else; kcoderd then holds sleep off
  while the setting asks for it, checks the power source every 30 seconds,
  lets go when it is unplugged (while plugged in) or the battery reaches
  20% (on battery too, with a push to the phone), and puts sleep back when
  kcoderd stops, and a small guard process does it if kcoderd crashes. The
  screen still turns off with the lid closed. A closed Mac on battery gets
  warm in a bag: leave it on a desk. The status bar says ☼ awake while it
  holds, the phone's status bar shows the Mac's battery when it is
  unplugged, and "remove the rule" in the dialog takes the rule out again
  (the Mac asks for its password). A `disablesleep` set by hand is left
  alone. When the Mac does sleep, the relay notices within a minute (the
  daemon beats every 20 seconds) and the phone's page says how long the
  Mac has been offline; on waking, kcoderd reopens the tunnel within a
  few seconds instead of waiting out its retry timer.
- **Daily spend cap**: sessions on paid API keys pause when today's spend
  reaches it. **Automatic handoff**: when a prompt reaches `compact_at`
  tokens (150k) the session writes a handoff summary (goal, what changed
  where, decisions, state, next steps) and continues as a fresh session in
  the same worktree and branch, with the pending message and the queue moved
  over; panes follow, and whatever you were typing (text, paste chips,
  images) stays in the box; the old session is archived with a link
  forward. Every summary stays readable: the **summary** button on the
  handoff notes in both sessions, or `/handoffs` (`/handoffs all` for every
  session, archived ones included), lists them newest first with a copy
  button. Turn it off in Settings to summarise in place instead; `/compact` does that on
  demand.
- **Resilience**: sessions, queues and the window layout survive app crashes,
  daemon restarts and reboots. A session that was mid-turn comes back
  **paused** with its prompt behind a **resume** button; nothing is re-run
  without you.

## The terminal client

Everything above also works from a terminal, against the same daemon:

```bash
kcoder                      # new session in this directory (offers to attach if one exists here)
kcoder "add tests for foo"  # one-shot: run one task, print the result, exit
echo "task" | kcoder -y     # headless one-shot (tools allowed with -y; declined otherwise)
kcoder --yes                # auto-approve mode
kcoder --provider deepseek  # start with a specific provider; --model NAME for a model
kcoder --name api-work      # name the session (default: directory name)
kcoder ls                   # list every session; kcoder attach api-work; kcoder rm api-work
kcoder app                  # open the app window; kcoder ui for a browser tab
kcoder login                # connect or reconnect your Claude plan; kcoder plan shows limits
kcoder daemon status        # start | stop | restart | status | install | uninstall
```

The prompt behaves like Claude Code's: Enter sends, Option+Enter inserts a
newline, pastes never submit by themselves (big ones become a chip, Alt+E
expands it), Up recalls earlier prompts, `/` opens the command menu, Esc
interrupts (Ctrl+C twice detaches). Drag an image onto the prompt to send it
to the model; drag a folder to work there, or use `/cd`. Leaving with `/exit`
detaches; the session keeps running and `kcoder attach` brings it back.
`/close` ends it. Slash commands: `/model`, `/provider`, `/trust`, `/auto`,
`/queue`, `/fork`, `/compact`, `/export`, `/archive`, `/name`, `/title`,
`/grid`, `/panes N`, `/terminal`, `/shell`, `/login`, `/background`, `/skills`
and a skill's own command (`/reddit …`), `/help`.

While it works, a spinner shows the elapsed time and a live token estimate;
when the turn finishes kcoder prints the exact counts (`✓ 4.2s · 12,043 in →
587 out tokens`). The banner animation respects "reduce motion" and
`KCODER_NO_ANIMATION=1`; `NO_COLOR` turns colour off.

### Providers

| Provider | id | Default model | Env var (optional) |
|---|---|---|---|
| Claude Code (your Claude plan) | `claude` | `default` (the plan's choice) | - (uses the `claude` login) |
| Anthropic (Claude) | `anthropic` | `claude-opus-4-8` | `ANTHROPIC_API_KEY` |
| Xiaomi MiMo | `xiaomi` | `MiMo-V2.5-Pro` | `XIAOMI_MIMO_API_KEY` |
| DeepSeek | `deepseek` | `deepseek-chat` | `DEEPSEEK_API_KEY` |
| Qwen (Alibaba) | `qwen` | `qwen3-max` | `DASHSCOPE_API_KEY` |
| Kimi (Moonshot) | `kimi` | `kimi-latest` | `MOONSHOT_API_KEY` |
| GLM (Zhipu / Z.ai) | `glm` | `glm-4.6` | `ZAI_API_KEY` |
| MiniMax | `minimax` | `MiniMax-M2` | `MINIMAX_API_KEY` |
| XiaoKai | `xiaokai` | `xiaokai` | `XIAOKAI_API_KEY` |

If a provider's env var is set it takes priority over saved credentials.
`KCODER_MODEL` picks the startup model, `KCODER_BASH_TIMEOUT` (120) the shell
tool's timeout.

## Updates, uninstall, troubleshooting

**Updates.** kcoder runs from your git checkout. When the daemon starts (and
once a day) it fetches the upstream branch; the app offers new commits and
the status bar shows "N new commits" until you take them. Accepting pulls,
reinstalls or rebuilds what changed, checks that the new code imports, and
restarts kcoderd; if the new daemon does not come up healthy the checkout is
reset to the previous commit. Open windows (the app and a paired phone)
reload themselves onto the new version when kcoderd comes back, waiting until
nothing is typed in a prompt. `kcoder update` lists, `kcoder update --now`
takes. Local changes block the pull; nothing is overwritten.

**Keep the daemon alive.** `kcoder daemon install` registers kcoderd as a
login item, so it is up when you open the app and comes back after a crash.
Without it the daemon starts on demand and a stopped daemon stays stopped
until the app or the CLI starts it.

**Uninstall.** `kcoder uninstall` removes the app, the login item, the daemon,
caches and the package; it keeps session history and keys unless told
otherwise. `--dry-run` prints what it would do.

**"kcoderd not running"** in the status bar: the app's window starts it again
by itself; a browser tab cannot, so run `kcoder app`. The Claude plan button
shows `plan ?` meanwhile; Claude is fine, the app just cannot reach kcoderd.

**The phone shows nothing, or "your Mac is offline", while the phone dialog
on the Mac says connected** and the daemon log repeats "phone: could not open
a local connection: Connection refused": the daemon's own Unix socket file
(`~/.local/share/kcoder/kcoderd.sock`) is dead. A second kcoderd started by
hand next to the running one used to replace the live socket file and then
die on the port, and every phone and terminal client that preferred the
socket was refused from then on. Since November 2026 the daemon binds the
port before it touches the socket, never removes a socket something still
answers on, and the phone's connection falls back to loopback TCP when the
socket refuses; on an older daemon, delete the socket file (the daemon
falls through to TCP) or restart kcoderd.

**A session shows ERROR.** Click **details** (on the red note, the sidebar
badge, the pane status or in the inbox). It shows the error, the last things
the turn did, a **send again** button, and **copy report** for a bug report.
Logs: `~/.local/share/kcoder/daemon.log` and
`~/.local/share/kcoder/sessions/<id>/events.jsonl`.

**"Claude Code's sign-in was refused (401 …)"** or any `authentication_error`
from a turn: Claude Code's login to your Claude account is no longer accepted
(it expired, was revoked, or an API key got into Claude Code's own settings).
Claude Code's own wording for this ("Login expired · Run /login to sign in
again") is caught too. Click **Reconnect Claude** on the red note, or type
`/login` in any chat: the Claude dialog opens with the sign-in link. On the
Mac the browser opens on it and hands the sign-in back by itself; from the
phone, open the link, sign in with the Claude account that holds the plan,
and paste the code the page shows into the dialog. kcoderd runs `claude auth
login` for you, so no Terminal window is involved (`kcoder login` in a
terminal still works). Then send again. Nothing was billed. If the session is pinned to **fable** (with `/model`), the error says so instead: Fable is not on
every plan and has its own weekly limit, and the error carries a **use the
plan's default model** button that unpins the session and sends the last
prompt again. The same button is on a weekly limit error for a pinned
model, or type `/model` and pick another one (`opus`, `sonnet`).

**"Claude Code was stopped from outside this turn (SIGTERM)"** means something
ended the `claude` process while it worked: a kill command, the system, or
another kcoderd instance. Nothing was re-run; send the message again.

## For developers

```bash
git clone https://github.com/kjniedz/kcoder.git
cd kcoder
pip install -e .            # Windows: pip install -e .[windows] (adds the terminal view)
kcoder app                  # or: kcoder (terminal), kcoder ui (browser tab)
python scripts/smoke_test.py   # isolated daemon, fake claude, no plan usage
```

The smoke test also runs in GitHub Actions on Windows and Linux
(`.github/workflows/install-smoke.yml`) using the real installers.

```
 terminal(s)            app / browser
  kcoder attach  ──┐   ┌── kcoder app · kcoder ui
                   ▼   ▼
             ┌──────────────┐   WebSocket over a user-only Unix socket (CLI) or
             │              │   127.0.0.1 with Host/Origin checks (app); token-authenticated
             │   kcoderd    │
             │  ┌────────┐  │   one Engine per session, each turn on its own thread
             │  │ Engine │… │   emits structured events, accepts input + approvals
             │  └────────┘  │
             └──────┬───────┘
                    ▼
         ~/.local/share/kcoder/sessions/<id>/   meta.json · messages.json · events.jsonl
```

| Module | Role |
|---|---|
| `kcoder/engine.py` | Headless agent loop: emits events (`text`, `tool_call`, `approval_request`, `usage`, `progress`, `turn_end`, …), takes `send()`, `approve()`, `interrupt()`. |
| `kcoder/providers.py` | Claude Code (one long-lived `claude` process per session), Anthropic and OpenAI-compatible backends; the plan-only guard. |
| `kcoder/daemon.py` | `kcoderd`: owns sessions, runs them concurrently, persists them, streams events over WebSocket. |
| `kcoder/client.py`, `kcoder/cli.py` | The terminal client. |
| `kcoder/tools.py`, `kcoder/compat.py` | Tool executors scoped to the session folder; process control that works on macOS, Linux and Windows. |
| `kcoder/worktree.py`, `kcoder/review.py`, `kcoder/checkpoints.py`, `kcoder/secrets.py`, `kcoder/hooks.py` | Worktrees, diff review, undo, secret scanning, git hooks. |
| `kcoder/stats.py`, `kcoder/pricing.py` | Usage history, commit tracking, the stats view's numbers, API-equivalent estimates. |
| `kcoder/updater.py`, `kcoder/setup.py`, `kcoder/app.py` | Git-based updates with rollback; first-run setup; the native window, Start Menu and macOS bundle. |
| `kcoder/web/` | The browser app (vanilla JS; marked, highlight.js, xterm.js vendored). |
| `relay/`, `kcoder/phone.py` | The phone relay (a Cloudflare Worker) and the daemon's tunnel to it. |

Daemon data lives in `~/.local/share/kcoder/` (`KCODER_DATA_DIR` overrides),
config in `~/.config/kcoder/config.json`, the port defaults to `47321`
(`KCODER_PORT`). Every model call is appended to `usage.jsonl`, every commit
made from a session to `commits.jsonl`.
