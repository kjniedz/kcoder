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

## Providers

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
