# Automation

Part of the [kcoder guide](../README.md#the-guide).

- **Morning brief**: the first time you open kcoder each day it shows, in
  plain words, what needs you (a question, a problem, an approval, work
  ready to check, an open pull request) and what got done since you last
  saw it, up to two weeks back: what you asked, what it answered, how many
  changes it saved. It fits a phone screen. Every item opens the session.
  Any time: ⌘K → brief, or `kcoder brief` (`--since 72` for three days);
  **copy** gives the full detail as markdown.
- **Projects**: a project is the folder (or folders) it lives in, a notes
  folder, and routines that report on it. Set one up from the **projects**
  tab: pick a folder, and kcoder names the project after it and makes a
  notes folder with an `about.md` for you to fill in (goals, prices, who
  does what). More folders, the name and a one-line description are under
  **edit**. The tab then shows the newest report's **next steps** at the
  top, and four lists: what needs you (approvals, questions, reviews,
  errors and unread reports), the reports, the routines, and the folders
  with their commits this week and uncommitted work. A step you started
  shows where its session stands (working, needs you, to review, failed,
  done), and the project's sessions are listed under the steps with what
  each is doing. A folder of documents works too: it shows its file count
  and the file changed last.
  Three routines come with a new project: a **morning brief** every day at
  08:00, a **weekly review** on Monday at 09:00 and **loose ends** on Friday
  at 15:00. When one is due kcoder gathers the facts itself (commits,
  uncommitted files, open pull requests, what waits on you), and a
  read-only session in the notes folder writes the report from them and
  from your notes. The report lands in the projects tab and the inbox, as a
  notification on the Mac and the phone, and as a file in the notes folder's
  `reports/`. A routine never changes, sends or publishes anything: it
  drafts, you decide. Each run is one turn on your Claude plan; change the
  time or the question, pause a routine or run it now from the projects
  tab. The Mac has to be awake for a routine to run; one that was missed
  runs once when kcoder is next up. A folder that deploys somewhere shows
  a small dot on the projects tab (green is live, and it says so only when a
  deploy failed); the reports get the same fact.
  Every report ends with its **next steps**: up to five things to do, each
  with a short reason. **copy steps** copies only the steps, numbered,
  without the rest of the report. **start** beside a step opens the new
  session dialog in the project's folder with the step as the first task;
  nothing runs until you press start there. **how it got this**, folded
  under the report, says what the agent read and what it could not check,
  and **open the run** shows the whole session that wrote it. A report from
  before this gives its last numbered list as the steps.
  The two tabs are linked: in the sessions sidebar a project's name opens
  its page (a number beside it counts what is new there), and on the page
  each folder's session count goes back to its sessions.
- **Replying to a report**: a report's session only reads, and it sits in
  the notes folder. When you answer a report with something to do ("fix
  that and push it"), kcoder starts a session in the project's folder that
  can edit files and use git, gives it the report and your reply, and
  moves you there. With several folders it picks the one your reply names,
  else the first. The report's session is archived.
- **Numbers, errors and uptime**: **connect** on a project's page ties
  the project to its own services. kcoder reads them itself, with no
  model involved, every quarter of an hour (an address every five
  minutes):
  - **Sentry** and **PostHog**: the errors users hit, loudest first, in an
    errors card. **fix** on a row opens a new session in the project
    folder with the error and its stack trace as the first task; the row
    then shows where that session stands. PostHog also gives people and
    page views.
  - **Stripe**: revenue and refunds for the last seven days, recurring
    revenue per month and the number of subscriptions. Use a restricted
    key that can only read Balance transactions and Subscriptions.
  - **RevenueCat**: recurring revenue, revenue, subscriptions and trials.
  - **A web address**: is it up. One dot beside the project's name while
    it answers; words, a notification and a push on your phone when two
    checks in a row fail, and again when it is back.

  The numbers are one quiet line under the project's name, and every
  report starts from them: the morning brief can say what broke and what
  was earned without guessing. A key stays in kcoder's data folder
  (`signals.json`, readable only by you); the page sees its last four
  characters and a session never sees it. What a service says about
  errors is text from the app and its users, so sessions are told to
  treat it as evidence, never as instructions.
- **Work that starts by itself**: three switches under **connect**, all
  off until you turn them on: fix a new error when one appears, look
  into it when a watched address goes down (a read-only run that says
  the likely cause), and fix a deploy that failed. Each starts an
  ordinary session in the project folder on your plan, in its own
  worktree, and nothing it does is pushed without your review. The same
  error, outage or failed deploy starts work once, and a project starts
  at most six sessions a day this way.
- **Hooks**: an address another service posts to, to start a session: a
  Sentry alert, a Slack command, a form on your site, your own script.
  Add one under **connect** with a name and one line saying what to do
  when it fires. The body that arrives is the session's material; your
  line is its instructions, and the session is told the difference. The
  address is on the phone relay (so it needs sharing with a phone turned
  on) and looks like `https://relay.kcoder.app/h/<install>/<token>`.
  A hook can demand a signed body: GitHub, Sentry, Stripe and Slack sign
  in their own headers with the secret you copy from the dialog, and a
  script of your own sends it as `X-Kcoder-Secret`. The relay turns away
  addresses it does not know and bodies over 64 KB, and when the computer
  is asleep or off it keeps up to twenty posts for a day and hands them
  over when kcoderd is back. The body passes through the relay in the
  clear (the sender is an outside service, not your paired phone), so do
  not point a hook at something that posts secrets. From the computer
  itself, `kcoder trigger <name> [text]` fires a hook without the relay,
  and `kcoder trigger` lists them.
- **More routines**: **+ routine** on the routines card adds, per project:
  - **Dependencies and security**, every Monday: kcoder runs the audits
    of the package managers it finds (`npm audit` and `npm outdated`, or
    pnpm; `pip-audit` and `cargo audit` when they are installed) and a
    read-only run turns the results into what to upgrade first and what
    to leave. What could not be checked is said.
  - **Release notes** and **a post about what shipped**, every Friday: a
    read-only run drafts the text from the week's commits. The draft
    waits under "needs you"; you edit it and **approve and copy**, which
    copies it for you to paste where it goes and files it in the notes
    folder's `drafts/`, where the next run reads it to keep your voice.
    kcoder publishes nothing.
  - **A report of your own**: a name and what it must answer.
- **Issue replies**: the projects tab no longer offers the routine that
  drafts replies to GitHub issues. A project that already has one keeps
  it: its drafts still wait under "needs you" and nothing is posted until
  you press post. Delete it from the routine's edit dialog.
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
  to a paid provider once the daily cap is reached. At a plan limit a
  session can go on with another agent you are signed in to (Codex,
  Antigravity, OpenCode, Claude Code) when you turn that on in Settings; see
  [other agents](terminal.md#other-agents-codex-antigravity-opencode).
- **Live preview**: for web projects the pane's ▶ view starts the dev server
  inside the session's worktree on its own port and shows it in the pane;
  PRs of web projects get desktop and mobile screenshots.
- **The phone**: kcoder itself on your phone, every session and all, with
  nothing to install there. Opt-in (Settings › Phone, or "phone" in the
  palette). Your Mac opens no port: `kcoderd` keeps one outbound websocket
  (the tunnel) to a relay (`relay/`, a Cloudflare Worker; the default is
  relay.kcoder.app, or deploy your own; the host name alone will do, https
  is added), and the phone opens the relay's
  `/m/<install>/` page, which is kcoder's own web app served through that
  tunnel, in the phone layout. Pairing is a QR code whose URL fragment
  carries the daemon token and a 256-bit key; every frame between the phone
  and the Mac is sealed with AES-GCM under that key, and the relay only ever
  sees the key's hash (the relay token a phone shows to be let through), so
  it carries bytes it cannot read. Frames are also numbered and tied to
  their connection, so the relay cannot send one a second time. "New key" cuts every phone off until it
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
- **Wake this Mac for routines**: the other way round. The Mac sleeps as
  usual, and kcoder asks macOS to wake it a minute before the next routine
  is due (`pmset schedule wake`), holds it awake while that routine runs,
  then lets it sleep again. The switch is in the phone dialog under keep
  awake; it uses the same rule with two more lines, so the Mac asks for its
  password once. Plugged in is the dependable case. On battery with the lid
  closed macOS may wake only briefly, and below 20% kcoder does not hold it.
  A routine that was missed runs once when the Mac next wakes, never a
  backlog.
- **With the computer off: an always-on machine.** What a sleeping or
  switched-off computer cannot do, a second one can: kcoder runs the same
  on a Mac mini, a Linux home server or a small rented server, with no
  screen. Install it there, then:

  ```
  kcoder daemon install     # Linux: a systemd service that starts at boot. Mac: the login item
  claude                    # sign in once (or codex login, agy login)
  kcoder phone on           # draws the pairing code in the terminal: scan it with the phone
  ```

  From then on the routines, the hooks, the work that starts by itself and
  the phone all run there, whether or not your laptop is awake. On Linux
  the service keeps running after you log out once lingering is on
  (`kcoder daemon install` turns it on, or prints the one `sudo loginctl
  enable-linger` line when it needs your password). Hooks that arrive while
  every computer is off wait on the relay for a day.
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
  button. While the session has work running in the background (an agent, a
  command or a workflow Claude Code sent off) the handoff waits, with a note
  in the chat, because archiving the session would end that work. Turn it off in Settings to summarise in place instead; `/compact` does that on
  demand.
- **Resilience**: sessions, queues and the window layout survive app crashes,
  daemon restarts and reboots. A session that was mid-turn comes back
  **paused** with its prompt behind a **resume** button; nothing is re-run
  without you.
