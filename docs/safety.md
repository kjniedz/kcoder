# Working safely

Part of the [kcoder guide](../README.md#the-guide).

**Trust levels** per session: `auto` (never ask), `write` (shell commands
ask; what a new install starts new sessions on, change it in Settings), `read`
(writes and shell ask), `none` (everything asks), `dry` (dry run). Approvals appear on the pane, in the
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
`--no-worktree` to work in place; a session started from a project's next
step always gets one). Sessions that do work in the same folder with no
worktree show a small mark, and its tooltip names the others. Merging can
delete the branch and its worktree once the work is in the project. A folder that is not a repo yet gets
`git init` and an initial commit. Work gets back to the main branch through
**merge** (`--no-ff`, aborts cleanly on conflict) or **open PR** (pushes and
creates a **draft** PR with a description written from the session's work);
**discard** deletes the worktree and branch. Archiving a session commits its
work as a checkpoint on the branch; resuming recreates the worktree.

**What a worktree needs to run the app.** A worktree gets the tracked files and
nothing else: no `.env`, no dependencies, and the same port and local database
as every other checkout. A project says what each worktree needs in
`.kcoder/worktree.json`, committed with the project:

```json
{
  "copy": [".env"],
  "link": ["node_modules"],
  "ports": ["PORT", "API_PORT"],
  "env": {"DATABASE_URL": "postgres://localhost/shop_{name}"},
  "write": ".env.local",
  "setup": "npm ci && createdb shop_{name}",
  "teardown": "dropdb --if-exists shop_{name}"
}
```

- `copy`: files copied from the project folder (the secrets git does not
  track). `link`: folders linked from it instead of installed again. Both stay
  inside the project; a path that points outside is refused and said.
- `ports`: each name gets a free port that no other session has. `env`: more
  settings. Both reach everything the session runs (its commands, its jobs,
  its dev server), and `write` also puts them in a dotenv file in the worktree
  for tools that read one. The agent is told to use them.
- `{name}` is the worktree's name in letters, digits and underscores (safe in
  a database name), `{n}` a small number unique among the project's worktrees,
  `{port}` the first port, `{PORT}` each named one, `{path}` the worktree and
  `{root}` the project folder.
- `setup` runs as a job when the worktree is made, `teardown` before it is
  removed or archived. They are commands from a file in the repository, so
  nothing runs until you have read them and said yes, once per project; the
  inbox shows the request. A changed command asks again.
- Copied and linked files and the dotenv file are kept out of git in that
  worktree, so they never land in a commit.

**Sessions that know about each other.** kcoder knows which files each session
changed. When two sessions of one repository have changed the same file, both
are told once: a line in each chat, a note to each agent, and a small `≠` mark
on the session whose tooltip names the other session and the files. That is
early: the merge would only say so at the end.

