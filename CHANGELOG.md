# Changelog

The changes people who use kcoder will notice, newest first. The full history
is in `git log`.

## Unreleased

- **Fewer Mac notifications, and always kcoder's.** Nothing reaches Notification Center while kcoder is the
  window in front (the toast says it), the same notice is posted once, and a burst arrives as one
  notification. Routine news (a handoff, a site back up, a passed check, a job its session already handles)
  stays a toast. The Script Editor fallback is gone: without the kcoder app there is no Mac notification.
- **The brief reads for everyone and fits a phone.** It starts with what needs you, says what got done in
  plain words (what you asked, what it answered, changes saved) and covers the time since you last saw it.
- **The phone header has two rows.** The kcoder logo, search and new on top; the tabs below, across the whole
  width with their whole names. The header is pinned, which stops an iPhone Home Screen app drawing the top
  of the page blurred.
- **Typing on the phone keeps the page still.** With the keyboard up the page fits the space above it: the
  header stays, and the box you type in sits right over the keyboard instead of jumping or hiding behind it. The empty band under
  that box on an iPhone is gone.
- **The open chat's title fits the phone.** The session's name and the full screen, actions and close buttons always
  have the first row. Running jobs, background agents, the deploy and the PR sit on one row below that swipes sideways,
  where they used to stack up, push the name out and cut the close button off. The message box says "Message…" so a
  long session name no longer wraps inside it.
- **The background tab fits the phone.** Each session and job is a small block (name, time and buttons on top, then
  its state and what it is doing across the whole width) where a wide table used to slide the page sideways.
- **Leaving your Claude plan always asks first.** In the /model list, providers paid per use through an API key are
  marked, and moving a session to another provider asks and says who pays; one tap used to move a Claude session
  onto the Anthropic API with no question. Moving back to Claude Code carries its conversation on. An Anthropic API
  sign-in that has run out is shown as not set up, and its error says what happened in plain words.
- **The phone connects on computers that inspect secure connections.** Turning the phone on could fail with
  "relay unreachable ... certificate verify failed" where an antivirus or an office network re-signs sites.
  kcoder now trusts the system's own certificates together with its bundled list, and says what to do in plain
  words if the certificate is still refused.

## 1.0.0 (2026-12-28)

kcoder 1.0: the agents do the work and you approve it, with proof of what was tested, the project's errors and
numbers beside the work, work that can start by itself, other agents when a plan is capped, and all of it on
the phone.

- **Talk to a session.** `/talk` starts a voice conversation: speak, pause to send, and the answer is read
  aloud before kcoder listens again. Code stays on screen, and an approval is never given by voice.
- **One phone, several computers.** Pair the phone with each computer and move between them from "this phone".
- **Work with the Mac asleep, or off.** "Wake this Mac for routines" lets the Mac sleep and wakes it a minute
  before a routine is due, for as long as the routine runs. And kcoder now runs on a computer with no screen:
  `kcoder daemon install` makes it a service on Linux, `kcoder phone on` draws the pairing code in the terminal,
  so a home server or a small rented one can run the routines, hooks and phone while the laptop is shut.
- **Other agents: Codex, Antigravity and OpenCode.** A session can run on any of them, on your own sign-in,
  with everything kcoder adds around it: worktrees, the chat, proof, review, jobs, the phone. And when a plan
  reaches its limit, a session can go on with another agent you are signed in to (a setting, off by default),
  never on a pay-per-token key.
- **Sessions that know about each other.** When two sessions of one repository change the same file, both
  agents are told once and a small mark on each session names the files, long before the merge would. An agent
  can list the sessions beside it (`kcoder peers`) and leave one a note (`kcoder peers tell`). A note never
  starts work by itself.
- **Worktrees that can run the app.** A project says once, in `.kcoder/worktree.json`, what each worktree needs
  besides the code: secret files to copy, folders to link, ports and a database name of its own, a setup command
  and a teardown. Sessions working side by side no longer share a port or a database. The two commands run
  only after you have read them and said yes, once per project.
