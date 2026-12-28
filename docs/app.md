# The app

Part of the [kcoder guide](../README.md#the-guide).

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

## Sessions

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
there is no Terminal window to open; ✕ or `$` again closes it. Voice input is "voice input" in the palette.
**On a phone** (under 640 px wide, or the window squeezed that far) the
app runs one column, and since there is no room for panes side by side the
sessions list works like an inbox: what needs you comes first, then what is
working, then the rest by how recently it moved, with filters on top (all,
needs you, working, idle, each with its count). A row shows the name and
title, then what the session is asking to do, what it is doing, or how its
last answer began, then the project and the age; the colour down its left
edge is its status. ⋯ on a row opens its actions without opening the
session, and a row dragged to the left is archived when you let go (the
notice offers undo). A tap opens a session full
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
Safari's). One phone can hold several computers: scan each one's code, and
once it knows two, "this phone" (and the status bar, which then names the
computer you are looking at) lists them to move between. The list is what
that phone has paired through one relay address; each computer keeps its own
key, and forgetting one leaves the others.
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
What needs you (an approval, something to read and approve, a failure, the
weekly limit, a session that finished or is waiting) also reaches
Notification Center as a kcoder notification with the kcoder icon, grouped
under kcoder in the Mac's notification settings. It is kept quiet: nothing
is posted while kcoder is the window in front, the same notice is posted
once in ten minutes, and after one notification the next half minute's
worth arrives together as one. Routine news (a handoff, a site that is back
up, a check that passed, a job its session already deals with) stays a
toast. The notifications need the app bundle (`kcoder app --install` writes
it); without it there are none. `KCODER_NOTIFY=off` turns them off, and a
kcoderd started with its own `KCODER_DATA_DIR` posts none unless
`KCODER_NOTIFY=on`.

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
powder day, a 10% bitcoin day and a session on a full-moon night. Click or tap a badge to open it. Every badge is backfilled from history with the day it was earned;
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

**Files in a message.** The paperclip in the composer opens the system's
file picker; on the phone that is the photo library, the camera or Files.
Dropping files on the composer does the same. Images attach as above, a
short text file goes into the message as a chip, and anything else (a PDF,
a spreadsheet, a zip, a long log; 64 MB each, 12 per message) is attached
as a file: it is saved with the session (`uploads/` in its folder) when you
send, and the message tells the model where it is so it can read it. Files
travel to the Mac in pieces over the same connection as everything else,
so from the phone they are sealed end to end and the relay cannot read
them.

**Voice input.** "voice input" in the palette dictates into the
message; the words land in the input for you to edit, and dictation never
sends anything. Run it again, or pause, to stop. In the
app window the Mac's on-device speech recognition does the work (the audio
never leaves the machine; the first use asks for microphone and speech
recognition permission), biased towards your repo and branch names and
common dev terms. In a browser tab the Web Speech API is used instead. On
the phone the keyboard's own dictation key is the quickest way.