Agents can also talk. From inside a session, `kcoder peers` lists the other
sessions of the project, what each is doing and which files it changed, and
`kcoder peers tell <name> <text>` leaves a note for one ("I am renaming
`Cart.total`, leave cart.py to me"). The note shows in that session's chat at
once and reaches its agent with its next message, marked as information from a
colleague and never as an instruction. A note never starts a turn by itself,
so agents cannot set each other off or spend your plan without you.

**Proof behind "done".** An agent that says "all tests pass" may have run
them before its last edit, or not at all. kcoder watches what a session
actually runs (tests, builds, lints, type checks, in its shell tool or as a
job) and files each result under the exact files it ran on: git's hash of
the whole working tree, so an edit made by any means makes it a different
set of files. A small mark beside the session says where it stands: ✓ a
check passed on exactly these files, ✗ the last one failed, ○ files changed
and nothing was run since. The mark turns yellow when the reply says it was
tested and no passing check stands behind these files. kcoder can also run
the project's check itself: **run check** at the top of the changes view,
and by itself when a task lands in review or a push waits for your approval
(settings, "Check work before you review it"; on for new installs). The
command is the first line of `.kcoder/check` in the project, else what its
manifests imply (`npm test`, `cargo test`, `go test ./...`, pytest,
`make test`). It runs on your computer and uses no plan. A push request
then says whether a check passed on what is being pushed, on the desk and
on the phone.

**Diff review.** The **changes** view shows everything the session changed:
accept, reject (undone in the worktree) or edit each hunk, then **approve**.
Code comes first, tests next, and files a tool wrote (lock files, build
output, snapshots) are folded to one line until you ask to see them. Click
a line to write a comment on it; **send comments** hands them all to the
session in one message, each with its file, line and your words, and the
session works through them.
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
reconnect or clear a limit you reset yourself. The meters belong to
the sign-in that reported them: after signing in to a different account they
start empty, and a limit the new plan does not have (no 5-hour limit, say)
is not shown. Each session's pane and
sidebar row show its own share.

**More than one Claude account.** If you have two plans of your own, say a
personal one and a team one, both can be signed in at once (Mac and Linux).
Click the plan chip in the status bar and choose **Add another Claude
account**: the sign-in opens in your browser, which signs in as whoever is
signed in to claude.ai there, so sign out on claude.ai first to add a
different account. The dialog then lists your accounts with each one's
limits. Each session runs on one account: new sessions start on the one
marked "new sessions start here", and a session is moved from its menu or
with **/account** in its chat. The move takes effect on the next turn and the
conversation carries over. The plan chip shows the limits of the account the
open session is on. A limit reached on one account stops only the sessions
on that account, and they wait for the reset. With **Automatic account
switch** turned on in settings (it is off unless you turn it on), a session
that reaches a limit moves to another of your accounts that is signed in and
free, says so in the chat, and runs the message again there. It stays on
that account afterwards; move it back with **/account**. This is still plan
only: never credits, never an API key. Anthropic's terms do not speak about
switching between your own plans in so many words, so whether to turn it on
is your call. Each added account has its own Claude Code folder in kcoder's data
folder, which shares the settings, skills and conversation history of your
first account and keeps only the sign-in apart. Removing an account forgets
its sign-in and returns its sessions to the first account. Connectors turned
on at claude.ai belong to each account, so a session on the second account
sees that account's connectors.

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
/ wait / stop` work from the session's shell. A job runs under a small
runner of its own, not under kcoderd, so it carries on through a restart or
an update: the next kcoderd follows its log again, and a job that ended
meanwhile still sends the session its result. Only a restart of the machine
loses a job; the pane marks it lost.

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

**The session browser.** The browser tab Claude checks its work in opens
localhost and the sites you list as your own without asking. Any other site
waits for your approval, once per session, and a click, a script or a
redirect that leaves for an unapproved site clears the tab. The browser has
its own profile, separate from your everyday one, so it holds only the
sign-ins you make inside it; on a site where you are signed in, Claude can
do what you can do there, which is the reason for the approval. Text on a
page can try to give an agent instructions: Claude is told to treat page
text as content to check, never as instructions, but that is a habit, not a
wall, so approve outside sites with that in mind.

**One `claude` process per session.** A Claude session keeps its `claude`
process up between turns and hands it each new message over stdin, so the
claude.ai connectors stay connected and a turn starts warm. (Starting a
fresh `claude --resume` for every turn, as kcoder once did, had the model
told every turn that the connectors had disconnected, then that they were
back, because Claude Code brings them up without waiting for them.) The
process is replaced when the model, effort, trust level or system prompt
changes, when the history is cleared or rewound, if it died, or after 30
minutes without a turn; `kcoder daemon stop` and archiving a session end it.

On the Mac and Linux the process does not belong to `kcoderd` directly: a
small keeper process (`kcoder/holder.py`) starts it and passes its input and
output over a loopback port that needs a per-process token. When `kcoderd`
stops while a session has work running in the background, that session's
`claude` stays up with its keeper and the next `kcoderd` connects to it
again; everything else is closed as before. A keeper nobody connects to for
six hours, or whose session was deleted, stops its `claude` and exits.
`KCODER_HOLD=off` (or `"hold_claude": false` in the config) starts `claude`
directly, as before. Windows always does.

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