- **Proof behind "done".** kcoder records which tests, builds and lints a session really ran and on exactly
  which files. A mark beside the session says whether a check passed on the files as they are now, and it
  turns yellow when the reply claims testing that did not happen. kcoder can run the project's own check
  itself, and a push request says whether a check passed on what is being pushed.
- **Less to review.** The changes view puts code first and folds lock files and build output away. Click a
  line to comment on it and send all comments to the session at once.
- **Errors, revenue, usage and uptime on the project page.** Connect a project to Sentry, PostHog, Stripe,
  RevenueCat or a web address and kcoder reads them itself: an errors card where **fix** starts a session with
  the stack trace, one line of numbers, a dot that says the site is up, and all of it in every report.
- **Work that starts by itself.** Per project, off by default: fix a new error, look into an outage, fix a
  failed deploy. And **hooks**: an address a service posts to (through the phone relay, kept for a day while
  the computer is off) or `kcoder trigger` from a script. Everything such a session does still waits for your
  review, and a project starts at most six a day.
- **More routines**: a weekly dependency and security report from the package managers' own audits, and
  release notes or a post drafted from what shipped, for you to edit and approve.
- Answering a report with something to do now gets it done. A report's session only reads, so a reply like
  "fix that and push it" used to end with "I can't edit files here". The reply now starts a session in the
  project's folder that can edit and use git, with the report and your words as its first message.
- The projects tab no longer offers the routine that drafts replies to GitHub issues. A project that already
  has one keeps it.
- Sessions that overlap are easier to tell apart. A session that handed its work to a fresh one no longer comes
  back to sit beside it, and one that is still open shows where the work went. A small mark on a session says
  another session is working in the same folder without a worktree of its own.
- A session started from a **next step** always starts in its own worktree and branch. **Merge** can now also
  delete the branch and its worktree afterwards, which is ticked for a step's session.
- A routine's session is named for its project (`shop-morning-brief`) and listed on the project's page while it
  runs. A session title is no longer filled with a session name when its first turn fails.
- The today tab is now **projects**, and a business is now a project. Nothing moves: the same folders, notes,
  routines and reports under the new names.
- Reports end with **next steps**. The newest report's steps sit at the top of the projects tab; **copy steps**
  copies only the steps, and **start** beside one opens a new session with the step as its task (nothing runs
  until you press start). **how it got this** is folded under each report.
- Sessions and projects are linked: a project's name in the sessions sidebar opens its page, and a folder's
  session count on the page goes back to its sessions.
- Reviewing changes on the phone: one column with the files on top, diff lines that wrap instead of running
  off the screen, and accept, edit, reject and approve sized for a thumb.
- A badge opens on a click or a tap and says what it is for and how far along you are. The secret badges show
  how many are found, and there is a new one for Valentine's Day.
- A step you started shows where it stands: **start** turns into working, needs you, to review, failed or
  done, and a click opens its session. The project page also lists the project's **sessions** with what each
  is doing now; ones that have been quiet for a while are folded away.
- A project folder that holds documents and no git history says how many files it has and which changed last,
  and its routines are told to read the files themselves.
- The accent swatches are natural colours now (moss, clay, heather, wisteria, wheat, madder, linen), and the
  legal pad is a paler yellow with softer lines. A colour you already picked stays.
- Themes: customize starts with a row of tiles, each drawn in its own colours. One click sets the background,
  the text, the accent and the colours of code: kcoder dark and light, auto, Nord, Dracula, Tokyo Night,
  One Dark, Gruvbox, Catppuccin and Solarized. The background and the accent can still be changed on top.
- Legal pad theme: yellow paper, a red margin down the chat and blue rules under each line you write.
- Customize: type a hex colour code for the background and the accent, beside the swatches and the picker.
- The new session dialog asks only for the folder and the first task. Template, provider, trust, name, follow-up tasks and the worktree box sit under "more options", and the worktree choice is remembered from the last session you started.
- kcoder is now open source under the Apache License 2.0. The pieces it
  bundles from other projects are listed in `THIRD_PARTY_NOTICES.md`.
