# Changelog

The changes people who use kcoder will notice, newest first. The full history
is in `git log`.

## Unreleased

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