**A voice conversation.** `/talk` in a session (or "talk with this session"
in the palette) is the hands-free way: speak, pause, and what you said is
sent; when the turn ends the answer is read aloud and kcoder listens again.
A small bar shows whether it is listening, working or speaking, with skip
and end; saying "stop" ends it, and so does a while of silence. What is read
is the last reply in plain words, cut to about a minute, with code and
tables left on screen ("there is code on screen"). An approval is never
given by voice: kcoder says what the session asks for and waits for your
answer on screen, because a misheard yes must not run a command. It needs a
browser with both speech recognition and speech output, so the app window,
Chrome and Safari; where one is missing, kcoder says so.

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
palette): the theme, picked from tiles drawn in their own colours (kcoder
dark, kcoder light, auto to follow the system, a legal pad, and ten
well-known palettes: Nord, Dracula, Tokyo Night, One Dark, Gruvbox dark and
light, Catppuccin Mocha and Latte, Solarized dark and light; a theme sets
the background, the text, the accent and the colours of code in one click,
and the legal pad adds yellow paper, a red margin down the chat and blue
rules under each line you write), the style (classic:
dense, monospace, square corners; rounded: Poppins, soft corners and a
little more room; montserrat: Montserrat, a geometric sans with crisp
corners and a little tracking on labels; in both, code and the terminal
stay monospace; a new install starts in rounded, and Poppins comes with
kcoder so no font service is asked for it), the
background and the accent on top of any theme (six swatches each, any colour from the picker, or a hex code you type;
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

## Plan, then fan out

`/fanout <what to build>` in a session asks it to plan the work as two to
eight parts that do not touch the same files, without changing anything.
Its answer ends with the list of parts and a "review the parts and start
them" button. The dialog shows each part's name and full instructions; edit
them, untick the ones you do not want, and press Start. Each part becomes a
task in the queue: a session of its own, in its own worktree and branch of
the same repo, with the same model and trust as the planning session. The
queue runs as many at a time as its limit allows (three unless changed), and
each one's changes wait for your review. Every part is a session on your
plan, so nothing starts by itself. A cap (`/cap`) on a part's session works
as on any other.

## The session browser

Every Claude session has a browser tab of its own, so Claude can check its
work on anything with a web page and not stop at the code. After a change it
opens the page (this project's dev server by default, started if needed),
reads it, clicks and types through the flow, reads the console errors and
failed requests, and takes screenshots. Each screenshot lands in the chat
with a label ("before", "after: the new signup form"), and the session's
latest screenshots sit beside a push that waits for your review and at the
top of the changes view, so you approve having seen the page. On the phone
too.

Open the tab yourself from the session's menu (**Browser**) or by cycling
the pane view to ◎. The pane shows what the tab shows. Click the picture,
type, or scroll and it goes to the page, so you can take over at any point,
for example to sign in by hand; the box under the page types into it from a
phone. The bar has back, reload, an address field (empty opens the dev
server), desktop or phone size, a camera to save a screenshot of your own,
and close.

It runs on the Chrome, Edge, Brave or Chromium installed on the Mac, without
a window, with a profile of its own in kcoder's data folder: nothing from
your everyday browser is in it, and what you sign in to there stays signed
in for every session. A tab closes after half an hour unused.

**Sites.** Pages on this machine (localhost) open by themselves, and so do
the sites listed under **Your own sites** in settings. Any other site waits
for your yes, like a tool approval, once per session (**always** on the
request adds the site to your own sites instead); a link or a redirect
that leaves for an unapproved site clears the tab. An address you type
yourself counts as your yes. **Browser for Claude** in settings turns the
tools off.

## Background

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

A **workflow** (Claude Code's Workflow tool, several agents under one run) is
listed the same way, with how many of its agents are at work and what the
busiest one is doing. Click it for its agents, grouped by phase, each with
its state and step count; click an agent for its every step. A workflow runs
inside its session's Claude Code. On the Mac and Linux that process outlives
kcoderd, so agents, backgrounded commands and workflows keep running through
a restart or an update, and their report still arrives. Archiving a session
with work running waits for it: the session shows "archives when done" and
goes by itself; archive it again to stop the work and archive now. Stopping
a turn leaves the background work running (kcoder asks Claude Code to end
just the turn; if it does not within five seconds the process is ended as
before), and so does a restart in the middle of a turn. Deleting a session
ends its background work.

When Claude Code sends an agent or a job off in the background and ends its
turn ("I'll report back when they finish"), the report it writes once the
work is done lands in the chat as a turn of its own, under "background work
finished · Claude is reporting back", and the phone gets the finished push. A
message sent while that report is being written waits for it and then gets
its own answer. The session's Claude Code stays up while its background
work runs (and at least three hours after starting it), so a long agent still
has somewhere to report.

## Skills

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

## Inbox, stats, settings

- **Inbox** (⌘K → approval inbox): every pending tool approval and every
  session waiting for an answer, from all sessions, in one list. Yes / no
  answer, "approve all" approves all. Sessions in error show here too, with
  details.
- **Plan cap** (`/cap 10`, `/cap off`, or the "cap" chip on the pane): a
  session's own limit on the weekly plan limit, in percent. When the session
  has used that much, its running turn is stopped, its queue waits and it
  takes no new message until you raise or remove the cap. It follows the
  work through a handoff. The numbers are Claude Code's own reports, shared
  out by which session was running, so with several sessions at once they
  are approximate.
- **Storage** (Settings → Storage, ⌘K → storage, `/storage`, or
  `kcoder storage` in a terminal): how much disk kcoder uses and for what
  (transcripts, pasted images, job output, the app window's cache, logs), and
  the largest chats. "Clear old archived chats" deletes kcoder's copy of
  archived chats nobody has used for 30, 90, 180 or 365 days. "Keep archived
  chats" is "for ever" unless you pick a number of days; then kcoder clears
  older ones by itself. A cleanup never takes a chat that is open, pinned or
  waiting on background work, and it leaves each chat's git branch in the
  repo. Logs are kept to their newest megabyte without asking.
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
- **Fun** (an extra: off on a new install, turned on with **Fun tab** in
  Settings): the **token mine**, a clicker. Click the KCODER banner for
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
- **Conditions** (an extra: off on a new install, turned on under
  Customize; nothing below is read while it is off): an ambient accent on
  the header that reflects real conditions, never covering anything. Fresh snow at the nearest mountain:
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

## Multi-monitor

Open the app in several windows and use the pin button on panes to pin them
to that window; a window with pins shows only those sessions.
`?pin=name1,name2&view=wall` in the URL does the same for bookmarks.