- Drafts to approve: a business can have an **issue replies** routine (add
  it from the routines list on the today screen; it is never added by
  itself). Each day it looks for open GitHub issues in the business's
  projects where the last word is not yours, and a read-only session drafts
  a reply to each. A draft waits under "needs you" and in the inbox: edit
  it, then **post reply** adds it to the issue as your GitHub account, or
  discard it. Nothing is posted until you press post, and the routine
  starts no session on a day with nothing to answer.
- The today screen shows a small dot beside a project that deploys
  somewhere (Cloudflare, Railway, Supabase), also when the deploy lives one
  folder inside the project. Green is live; it says "deploy failed" only
  when one did. Click it to open the site. Reports get the same fact.
- Businesses: group the project folders a business lives in, give it a
  notes folder, and kcoder reports on it. A new **today** tab (pick a project folder
  there to set a business up in one step) shows what needs you, the reports,
  the routines and the projects. Three routines come with a business: a
  morning brief every day, a weekly review on Monday and loose ends on
  Friday. kcoder gathers the facts, a read-only session writes the report,
  and the report waits in the today screen and the inbox, and is saved in
  the notes folder. Routines never change or publish anything.
- kcoder has a home: [kcoder.app](https://kcoder.app), with the guide, this
  changelog, a privacy page and the installers. The one-line installs are
  now `curl -fsSL https://kcoder.app/install.sh | bash` and
  `irm https://kcoder.app/install.ps1 | iex`; the old GitHub addresses keep
  working.
- Phone: a new pairing uses the relay at `relay.kcoder.app`. A phone paired
  before keeps its old address, which stays up, so nothing has to be scanned
  again.
- Sessions: the `grid / 1 / 2 / 3 / 4` picker follows the panes. Closing one
  of four panes now marks 3, and archiving or deleting a session closes its
  pane instead of leaving it behind.
- Grid: every pane has a ✕ that archives its session without opening it
  first (the notice offers undo).
- Phone: the sessions list is an inbox. What needs you is on top, then what
  is working, then the rest by how recently it moved, with filters (all,
  needs you, working, idle). Each row shows what the session asks, does or
  last said. ⋯ on a row opens its actions, and a row dragged left is
  archived.
- A new install starts in the rounded style (Poppins). Installs from before
  keep the look they had. Poppins now comes with kcoder, so the rounded
  style no longer asks Google Fonts for it.
- Plan, then fan out: `/fanout <goal>` has a session split a large job into
  parts that can run at the same time. You review and edit the parts, then
  each runs as a session of its own, in its own worktree and branch, through
  the task queue. Nothing starts until you press Start.
- Plan cap per session: `/cap 10` stops a session when it has used 10% of
  the weekly plan limit (the running turn is stopped, new messages wait
  until you raise the cap). The pane shows "cap 4/10%". A handoff carries
  the cap and what was used. A session's weekly share also starts again
  with each new week now; it used to add up for ever.
- Claude's browser: "always" on a site request adds the site to your own
  sites, so no session asks for it again. Snapshots and clicks now reach
  buttons inside web components (shadow DOM) and frames of the same site; a
  frame from another site is named so Claude can open it directly.
- Phone: the relay can no longer send a sealed message a second time. It
  never could read one, but a kept "approve" or sign-in would have been
  accepted again. Each connection now has its own session and numbered
  messages. A phone page left open from before the update reloads itself.
- Phone: the page works again when kcoder was updated but kcoderd has not
  been restarted yet. The new page waited for the new sign-in from a kcoderd
  that still spoke the old way, so the phone never connected. It now talks
  the old way to such a Mac, and moves to numbered messages (for good) the
  first time the Mac offers them.
- Phone: the same fix now also reaches a kcoderd running since before
  18 December. That one sends the phone no greeting at all, so the page
  waited for ever and said "your Mac is offline". The page now waits a
  second and a half for the greeting, then signs in the way that kcoderd
  expects.
- Phone: when it is not connected, the page says which of three things is
  wrong: the Mac is offline, the Mac is on but the page could not sign in,
  or the phone cannot reach the relay. All three used to read "your Mac is
  offline", and a tap could answer "kcoderd is not running: run kcoder app
  in a terminal", which means nothing on a phone.
- When background work goes down with its Claude Code process (the process
  was replaced or exited), the chat says so. It used to stop without a word.
- A second Claude account gets the MCP servers you add to the first one
  later too, not only the ones that existed when the account was added.
- Storage: Settings → Storage (or `kcoder storage`) shows what kcoder keeps
  on disk and clears archived chats nobody has used for a while. "Keep
  archived chats for N days" does it automatically; it is off unless you turn
  it on. Git branches are always kept.
- kcoder and every `kcoder` command start faster: the API client libraries
  load only when a session uses them (about 0.75 s down to 0.1 s here).
- Search across chats answers at once after the first search. It used to
  read every transcript again for each key typed.
- Starting a session in a large repo, archiving one, and opening a very long
  chat no longer freeze the other windows and the phone while git works.
- The daemon log stays small: old lines are dropped past 5 MB, and the
  "connection open" lines are gone. With the login item installed while the
  app had already started kcoderd, macOS started a second kcoderd every ten
  seconds; that no longer happens.
- Background jobs (`kcoder job run`) keep running through a kcoder restart or
  update, and a job that ended meanwhile still sends its result to the
  session. They used to be marked lost.
- Stopping a turn no longer ends the agents, commands and workflows the
  session left running in the background, and neither does a restart in the
  middle of a turn.
- After editing a message, undoing a turn or forking a chat, Claude is given
  the conversation so far. It used to answer the new message knowing nothing
  of what the pane showed above it.
- Undo keeps files that were new and not yet committed at the point it goes
  back to. It restored them and then deleted them again.
- A session named `..` can no longer clear the folder that holds every
  worktree, and two names that come to the same folder name ("fix bug" and
  "fix-bug") each get their own worktree and branch.
- Text from Claude can no longer act as part of the app: a reply carrying
  HTML could put an invisible "approve" button over the window.
- The session browser checks the site before every action, snapshots and
  screenshots included, and refuses addresses with a backslash.
- A long chat stays whole after the app reconnects, so "undo to here", edit
  and fork go to the turn you clicked; chats with more than 3000 events show
  new replies again.
- A confirm or prompt opened from a dialog no longer closes that dialog:
  rejecting one hunk keeps the changes view open, "new key" shows the new
  phone code.
- When several background tasks finish together, each report reaches the
  chat. Only the first one did.
- A background task whose Claude Code process was replaced no longer shows as
  running for ever (which also held back handoffs).
- The stats page has a weekly limit card for each Claude account.
- Smaller fixes: files with non-ASCII names in the changes view and the
  secret check; editing a hunk keeps CRLF line endings; a session started
  from a detached HEAD reviews against the right commit; a search hit scrolls
  to its message; a shell pane works again after a reconnect; deleting a chat
  clears its split pane; the session browser's buttons no longer fire twice;
  a failed handoff still answers the message; saved API keys are written
  safely; sessions that could not load as kcoder started are tried again.
- Background agents, backgrounded commands and workflows keep running through
  a kcoder restart or update (Mac and Linux): the session's Claude Code
  process now outlives kcoderd, and its report still arrives in the chat.
- Archiving a session that has work running in the background waits for that
  work: the session is marked "archives when done" and goes by itself.
  Archive it again to stop the work and archive now.
- A background job that ends after its session was archived or deleted no
  longer brings the session back; archiving or deleting stops its jobs.
- The phone loads the new app right after an update. It could keep running
  the old scripts for up to an hour.
- With more than one Claude account, the weekly meter in the status bar is
  the one of the session in front, and the quota shift and the 75% and 90%
  warnings go by each session's own account.
- `/compact` between turns shows the session as working and can be stopped.
- On the phone, the first tap after the Mac wakes no longer fails, and a
  token the Mac refuses shows a "scan again" page instead of retrying for
  ever.
- Adding or removing a connector no longer holds up every session while
  Claude Code works.
- Windows: the system prompt and the settings reach Claude Code whole when
  `claude` is a `.cmd` shim. Everything after the first line used to be cut.
- A browser Claude can drive, to check its own work: each session has its own
  tab where Claude opens the page, clicks through it, reads console errors
  and failed requests, and takes screenshots. The screenshots land in the
  chat and beside a push waiting for review. Watch or take over in the new
  browser view of a pane (◎). Sites outside localhost and your own sites ask
  first. Needs Chrome, Edge, Brave or Chromium on the Mac.
- After signing in to a different Claude account, the plan meters no longer
  keep the old account's numbers: a 5-hour limit the new plan does not have
  goes away on the first turn.
- Automatic account switch (settings, off unless you turn it on): with more
  than one Claude account, a session that reaches a plan limit moves to an
  account that is free and runs the message again there.
- Workflows Claude Code sends off show in the background tab like agents do:
  the session goes yellow, and the workflow opens to its agents and their
  steps.
- Writing a handoff summary no longer restarts the session's Claude Code. It
  used to, in the wrong folder, which ended any background agent or workflow
  and could make the summary come back empty. A handoff now also waits while
  background work is running.
- Attach files to a message: a paperclip in the composer opens the file
  picker (photo library, camera or Files on the phone). PDFs, spreadsheets
  and other files up to 64 MB are saved on the Mac and the model is told
  where to read them. From the phone they are sealed end to end.
- More than one Claude account (Mac and Linux): add a second plan of your own
  under Claude plan, run each session on either one, and move a session
  between them with `/account`; the conversation carries over. Limits and
  usage are shown per account.
- New installs start with the fun tab and the conditions accent off, and with
  trust `write` (ask before shell commands) for new sessions. All three are in
  settings. An install from before this keeps what it had.
- Settings has a switch for the fun tab.
- The README is one page; the full guide is in `docs/`.
- A security policy (`SECURITY.md`) and this changelog.
- Typing `/model` in a chat lists the models to click. `/provider`, `/trust`
  and `/panes` list their choices the same way.
- On the phone: photos send, images show in the chat log, Return starts a new
  line, a chat catches up after a reconnect, and a dead connection is noticed
  and replaced.
- One slow request (a recap, a pull, a PR) no longer holds up send, stop and
  approve from the same window.
- Stop works while a handoff summary is being written.
- A saved plan limit belongs to the Claude account that reached it.

## 0.8.0 (2026-12-06)

- Clicking an agent in the background tab shows its whole workflow: what it
  was asked, every note and every tool call with its input and result.
- Many more verbs in the working status line.

## 0.6.9 (2026-10-13)

- The roadmap in `docs/ROADMAP.md`: connector approvals, background jobs,
  dry-run sessions, per-repo rules, automatic handoff, plan-limit meters,
  GitHub issues as tasks, session templates, auto-fix on CI failure, the
  morning brief, transcript search, the keyboard inbox, HTML export, voice
  input, the light theme and compact density.

## 0.6.0 (2026-10-08)

- Model routing and fallback, live preview, scheduled tasks, phone approvals.

## 0.5.0 (2026-10-08)

- Diff review, checkpoints and undo, secret scanning, draft PRs, per-repo
  instructions, the task queue.

## 0.4.0 (2026-10-08)

- A worktree per session, a locked-down background service, resume after a
  pause, updates with rollback, uninstall.

## 0.3.0 (2026-10-08)

- The app window and `kcoder.app` for macOS.

## 0.2.0 (2026-09-23)

- The engine runs in a background service (`kcoderd`); the terminal client
  attaches to it.

## 0.1.0 (2026-06-12)

- The terminal coding agent.
