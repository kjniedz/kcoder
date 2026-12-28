# For developers

Part of the [kcoder guide](../README.md#the-guide).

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
| `kcoder/service.py`, `kcoder/qr.py` | kcoderd as a systemd user service; the pairing code drawn in a terminal. |
| `kcoder/peers.py`, `kcoder/wtenv.py` | Sessions of one repository: notes and the same-file warning; what a worktree needs to run the app. |
| `kcoder/signals.py`, `kcoder/triggers.py`, `kcoder/proof.py` | A project's outside services; hooks and work that starts by itself; what stands behind "done". |
| `kcoder/agents.py` | Codex, Antigravity and OpenCode as subprocesses: one adapter each (command line, output reader), one shared backend. |
| `kcoder/providers.py` | Claude Code (one long-lived `claude` process per session), Anthropic and OpenAI-compatible backends; the plan-only guard. |
| `kcoder/daemon.py` | `kcoderd`: owns sessions, runs them concurrently, persists them, streams events over WebSocket. |
| `kcoder/client.py`, `kcoder/cli.py` | The terminal client. |
| `kcoder/business.py` | Projects (called businesses in the code and the data files), their routines' prompts and facts, the reports those write and the drafts that wait for a yes (the projects tab). |
| `kcoder/tools.py`, `kcoder/compat.py` | Tool executors scoped to the session folder; process control that works on macOS, Linux and Windows. |
| `kcoder/worktree.py`, `kcoder/review.py`, `kcoder/checkpoints.py`, `kcoder/secrets.py`, `kcoder/hooks.py` | Worktrees, diff review, undo, secret scanning, git hooks. |
| `kcoder/stats.py`, `kcoder/pricing.py` | Usage history, commit tracking, the stats view's numbers, API-equivalent estimates. |
| `kcoder/updater.py`, `kcoder/setup.py`, `kcoder/app.py` | Git-based updates with rollback; first-run setup; the native window, Start Menu and macOS bundle. |
| `kcoder/web/` | The browser app (vanilla JS; marked, highlight.js, xterm.js vendored). |
| `relay/`, `kcoder/phone.py` | The phone relay (a Cloudflare Worker) and the daemon's tunnel to it. |
| `site/` | The kcoder.app website: `node site/build.mjs` renders the guide, the changelog and the hand-written pages into `site/public/`; `npx wrangler deploy` in `site/` builds and publishes it. |

Daemon data lives in `~/.local/share/kcoder/` (`KCODER_DATA_DIR` overrides),
config in `~/.config/kcoder/config.json`, the port defaults to `47321`
(`KCODER_PORT`). Every model call is appended to `usage.jsonl`, every commit
made from a session to `commits.jsonl`.
