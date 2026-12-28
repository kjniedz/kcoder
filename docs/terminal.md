# The terminal client

Part of the [kcoder guide](../README.md#the-guide).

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

## On a computer with no screen

```
kcoder daemon install     # kcoderd starts at boot and restarts if it stops (systemd on Linux, the login item on a Mac)
kcoder daemon uninstall   # back to starting on demand
kcoder phone on           # turn the phone on and draw the pairing code here in the terminal
kcoder phone              # draw the code again, for another phone
kcoder phone off          # no phone can reach this computer
```

The pairing address under the code works like a password: anyone who has it
can drive this computer until you press "New key" (or `kcoder phone off`).

## Providers

| Provider | id | Default model | Env var (optional) |
|---|---|---|---|
| Claude Code (your Claude plan) | `claude` | `default` (the plan's choice) | - (uses the `claude` login) |
| Codex (your ChatGPT plan) | `codex` | `default` (Codex's own choice) | - (uses the `codex` login) |
| Antigravity (your Google plan) | `antigravity` | `default` | - (uses the `agy` login) |
| OpenCode (the providers you connected in it) | `opencode` | `default` | - (uses OpenCode's own sign-ins) |
| Anthropic (Claude) | `anthropic` | `claude-opus-4-8` | `ANTHROPIC_API_KEY` |
| Xiaomi MiMo | `xiaomi` | `MiMo-V2.5-Pro` | `XIAOMI_MIMO_API_KEY` |
| DeepSeek | `deepseek` | `deepseek-chat` | `DEEPSEEK_API_KEY` |
| Qwen (Alibaba) | `qwen` | `qwen3-max` | `DASHSCOPE_API_KEY` |
| Kimi (Moonshot) | `kimi` | `kimi-latest` | `MOONSHOT_API_KEY` |
| GLM (Zhipu / Z.ai) | `glm` | `glm-4.6` | `ZAI_API_KEY` |
| MiniMax | `minimax` | `MiniMax-M2` | `MINIMAX_API_KEY` |
| XiaoKai | `xiaokai` | `xiaokai` | `XIAOKAI_API_KEY` |

### Other agents: Codex, Antigravity, OpenCode

kcoder runs these three the way it runs Claude Code: the program installed on
this computer, on your own sign-in, started in the session's folder. kcoder
holds no key for them. Install and sign in once from a terminal, then pick the
agent as the provider of a new session, or move a session with `/model`.

| Agent | Install | Sign in |
|---|---|---|
| Codex | `npm install -g @openai/codex` | `codex login` |
| Antigravity (Google's agent, which replaced Gemini CLI in June 2026) | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `agy login` |
| OpenCode | `npm install -g @opencode/cli` | `opencode`, then `/connect` |

- The session's trust becomes the agent's own mode. **read** and **dry run**:
  Codex `--sandbox read-only`, Antigravity `--mode plan`, OpenCode's `plan`
  agent. **write**: Codex `--sandbox workspace-write`, Antigravity
  `--mode accept-edits`, OpenCode's `build` agent. **auto**: no sandbox and
  no questions.
- Everything around the agent is the same as for Claude: the worktree and its
  ports, the commands and edits in the chat, the proof mark, the review
  before a push, jobs, the same-file warning, the phone.
- Each agent keeps its own conversation, and kcoder resumes it with every
  message. Its usage counts against that agent's plan and shows as no cost
  here. `default` leaves the model to the agent's own settings;
  `/model codex/<name>` pins one.
- Two things do not carry over: kcoder's Claude-only extras (the plan meter,
  accounts, skills, the session browser), and the `protect` rules in
  KCODER.md that stop an edit as it happens. The rules that run in git (never
  commit, run before commit, review before push) hold for every agent.

**At a plan limit.** Settings has "Go on with another agent at a plan limit",
off by default. With it on, a session whose plan reaches its limit continues
in the same folder on another agent you are signed in to, with the chat so
far as text, and returns when the limit resets. It never moves to a
pay-per-token key. With it off the session waits, as before.

If a provider's env var is set it takes priority over saved credentials.
`KCODER_MODEL` picks the startup model, `KCODER_BASH_TIMEOUT` (120) the shell
tool's timeout.
