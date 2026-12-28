"""Provider registry and chat backends for kcoder.

Two backend kinds:
- "anthropic": the Anthropic Messages API (Claude models)
- "openai":    any OpenAI-compatible /chat/completions API, which covers
               DeepSeek, Xiaomi MiMo, Qwen, Kimi, GLM, MiniMax, and most
               other providers (plus local servers like Ollama/vLLM)

Backends are headless. `run_turn` drives the agentic loop and reports
everything through a `hooks` object (see `kcoder.engine.Engine`):

    hooks.on_stream(text_iterator)          consume streamed assistant text
    hooks.usage(input_tokens, output_tokens)
    hooks.handle_tool_call(name, input)     -> (result_content, is_error)
    hooks.notice(message)                   something the user must see
    hooks.info(message)                     low-key informational line

History (`messages`) is a list of plain JSON-serialisable dicts in the
provider's native format so it can be persisted and resumed.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

from .lazylibs import anthropic, openai
from . import compat
from .tools import TOOLS

ANTHROPIC_MAX_TOKENS = 64000


class ProviderOutage(Exception):
    """The provider refused the turn for capacity reasons (rate limit, usage
    limit, overloaded, unreachable). The engine may fall back to another
    configured provider."""


class PlanLimitReached(Exception):
    """A Claude plan limit is used up, or the next request would be billed as
    extra usage credits. kcoder stops here: no retry, no fallback, no credits."""

    def __init__(self, message: str, *, resets_at: float | None = None, scope: str = "all", limit: str | None = None):
        super().__init__(message)
        self.resets_at = resets_at
        self.scope = scope
        self.limit = limit


class NotOnPlan(Exception):
    """Claude Code is not signed in with a Claude subscription (no login, or an
    API key / Console / cloud account that bills per token). The fix is to
    reconnect the Claude account; kcoder never runs Claude Code that way."""


class ModelUnavailable(Exception):
    """The plan's login was refused for the model the session is on (Fable is
    not on every plan and has its own allowance). The fix is another model."""


_OUTAGE_TEXT = ("rate limit", "rate_limit", "usage limit", "session limit", "weekly limit", "credit balance", "overloaded",
                "capacity", "too many requests", "quota")
# an API error from Claude Code that means its sign-in was refused, not that the model or the request was
_AUTH_TEXT = ("401", "authentication_error", "invalid x-api-key", "invalid api key", "unauthorized")
_LOGIN_TEXT = ("token expired", "has expired", "login expired", "oauth", "please run /login", "run /login", "not logged in",
               "login required", "re-authenticate", "sign in again", "logged out")   # unmistakably the login
_MODEL_TEXT = ("403", "permission_error", "404", "not_found_error", "does not have access", "not available",
               "no access", "not supported", "not permitted")


def _claude_api_failure(text: str, model: str | None) -> Exception | None:
    """What a failed Claude Code result means, when it is about the login or the model."""
    low = text.lower()
    if any(k in low for k in _LOGIN_TEXT):
        return NotOnPlan(f"Claude Code's sign-in was refused ({text.strip()[:200]}).")
    if model_family(model) == "fable" and any(k in low for k in _AUTH_TEXT + _MODEL_TEXT):
        return ModelUnavailable(f"Claude Code could not run {model} on your Claude plan ({text.strip()[:200]}). "
                                "Fable is not part of every plan and has its own weekly allowance: move this session to "
                                "the plan's default model (the button on this error) and send again.")
    if any(k in low for k in _AUTH_TEXT):
        return NotOnPlan(f"Claude Code's sign-in was refused ({text.strip()[:200]}).")
    return None


@dataclass
class Provider:
    id: str
    label: str
    kind: str  # "claude" (Claude Code) | "cli" (another agent program, agents.py) | "anthropic" | "openai"
    key_env: str
    key_url: str
    base_url: str | None
    models: list = field(default_factory=list)
    default_model: str = ""


PROVIDERS = {
    "claude": Provider(
        id="claude",
        label="Claude Code (your Claude plan)",
        kind="claude",
        key_env="",
        key_url="https://claude.com/product/claude-code",
        base_url=None,
        # "default" sends no model flag: Claude Code picks the model as it does in the terminal
        # (the plan's default or the user's own Claude Code settings) and manages the plan itself.
        # The aliases resolve to the plan's current models. Fable is listed last:
        # Fable draws on its own weekly allowance, so it is never a default; at any limit kcoder stops (no credits).
        models=["default", "opus", "sonnet", "haiku", "claude-opus-4-8", "claude-sonnet-4-6", "claude-haiku-4-5", "fable", "claude-fable-5-1"],
        default_model="default",
    ),
    # Other agent programs on the user's own sign-in (agents.py). "default" sends no model flag: the agent's own
    # settings choose, as in its terminal.
    "codex": Provider(id="codex", label="Codex (your ChatGPT plan)", kind="cli", key_env="", key_url="https://developers.openai.com/codex",
                      base_url=None, models=["default"], default_model="default"),
    "antigravity": Provider(id="antigravity", label="Antigravity (your Google plan)", kind="cli", key_env="", key_url="https://antigravity.google/docs/cli",
                            base_url=None, models=["default"], default_model="default"),
    "opencode": Provider(id="opencode", label="OpenCode (the providers you connected in it)", kind="cli", key_env="", key_url="https://opencode.ai/docs",
                         base_url=None, models=["default"], default_model="default"),
    "anthropic": Provider(
        id="anthropic",
        label="Anthropic (Claude)",
        kind="anthropic",
        key_env="ANTHROPIC_API_KEY",
        key_url="https://platform.claude.com/settings/keys",
        base_url=None,
        models=[
            "claude-fable-5",
            "claude-opus-4-8",
            "claude-sonnet-4-6",
            "claude-haiku-4-5-20251001",
        ],
        default_model="claude-opus-4-8",
    ),
    "xiaomi": Provider(
        id="xiaomi",
        label="Xiaomi MiMo",
        kind="openai",
        key_env="XIAOMI_MIMO_API_KEY",
        key_url="https://platform.xiaomimimo.com",
        base_url="https://api.xiaomimimo.com/v1",
        models=["MiMo-V2.5-Pro", "MiMo-V2.5", "MiMo-V2-Pro", "MiMo-V2-Flash"],
        default_model="MiMo-V2.5-Pro",
    ),
    "deepseek": Provider(
        id="deepseek",
        label="DeepSeek",
        kind="openai",
        key_env="DEEPSEEK_API_KEY",
        key_url="https://platform.deepseek.com/api_keys",
        base_url="https://api.deepseek.com",
        models=["deepseek-chat", "deepseek-reasoner"],
        default_model="deepseek-chat",
    ),
    "qwen": Provider(
        id="qwen",
        label="Qwen (Alibaba)",
        kind="openai",
        key_env="DASHSCOPE_API_KEY",
        key_url="https://modelstudio.console.alibabacloud.com",
        base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        models=["qwen3-max", "qwen-plus", "qwen-turbo"],
        default_model="qwen3-max",
    ),
    "kimi": Provider(
        id="kimi",
        label="Kimi (Moonshot)",
        kind="openai",
        key_env="MOONSHOT_API_KEY",
        key_url="https://platform.moonshot.ai/console/api-keys",
        base_url="https://api.moonshot.ai/v1",
        models=["kimi-latest", "kimi-k2-0905-preview", "kimi-k2-turbo-preview"],
        default_model="kimi-latest",
    ),
    "glm": Provider(
        id="glm",
        label="GLM (Zhipu / Z.ai)",
        kind="openai",
        key_env="ZAI_API_KEY",
        key_url="https://z.ai/manage-apikey/apikey-list",
        base_url="https://api.z.ai/api/paas/v4",
        models=["glm-4.6", "glm-4.5-air"],
        default_model="glm-4.6",
    ),
    "minimax": Provider(
        id="minimax",
        label="MiniMax",
        kind="openai",
        key_env="MINIMAX_API_KEY",
        key_url="https://platform.minimax.io",
        base_url="https://api.minimax.io/v1",
        models=["MiniMax-M2"],
        default_model="MiniMax-M2",
    ),
    "xiaokai": Provider(
        id="xiaokai",
        label="XiaoKai",
        kind="openai",
        key_env="XIAOKAI_API_KEY",
        key_url="",
        # TODO: point this at the real XiaoKai endpoint once it's live.
        base_url="https://api.xiaokai.ai/v1",
        models=["xiaokai"],
        default_model="xiaokai",
    ),
}


# models that take images. Claude (plan and API) always does; for the OpenAI-compatible
# providers only the multimodal models are listed, so a screenshot is never sent to a model
# that would error or silently ignore it.
_VISION_ALL = {"claude", "anthropic", "codex", "antigravity", "opencode"}      # the agent programs read an image as a file
_VISION_MODELS = {
    "kimi": ("kimi-latest",),
    "xiaomi": ("MiMo-V2.5-Pro", "MiMo-V2.5"),
}
_VISION_HINT = re.compile(r"(vl|vision|omni|-v\d|4o|gpt-5|gemini|pixtral|llava)", re.I)


def supports_images(provider_id: str, model: str | None) -> bool:
    if provider_id in _VISION_ALL:
        return True
    m = (model or "").strip()
    if m in _VISION_MODELS.get(provider_id, ()):
        return True
    return bool(m) and bool(_VISION_HINT.search(m))


def vision_models(provider) -> list | str:
    """'all' or the subset of `provider.models` that accept images (for the app)."""
    if provider.id in _VISION_ALL:
        return "all"
    return [m for m in provider.models if supports_images(provider.id, m)]


def _openai_tools() -> list:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in TOOLS
    ]


class AnthropicBackend:
    kind = "anthropic"

    def __init__(self, provider: Provider, api_key: str | None = None):
        self.provider = provider
        # api_key=None lets the SDK resolve env vars / `ant auth login` profiles
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def validate(self) -> None:
        """Raise anthropic.AuthenticationError if credentials are bad. Free call."""
        self.client.models.retrieve("claude-opus-4-8")

    def run_turn(self, messages: list, model: str, system: str, hooks) -> None:
        """Run the agentic loop until the model stops requesting tools.

        Mutates `messages` (Anthropic Messages format, plain dicts) in place.
        """
        while True:
            kwargs = dict(
                model=model,
                max_tokens=ANTHROPIC_MAX_TOKENS,
                system=system,
                tools=TOOLS,
            )
            # Adaptive thinking is supported on Fable/Opus/Sonnet, not Haiku 4.5
            if not model.startswith("claude-haiku"):
                kwargs["thinking"] = {"type": "adaptive"}

            # Fable 5's safety classifiers can decline benign coding requests
            # (false positives happen on e.g. security-adjacent work). Opt into
            # the server-side fallback so a decline is transparently re-served
            # by Opus 4.8 inside the same call instead of failing the turn.
            if model.startswith(("claude-fable", "claude-mythos")):
                kwargs["betas"] = ["server-side-fallback-2026-06-01"]
                kwargs["fallbacks"] = [{"model": "claude-opus-4-8"}]
                stream_cm = self.client.beta.messages.stream(messages=messages, **kwargs)
            else:
                stream_cm = self.client.messages.stream(messages=messages, **kwargs)

            with stream_cm as stream:
                hooks.on_stream(stream.text_stream)
                response = stream.get_final_message()

            usage = response.usage
            cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
            cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
            hooks.usage(
                usage.input_tokens + cache_read + cache_write,
                usage.output_tokens,
                cache_read=cache_read,
                cache_write=cache_write,
            )

            # Preserve full content (thinking/text/tool_use blocks) in history,
            # as plain dicts so the conversation can be saved and resumed.
            # Informational "fallback" blocks are not valid input, so drop them.
            content = []
            for block in response.content:
                if getattr(block, "type", None) == "fallback":
                    hooks.info(
                        f"{block.from_.model} declined; answer served by {block.to.model}"
                    )
                    continue
                content.append(block.to_dict())
            messages.append({"role": "assistant", "content": content})

            if response.stop_reason == "refusal":
                hooks.notice("kcoder declined this request for safety reasons.")
                return
            if response.stop_reason == "max_tokens":
                hooks.notice("Response hit the output token limit and may be incomplete.")
                return

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                return

            results = []
            for block in tool_uses:
                content, is_error = hooks.handle_tool_call(
                    block.name, dict(block.input), call_id=block.id
                )
                result = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                }
                if is_error:
                    result["is_error"] = True
                results.append(result)
            messages.append({"role": "user", "content": results})


class OpenAIBackend:
    kind = "openai"

    def __init__(self, provider: Provider, api_key: str, base_url: str | None = None):
        self.provider = provider
        self.client = openai.OpenAI(
            api_key=api_key or "EMPTY",  # local servers often need a placeholder
            base_url=base_url or provider.base_url,
        )
        self.tools = _openai_tools()

    def validate(self) -> None:
        """Raise openai.AuthenticationError if the key is bad.

        Uses /models, which most providers implement; providers that don't
        (or that error for other reasons) are accepted and any real problem
        surfaces on the first chat request.
        """
        try:
            self.client.models.list()
        except openai.AuthenticationError:
            raise
        except Exception:
            pass

    def run_turn(self, messages: list, model: str, system: str, hooks) -> None:
        """Agentic loop over an OpenAI-compatible /chat/completions API.

        Mutates `messages` (OpenAI chat format) in place.
        """
        while True:
            stream = self.client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system}] + messages,
                tools=self.tools,
                stream=True,
            )

            state = {"text": "", "calls": {}, "finish": None, "usage": None}

            def text_iter():
                for chunk in stream:
                    if getattr(chunk, "usage", None):
                        state["usage"] = chunk.usage
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    if choice.finish_reason:
                        state["finish"] = choice.finish_reason
                    delta = choice.delta
                    if delta is None:
                        continue
                    if delta.content:
                        state["text"] += delta.content
                        yield delta.content
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            slot = state["calls"].setdefault(
                                tc.index, {"id": "", "name": "", "args": ""}
                            )
                            if tc.id:
                                slot["id"] = tc.id
                            if tc.function:
                                if tc.function.name:
                                    slot["name"] = tc.function.name
                                if tc.function.arguments:
                                    slot["args"] += tc.function.arguments

            hooks.on_stream(text_iter())

            # Some providers attach usage to the final chunk without being asked
            if state["usage"] is not None:
                hooks.usage(state["usage"].prompt_tokens, state["usage"].completion_tokens)

            calls = [state["calls"][i] for i in sorted(state["calls"])]
            assistant: dict = {"role": "assistant", "content": state["text"]}
            if calls:
                assistant["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {"name": c["name"], "arguments": c["args"] or "{}"},
                    }
                    for c in calls
                ]
            messages.append(assistant)

            if not calls:
                if state["finish"] == "length":
                    hooks.notice("Response hit the output token limit and may be incomplete.")
                return

            for c in calls:
                try:
                    tool_input = json.loads(c["args"]) if c["args"] else {}
                    content, is_error = hooks.handle_tool_call(c["name"], tool_input, call_id=c["id"])
                except json.JSONDecodeError as exc:
                    content = f"Error: tool arguments were not valid JSON: {exc}"
                messages.append({
                    "role": "tool",
                    "tool_call_id": c["id"],
                    "content": content,
                })


# ----------------------------------------------------------------------
# Claude Code: drive the `claude` CLI so usage comes out of the user's
# Claude plan instead of API tokens. Claude Code runs the tools itself;
# we mirror its stream-json events into kcoder's event stream.
# ----------------------------------------------------------------------

CLAUDE_BIN = "claude"
_CLAUDE_FALLBACKS = [
    "~/.local/bin/claude.exe", "~/AppData/Roaming/npm/claude.cmd",   # Windows: native installer, npm
    "/opt/homebrew/bin/claude", "/usr/local/bin/claude", "~/.claude/local/claude",
    "~/.local/bin/claude", "~/.bun/bin/claude", "~/.npm-global/bin/claude",
]


def claude_path() -> str | None:
    """Absolute path of the `claude` CLI: PATH first, then the usual install spots."""
    found = shutil.which(CLAUDE_BIN)
    if found:
        return found
    for cand in _CLAUDE_FALLBACKS:
        cand = os.path.expanduser(cand)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def claude_available() -> bool:
    return claude_path() is not None


def _spawn_claude(args: list, cwd: str, attempts: int = 4, env: dict | None = None):
    """Popen the claude CLI, retrying briefly when the binary is missing.

    Claude Code updates itself by replacing its binary in place, so for a
    second or two `claude` does not exist on disk; without the retry a turn
    that lands in that window dies with FileNotFoundError.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        args[0] = claude_path() or CLAUDE_BIN
        try:
            return subprocess.Popen(
                args, cwd=cwd, env=env or _claude_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **compat.own_group(),
            )
        except FileNotFoundError as exc:
            last = exc
            if attempt < attempts - 1:
                time.sleep(1.5)
    raise RuntimeError(
        "the `claude` CLI could not be started (not on PATH, or Claude Code was mid-update). "
        f"Try again in a moment. ({last})"
    )


# Claude Code bills whatever credential it finds first. Any of these in its
# environment would move a turn off the Claude plan onto per-token billing.
_PAID_AUTH_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL",
                  "ANTHROPIC_VERTEX_PROJECT_ID", "AWS_BEARER_TOKEN_BEDROCK")


def _claude_env() -> dict:
    from . import identity
    env = identity.git_env()          # commits inside Claude Code are signed as the user's GitHub account
    for k in list(env):
        if k.startswith("CLAUDE_CODE") or k in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT"):
            env.pop(k, None)   # nested Claude Code sessions refuse to start (also drops CLAUDE_CODE_USE_BEDROCK/VERTEX)
        elif k in _PAID_AUTH_ENV:
            env.pop(k, None)   # plan only: never hand Claude Code an API key
    # shell tools get ten minutes (an hour when the model asks); longer work goes through `kcoder job`
    env.setdefault("BASH_DEFAULT_TIMEOUT_MS", "600000")
    env.setdefault("BASH_MAX_TIMEOUT_MS", "3600000")
    return env


# ----------------------------------------------------------------------
# plan only: which login Claude Code uses, and the limits it reports
# ----------------------------------------------------------------------

# `claude auth status` authMethod values that are a Claude subscription login
PLAN_AUTH_METHODS = ("claude.ai", "oauth_token")
_auth_cache: dict = {}
AUTH_CACHE_SECONDS = 60


def claude_auth(refresh: bool = False, account: str | None = None) -> dict:
    """{installed, logged_in, method, on_plan, email, plan, org, account, error} for the login Claude Code
    would use in a kcoder turn on that account (None: the default one, Claude Code's own sign-in)."""
    from . import accounts
    account = accounts.normalize(account)
    now = time.time()
    hit = _auth_cache.get(account)
    if not refresh and hit and hit["at"] > now - AUTH_CACHE_SECONDS:
        return dict(hit["info"])
    path = claude_path()
    info = {"installed": path is not None, "logged_in": False, "method": None, "on_plan": False, "email": None, "plan": None, "org": None,
            "account": account or accounts.DEFAULT, "error": None}
    if path:
        try:
            env = _claude_env()
            env.update(accounts.env(account))
            out = subprocess.run([path, "auth", "status", "--json"], capture_output=True, text=True, timeout=20, env=env)
            data = json.loads(out.stdout or "{}")
            info["logged_in"] = bool(data.get("loggedIn"))
            info["method"] = data.get("authMethod")
            info["email"] = data.get("email")
            info["plan"] = data.get("subscriptionType")
            info["org"] = data.get("orgName")
            if account and not (info["email"] and info["method"] == "claude.ai"):
                # a folder with no sign-in of its own: Claude Code falls back to the default account's
                # login there. A session on this account must never run on another one unnoticed.
                info["logged_in"] = False
            info["on_plan"] = info["logged_in"] and info["method"] in PLAN_AUTH_METHODS and data.get("apiProvider", "firstParty") == "firstParty"
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError) as exc:
            info["error"] = str(exc)[:200]
    _auth_cache[account] = {"at": now, "info": info}
    return dict(info)


def forget_claude_auth() -> None:
    _auth_cache.clear()


def not_on_plan_reason(info: dict) -> str | None:
    if not info["installed"]:
        return "Claude Code is not installed."
    if not info["logged_in"]:
        if info.get("account") not in (None, "default"):
            return "This session's Claude account is not signed in. Sign in to it again under Claude plan in settings, or move the session to another account."
        return "Claude Code is not signed in to your Claude account."
    if not info["on_plan"]:
        how = {"api_key": "an API key", "api_key_helper": "an API key helper", "third_party": "a cloud provider account"}.get(info["method"], info["method"] or "an unknown login")
        return f"Claude Code is signed in with {how}, which bills per token, not your Claude plan."
    return None


# rateLimitType (from Claude Code's rate_limit_event) -> which models it stops
_LIMIT_SCOPE = {"five_hour": "all", "seven_day": "all", "seven_day_opus": "opus", "seven_day_sonnet": "sonnet",
                "seven_day_overage_included": "fable", "overage": "fable"}
_LIMIT_LABEL = {"five_hour": "5-hour limit", "seven_day": "weekly limit", "seven_day_opus": "weekly Opus limit",
                "seven_day_sonnet": "weekly Sonnet limit", "seven_day_overage_included": "weekly Fable limit",
                "overage": "extra usage"}
_SCOPE_LABEL = {"all": "Claude", "opus": "Opus", "sonnet": "Sonnet", "fable": "Fable"}


EFFORT_LEVELS = ("default", "low", "medium", "high", "xhigh", "max")   # "default": no --effort flag, Claude Code's own
DEFAULT_EFFORT = "medium"


def effort_level(cfg: dict | None = None) -> str | None:
    """The `--effort` Claude Code gets on every turn (config `effort`), or None for its own default."""
    if cfg is None:
        from . import config
        cfg = config.load()
    level = str(cfg.get("effort") or DEFAULT_EFFORT).strip().lower()
    if level not in EFFORT_LEVELS:
        level = DEFAULT_EFFORT
    return None if level == "default" else level


def model_family(model: str | None) -> str:
    """fable / opus / sonnet / haiku, "default" for the plan default (whichever
    model the plan gives: only an all-models limit blocks it), "other" otherwise."""
    m = (model or "").lower()
    if not m or m == "default":
        return "default"
    for fam in ("fable", "opus", "sonnet", "haiku"):
        if fam in m:
            return fam
    return "opus" if m == "opusplan" else "other"


def _load_limits() -> dict:
    from . import paths
    try:
        with open(paths.PLAN_LIMITS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_limits(data: dict) -> None:
    from . import paths
    paths.ensure_data_dir()
    tmp = paths.PLAN_LIMITS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, paths.PLAN_LIMITS_PATH)


def plan_limits(email: str | None = None) -> dict:
    """{scope: {until, limit, label, reason, email}} for limits that have not reset yet. With email
    (the account Claude Code is signed in to), a limit reached on another account is left out:
    signing in to a different Claude account must not stay blocked by the old account's limit."""
    now = time.time()
    data = _load_limits()
    live = {k: v for k, v in data.items() if float(v.get("until") or 0) > now}
    if live != data:
        _save_limits(live)
    if email:
        live = {k.split("|")[0]: v for k, v in live.items() if not v.get("email") or str(v["email"]).lower() == email.lower()}
    return live


def clear_plan_limits(email: str | None = None) -> None:
    """Forget the saved limits: all of them, or (with email) that account's and the ones saved before
    limits carried an account."""
    if not email:
        _save_limits({})
        return
    _save_limits({k: v for k, v in _load_limits().items() if v.get("email") and str(v["email"]).lower() != email.lower()})


def _limit_key(scope: str, email: str | None, data: dict) -> str:
    """Limits are kept per scope; a second account's limit for the same scope gets its own key."""
    cur = data.get(scope)
    if not cur or not email or not cur.get("email") or str(cur["email"]).lower() == email.lower():
        return scope
    return f"{scope}|{email.lower()}"


def _block(scope: str, until: float, limit: str | None, reason: str, account: str | None = None) -> None:
    data = plan_limits()
    email = claude_auth(account=account).get("email")
    data[_limit_key(scope, email, data)] = {"until": until, "limit": limit, "label": _LIMIT_LABEL.get(limit or "", "plan limit"), "reason": reason[:300],
                                            "email": email, "scope": scope}
    _save_limits(data)


def _usage_path(account: str | None = None) -> str:
    """The default account keeps the file it always had; each added account has its own."""
    from . import accounts, paths
    account = accounts.normalize(account)
    if not account:
        return paths.PLAN_USAGE_PATH
    root, ext = os.path.splitext(paths.PLAN_USAGE_PATH)
    return f"{root}-{account}{ext}"


_USAGE_OWNER = "_owner"            # in a usage file: the email of the sign-in that reported the windows


def _load_usage(account: str | None = None) -> dict:
    """The windows saved for the sign-in that is on this account now. A file left by another sign-in
    (the account was switched with /login) counts as empty: its 5-hour window is not this one's."""
    try:
        with open(_usage_path(account), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    owner = data.pop(_USAGE_OWNER, None)
    if owner:
        email = claude_auth(account=account).get("email")
        if email and str(owner).lower() != str(email).lower():
            return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _save_usage(data: dict, account: str | None = None) -> None:
    email = claude_auth(account=account).get("email")
    if email:
        data = {**data, _USAGE_OWNER: email}
    path = _usage_path(account)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def record_plan_usage(limit: str, utilization: float | None, resets_at: float | None, status: str | None, account: str | None = None) -> None:
    """Claude Code reports, with every request, how much of a plan limit is used (0..1)."""
    if not limit or utilization is None:
        return
    data = _load_usage(account)
    data[limit] = {"utilization": max(0.0, min(1.0, float(utilization))), "resets_at": resets_at, "status": status or "", "seen": time.time(),
                   "label": _LIMIT_LABEL.get(limit, limit)}
    _save_usage(data, account)


def keep_plan_windows(windows, account: str | None = None) -> None:
    """A report that lists every window of the plan: a saved window it does not name is not one this
    plan has (a plan without a 5-hour limit after one with it), so it goes."""
    keep = set(windows)
    data = _load_usage(account)
    if keep and any(k not in keep for k in data):
        _save_usage({k: v for k, v in data.items() if k in keep}, account)


def plan_usage(account: str | None = None) -> list:
    """[{limit, label, utilization, resets_at, seen, stale}] newest window first, for one account
    (None: the default). A window whose reset time passed is kept at 0 until the next turn reports it."""
    now = time.time()
    out = []
    for k, v in _load_usage(account).items():
        stale = bool(v.get("resets_at")) and float(v["resets_at"]) < now
        out.append({"limit": k, "label": v.get("label") or _LIMIT_LABEL.get(k, k), "utilization": 0.0 if stale else float(v.get("utilization") or 0.0),
                    "resets_at": None if stale else v.get("resets_at"), "seen": v.get("seen"), "stale": stale, "status": v.get("status")})
    order = {"five_hour": 0, "seven_day": 1, "seven_day_opus": 2, "seven_day_sonnet": 3, "seven_day_overage_included": 4, "overage": 5}
    return sorted(out, key=lambda r: order.get(r["limit"], 9))


def plan_block_for(model: str | None, email: str | None = None, account: str | None = None) -> dict | None:
    lim = plan_limits(email or claude_auth(account=account).get("email"))
    fam = model_family(model)
    return lim.get("all") or (None if fam == "default" else lim.get(fam))


def _when(ts: float | None) -> str:
    if not ts:
        return "when it resets"
    import datetime
    d = datetime.datetime.fromtimestamp(ts)
    today = datetime.date.today()
    day = "today" if d.date() == today else ("tomorrow" if (d.date() - today).days == 1 else f"{d:%a %b} {d.day}")
    return f"{day} at " + f"{d.hour % 12 or 12}:{d:%M %p}".lower()   # no %-I: Windows strftime rejects it


def plan_limit_message(scope: str, limit: str | None, resets_at: float | None, *, credits: bool, model: str | None = None) -> str:
    what = _LIMIT_LABEL.get(limit or "", "Claude plan limit")
    who = _SCOPE_LABEL.get(scope, "Claude")
    head = (f"Your {what} is used up and {who} switched to extra usage credits, so kcoder stopped the turn at once. "
            if credits else f"Your {what} is reached, so kcoder stopped instead of spending credits. ")
    tail = f"{who} is available again {_when(resets_at)}."
    if scope != "all":
        from . import routing
        if model and model != routing.PLAN_DEFAULT:
            tail += (f" The rest of your plan still works: this session is pinned to {model}, so move it to the plan's "
                     "default model (the button on this error) and send again.")
        else:
            tail += " The rest of your plan still works: send again and the plan picks another model."
    return head + tail


def _claude_settings(sid: str | None = None) -> str | None:
    """Inline settings for `claude --settings`: no AI attribution on commits
    (unless the user configured a trailer), and the connector-approval hook
    that routes every `mcp__*` tool call through kcoder (reads pass, writes
    wait for approval); the same hook applies KCODER.md rules to Edit / Write /
    Bash."""
    import json as _json
    import shlex as _shlex
    from . import identity, paths
    settings: dict = {}
    if not identity.trailer():
        settings.update({"includeCoAuthoredBy": False, "attribution": {"commit": "", "pr": ""}})
    if sid:
        cmd = f"{_shlex.quote(sys.executable)} -P -m kcoder.permit --sid {_shlex.quote(str(sid))} --data-dir {_shlex.quote(paths.DATA_DIR)}"
        settings["hooks"] = {"PreToolUse": [{"matcher": "mcp__.*", "hooks": [{"type": "command", "command": cmd, "timeout": 600}]},
                                            {"matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]}
    return _json.dumps(settings) if settings else None


def describe_claude_tool(name: str, inp: dict) -> str:
    inp = inp or {}
    if name == "Bash":
        return f"Bash: {inp.get('command', '')}"
    if name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        return f"{name}: {inp.get('file_path') or inp.get('notebook_path') or ''}"
    if name in ("Grep", "Glob"):
        return f"{name}: {inp.get('pattern', '')}" + (f" in {inp['path']}" if inp.get("path") else "")
    if name in ("WebFetch", "WebSearch"):
        return f"{name}: {inp.get('url') or inp.get('query') or ''}"
    if name in ("Task", "Agent"):     # a subagent: the description names what it was sent to do
        return f"Task: {inp.get('description') or inp.get('subagent_type') or ''}"
    if name.startswith("mcp__kcoder_browser__"):
        act = name.rsplit("__", 1)[1]
        what = inp.get("url") or inp.get("label") or inp.get("name") or (f"[{inp['ref']}]" if inp.get("ref") else "") or inp.get("key") or inp.get("direction") or inp.get("device") or ""
        if act == "type":
            what = f"{what or 'the focused field'}: {str(inp.get('text') or '')[:60]}"
        if act == "evaluate":
            what = str(inp.get("script") or "")[:120]
        return f"Browser: {act}" + (f" {what}" if what else "")
    if name == "TodoWrite":
        return "TodoWrite"
    short = json.dumps(inp)
    return f"{name}: {short[:160]}" + ("…" if len(short) > 160 else "")


# How long a session's Claude Code process stays alive between turns before
# kcoder closes it (the next turn resumes the same Claude session cold).
CLAUDE_IDLE_SECONDS = 30 * 60
# A turn that started background work (run_in_background) keeps its process up at least this long,
# so the report Claude Code writes when the work finishes has somewhere to go.
CLAUDE_BACKGROUND_SECONDS = 3 * 3600
STOP_SECONDS = 5.0                    # how long a stopped turn gets to end by itself before its process is ended


def _starts_reply(line: str) -> bool:
    """A stream-json line that means Claude Code is writing a turn (not a stray system line)."""
    try:
        d = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(d, dict) and d.get("type") in ("stream_event", "assistant")


class _HeldIn:
    """stdin of a held claude process: whole lines go to the holder, which writes them on."""

    def __init__(self, proc: "HeldProc"):
        self._proc = proc
        self._buf = ""

    def write(self, text: str) -> None:
        self._buf += text
        while "\n" in self._buf:
            line, _, self._buf = self._buf.partition("\n")
            self._proc.send(b"I" + line.encode("utf-8") + b"\n")

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self._proc.send(b"C\n")


class _HeldLines:
    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()

    def __iter__(self):
        while True:
            line = self.q.get()
            if line is None:
                return
            yield line


class HeldProc:
    """A claude process that a holder keeps (kcoder/holder.py), with the parts of Popen the backend
    uses. The holder outlives kcoderd, so the process, and the background work inside it, does too."""

    def __init__(self, record: dict, folder: str):
        import socket
        self.record = record
        self.folder = folder
        self.pid = int(record["claude_pid"])
        self.returncode: int | None = None
        self.detached = False
        self._done = threading.Event()
        self._wlock = threading.Lock()
        self._sock = socket.create_connection(("127.0.0.1", int(record["port"])), timeout=5)
        self._sock.settimeout(None)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock.sendall(str(record["token"]).encode() + b"\n")
        self.stdin = _HeldIn(self)
        self.stdout = _HeldLines()
        self.stderr = _HeldLines()
        threading.Thread(target=self._read, daemon=True, name="kcoder-held-claude").start()

    def send(self, frame: bytes) -> None:
        with self._wlock:
            try:
                self._sock.sendall(frame)
            except OSError as exc:
                raise BrokenPipeError(str(exc)) from exc

    def _read(self) -> None:
        try:
            for raw in self._sock.makefile("rb"):
                kind = raw[:1]
                if kind == b"O":
                    self.stdout.q.put(raw[1:].decode("utf-8", "replace"))
                elif kind == b"E":
                    self.stderr.q.put(raw[1:].decode("utf-8", "replace"))
                elif kind == b"X":
                    try:
                        self.returncode = int(raw[1:].strip() or 0)
                    except ValueError:
                        self.returncode = 1
                    break
        except (OSError, ValueError):
            pass
        if self.returncode is None and not self.detached:
            self.returncode = -1          # the holder is gone, and claude (its stdin closed) with it
        self.stdout.q.put(None)
        self.stderr.q.put(None)
        self._done.set()
        try:
            self._sock.close()
        except OSError:
            pass

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int | None:
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("claude", timeout)
        return self.returncode

    def terminate(self) -> None:
        try:
            self.send(b"K\n")
        except OSError:
            pass

    kill = terminate

    def detach(self) -> None:
        """Let go without ending it: the holder keeps claude, and what it writes, for the next kcoderd."""
        self.detached = True
        try:
            self._sock.shutdown(2)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


def holding() -> bool:
    """Whether session claude processes run under a holder (not on Windows; KCODER_HOLD=off or
    config hold_claude false turns it off)."""
    if compat.WINDOWS or os.environ.get("KCODER_HOLD", "").lower() in ("off", "0", "no"):
        return False
    try:
        from . import config
        return config.load().get("hold_claude", True) is not False
    except Exception:  # noqa: BLE001
        return True


def hold_dir(sid) -> str | None:
    from . import paths
    return os.path.join(paths.SESSIONS_DIR, str(sid), "claude") if sid else None


def _spawn_held(args: list, cwd: str, env: dict, folder: str, key: str) -> HeldProc:
    """Start claude under a holder and connect to it."""
    import select
    from . import holder
    holder.stop(folder)                    # one left from before holds a process this session no longer uses
    os.makedirs(folder, exist_ok=True)
    args = list(args)
    args[0] = claude_path() or CLAUDE_BIN
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # so the holder imports this kcoder
    p = subprocess.Popen([sys.executable, "-m", "kcoder.holder"], cwd=here, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, **compat.detached())
    threading.Thread(target=p.wait, daemon=True).start()      # reaped when it ends
    try:
        p.stdin.write((json.dumps({"args": args, "cwd": cwd, "dir": folder, "key": key}) + "\n").encode())
        p.stdin.close()
        ready, _, _ = select.select([p.stdout], [], [], 25)
        line = p.stdout.readline() if ready else b""
        record = json.loads(line) if line.strip() else {"error": "the holder did not answer"}
        if record.get("error"):
            raise RuntimeError(record["error"])
        return HeldProc(record, folder)
    except Exception:
        compat.terminate(p.pid)
        raise
    finally:
        try:
            p.stdout.close()
        except OSError:
            pass


_live_backends: "set[ClaudeCodeBackend]" = set()
_live_lock = threading.Lock()
_reaper_started = False


def _start_reaper() -> None:
    """One thread for the whole daemon: closes idle long-lived claude processes."""
    global _reaper_started
    if _reaper_started:
        return
    _reaper_started = True

    def loop():
        while True:
            time.sleep(60)
            with _live_lock:
                backends = list(_live_backends)
            now = time.monotonic()
            for b in backends:
                if b._proc is not None and not b._in_turn and now - b._proc_used > CLAUDE_IDLE_SECONDS and now > b._bg_until:
                    b.close()

    threading.Thread(target=loop, daemon=True, name="kcoder-claude-reaper").start()


def close_all_claude() -> None:
    """Daemon shutdown: end every session's long-lived claude process."""
    with _live_lock:
        backends = list(_live_backends)
    for b in backends:
        b.close()


class ClaudeCodeBackend:
    """Runs turns on the `claude` CLI.

    One claude process lives per session and takes each turn over stream-json
    stdin. Earlier kcoder spawned `claude -p --resume` for every turn, and
    Claude Code brings its claude.ai connectors (Gmail, Linear, Higgsfield ...)
    up without waiting for them, so the first model call of every turn went
    out with the connectors still connecting: the model was told they had
    "disconnected", then a second later that they were back, every turn. A
    process that stays up keeps those connections (and the warm start) across
    turns. The process is replaced when the launch arguments change (model,
    effort, trust, system prompt, settings), when the Claude session it holds
    is reset (clear, edit-and-resend, checkpoint), when it died, or after
    CLAUDE_IDLE_SECONDS without a turn; one-off calls (recaps, which pass
    claude_args) always run their own short-lived process.
    """
    kind = "claude"

    def __init__(self, provider: Provider):
        self.provider = provider
        self.session_id: str | None = None   # Claude Code's own session, persisted by the daemon
        self._proc = None                    # the long-lived claude process, if one is up
        self._proc_key: str | None = None    # the launch arguments it was started with (a hash)
        self._proc_session: str | None = None   # the Claude session it holds
        self._proc_model: str | None = None  # the model its init message named (plan default sessions)
        self._proc_lines: queue.Queue | None = None
        self._proc_err: list | None = None   # bounded tail of its stderr
        self._proc_used = time.monotonic()
        self._in_turn = False
        # Claude Code keeps working after a turn's result when the turn left background work running (an
        # Agent or a Bash with run_in_background): when that work finishes it takes the notification and
        # writes its report on its own. The reader notices that output between turns (under _turn_lock, so
        # a turn starting at the same moment sees it too) and calls on_unprompted, which the engine answers
        # with a turn that only reads (continue_turn); otherwise the report sat in the pipe and the next
        # turn threw it away.
        self._turn_lock = threading.Lock()
        self._unprompted = False
        self.on_unprompted = None
        self._bg_until = 0.0                 # monotonic: background work may still report until then (the reaper waits)
        self._proc_started: float | None = None   # when the process began (epoch): background work launched before it is not its work

    def validate(self) -> None:
        if not claude_available():
            raise RuntimeError("the `claude` CLI is not installed")
        subprocess.run([claude_path() or CLAUDE_BIN, "--version"], capture_output=True, timeout=20)

    # ---- the long-lived process ------------------------------------------------

    @property
    def process_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close(self) -> None:
        """End the session's claude process (idle, session reset, shutdown, archive)."""
        proc, self._proc = self._proc, None
        self._proc_key = self._proc_session = self._proc_model = None
        self._proc_lines = None
        self._proc_started = None
        with self._turn_lock:
            self._unprompted = False       # a report that process was writing is gone with it
        with _live_lock:
            _live_backends.discard(self)
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()     # EOF: Claude Code finishes and exits by itself
        except (BrokenPipeError, OSError):
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _kill(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def detach(self) -> bool:
        """kcoderd is stopping while this session has background work running: leave the process with
        its holder, for the next kcoderd to pick up (adopt). False when there is nothing to leave."""
        proc = self._proc
        if not isinstance(proc, HeldProc) or proc.poll() is not None:
            return False
        self._proc = None
        self._proc_key = self._proc_session = self._proc_model = None
        self._proc_lines = None
        with _live_lock:
            _live_backends.discard(self)
        proc.detach()
        return True

    def adopt(self, folder: str | None) -> bool:
        """Pick up the claude process an earlier kcoderd left with its holder: connect, and read on
        from what it wrote meanwhile (a report on finished background work starts a turn as usual)."""
        from . import holder
        if not folder or self._proc is not None:
            return False
        record = holder.read_record(folder)
        if not record:
            return False
        if not holding() or not self.session_id or not compat.pid_alive(int(record.get("claude_pid") or 0)):
            holder.stop(folder)
            return False
        try:
            proc = HeldProc(record, folder)
        except (OSError, KeyError, ValueError) as exc:
            logging.getLogger("kcoderd").warning("claude: could not pick up the process in %s: %s", folder, exc)
            holder.stop(folder)
            return False
        self._proc = proc              # before the readers start: an unprompted report checks `proc is self._proc`
        self._proc_key = str(record.get("key") or "")
        self._proc_session = self.session_id
        self._proc_model = None
        self._proc_used = time.monotonic()
        self._proc_started = float(record.get("started") or 0) or None
        self._bg_until = time.monotonic() + CLAUDE_BACKGROUND_SECONDS
        _, self._proc_lines, self._proc_err = self._readers(proc, watch=True)
        with _live_lock:
            _live_backends.add(self)
        _start_reaper()
        return True

    def _spawn(self, args: list, cwd: str, env: dict, watch: bool = False, hold: tuple | None = None):
        proc = None
        if hold and hold[0] and holding():
            try:
                proc = _spawn_held(args, cwd, env, hold[0], hold[1])
            except Exception as exc:  # noqa: BLE001 - the plain way still works
                logging.getLogger("kcoderd").warning("claude: no holder (%s); starting it directly", exc)
        if proc is None:
            proc = _spawn_claude(args, cwd, env=env)
        if watch:
            self._proc = proc          # before the readers start (see adopt)
        return self._readers(proc, watch)

    def _readers(self, proc, watch: bool = False):
        lines: queue.Queue = queue.Queue()
        err: list = []

        def reader():
            for line in proc.stdout:
                start = False
                with self._turn_lock:
                    lines.put(line)
                    if watch and not self._in_turn and not self._unprompted and proc is self._proc and _starts_reply(line):
                        self._unprompted = start = True
                cb = self.on_unprompted if start else None
                if cb is not None:
                    try:
                        if cb() is False:          # a turn is just ending or starting: ask again in a moment
                            self._ask_again(proc)
                    except Exception:  # noqa: BLE001 - the reader must keep reading
                        logging.getLogger("kcoderd").exception("claude: unprompted report")
            lines.put(None)

        def err_reader():      # a pipe nobody reads blocks the child once it fills
            for line in proc.stderr:
                err.append(line)
                if len(err) > 200:
                    del err[:100]

        threading.Thread(target=reader, daemon=True).start()
        threading.Thread(target=err_reader, daemon=True).start()
        return proc, lines, err

    # ---- a turn ------------------------------------------------------------------

    def run_turn(self, messages: list, model: str, system: str, hooks) -> None:
        from .engine import Interrupted

        from . import accounts
        account = accounts.normalize(getattr(hooks, "claude_account", None))   # which Claude account this session runs on
        auth = claude_auth(refresh=True, account=account)   # ~0.2s; a stale "on plan" must never let a turn through
        blocked = plan_block_for(model, auth.get("email"))   # a limit counts only for the account that reached it
        if blocked:
            scope = "all" if plan_limits(auth.get("email")).get("all") else model_family(model)
            raise PlanLimitReached(plan_limit_message(scope, blocked.get("limit"), blocked.get("until"), credits=False, model=model),
                                   resets_at=blocked.get("until"), scope=scope, limit=blocked.get("limit"))
        reason = not_on_plan_reason(auth)
        if reason:
            raise NotOnPlan(reason)

        last = messages[-1]
        prompt = _prompt_text(last)
        blocks = _prompt_blocks(last)      # text + image blocks: sent as a stream-json user message
        if not self.session_id and not getattr(hooks, "claude_args", None):
            # No Claude session to resume, yet the chat has earlier turns: the message was edited, a turn
            # was undone, or this is a fork. Claude Code cannot rewind, so it starts over, and it used to
            # start with the new message alone, knowing nothing of what the pane shows above it.
            earlier = _carried_history(messages[:-1])
            if earlier:
                prompt = earlier + prompt
                if blocks is not None:
                    blocks = [{"type": "text", "text": earlier}] + blocks
        trust = getattr(hooks, "trust", "read")
        one_off = bool(getattr(hooks, "claude_args", None))   # recaps: own process, --tools "" etc.
        args = [CLAUDE_BIN, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        if not one_off or blocks is not None:
            args += ["--input-format", "stream-json"]
        from . import routing
        pinned = bool(model) and model != routing.PLAN_DEFAULT
        if pinned:
            args += ["--model", model]
        # else: no flag, Claude Code chooses as in the terminal; the model it picked is read from the stream below
        effort = effort_level()
        if effort:
            args += ["--effort", effort]
        if trust == "auto":
            args += ["--dangerously-skip-permissions"]
        elif trust == "write":
            args += ["--permission-mode", "acceptEdits"]
        elif trust == "dry":
            args += ["--permission-mode", "plan"]     # dry run: Claude Code reads and plans, edits are off
        else:
            args += ["--permission-mode", "default"]   # headless: anything needing approval is denied
        if not one_off and getattr(hooks, "sid", None):
            from . import paths
            updir = os.path.join(paths.SESSIONS_DIR, str(hooks.sid), "uploads")
            if os.path.isdir(updir):       # files attached to a message live outside the project: let Claude read them
                args += ["--add-dir", updir]
        for extra in getattr(hooks, "extra_dirs", None) or []:      # a business routine reads its project folders from the notes folder
            if os.path.isdir(extra):
                args += ["--add-dir", extra]
        if system:
            args += ["--append-system-prompt", system]
        settings = _claude_settings(getattr(hooks, "sid", None))
        if settings:
            args += ["--settings", settings]
        if not one_off and getattr(hooks, "sid", None):
            from . import browser, paths
            if browser.enabled():      # the session browser's tools (kcoder/browser_mcp.py), beside the user's own MCP servers
                args += ["--mcp-config", json.dumps({"mcpServers": {"kcoder_browser": {
                    "command": sys.executable, "args": ["-P", "-m", "kcoder.browser_mcp", "--sid", str(hooks.sid), "--data-dir", paths.DATA_DIR]}}})]
        if not one_off:
            from . import skills
            try:
                agents = skills.agents_file()     # the enabled skills, as Claude Code custom agents
            except Exception as exc:  # noqa: BLE001 - a bad skill file must not stop a turn
                logging.getLogger("kcoderd").warning("skills: %s", exc)
                agents = None
            if agents:
                args += ["--agents", agents]
        args += list(getattr(hooks, "claude_args", None) or [])
        args = _args_as_files(args)
        cwd = getattr(hooks, "cwd", None) or os.getcwd()
        env = _claude_env()
        if getattr(hooks, "session_env", None):
            env.update({k: v for k, v in hooks.session_env().items() if v})
        env.update(accounts.env(account))      # an added account: its own Claude Code folder, so its own sign-in
        import hashlib
        key = hashlib.sha256(json.dumps([args, cwd, sorted(env.items())]).encode()).hexdigest()

        reused = False
        carry = False
        if one_off:
            spawn_args = list(args)
            if self.session_id:
                spawn_args += ["--resume", self.session_id]
            proc, lines, err = self._spawn(spawn_args, cwd, env)
        else:
            if self.process_alive and self._proc_key == key and self._proc_session and self._proc_session == self.session_id:
                proc, lines, err = self._proc, self._proc_lines, self._proc_err
                reused = True
                with self._turn_lock:
                    self._in_turn = True
                    carry = self._unprompted     # Claude Code is already reporting on background work: read that first
                    self._unprompted = False
                    while not carry:            # nothing from the previous turn may count for this one
                        try:
                            lines.get_nowait()
                        except queue.Empty:
                            break
            else:
                self.close()
                spawn_args = list(args)
                if self.session_id:
                    spawn_args += ["--resume", self.session_id]
                started = time.time()
                proc, lines, err = self._spawn(spawn_args, cwd, env, watch=True, hold=(hold_dir(getattr(hooks, "sid", None)), key))
                self._proc_started = started
                self._proc, self._proc_lines, self._proc_err = proc, lines, err
                self._proc_key = key
                self._proc_session = self.session_id
                self._proc_model = None
                with _live_lock:
                    _live_backends.add(self)
                _start_reaper()
        self._in_turn = True
        if reused and not pinned and self._proc_model and hasattr(hooks, "model_used"):
            hooks.model_used(self._proc_model)    # the init message came with the first turn; name the model again

        def write_prompt():
            try:
                if one_off and blocks is None:
                    proc.stdin.write(prompt)
                else:
                    content = blocks if blocks is not None else prompt
                    proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
                proc.stdin.flush()
                if one_off:
                    proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        self._read_turn(proc, lines, err, messages, model, pinned, hooks, None if carry else write_prompt, write_prompt if carry else None)

    def continue_turn(self, messages: list, model: str, hooks) -> None:
        """Claude Code started a turn of its own (background work it launched has finished and it is
        reporting): stream that turn into the session like any other, sending nothing."""
        from . import routing
        with self._turn_lock:
            self._unprompted = False
            if not self.process_alive:
                return
            self._in_turn = True
        pinned = bool(model) and model != routing.PLAN_DEFAULT
        self._read_turn(self._proc, self._proc_lines, self._proc_err, messages, model, pinned, hooks, None, None)

    def _ask_again(self, proc) -> None:
        """Claude Code is writing a report and the engine could not take it yet (a turn was ending or
        about to start). Offer it again until a turn reads it; it used to wait for the next message, and
        that message's turn then threw it away."""
        def run():
            for _ in range(150):
                time.sleep(0.2)
                if not self._unprompted or proc is not self._proc or self._in_turn:
                    return
                cb = self.on_unprompted
                try:
                    if cb is None or cb() is not False:
                        return
                except Exception:  # noqa: BLE001
                    return
        threading.Thread(target=run, daemon=True, name="kcoder-report-wait").start()

    def _more_reports(self, proc, lines) -> None:
        """A turn on the long-lived process is over. If more of Claude Code's own turns are already
        waiting in the queue (several background tasks finished together, or while kcoderd was down),
        read them too, one turn each: only the first one was read before, the rest were dropped."""
        with self._turn_lock:
            if self._unprompted or self._in_turn or proc is not self._proc:
                return
            with lines.mutex:
                waiting = list(lines.queue)
            if not any(ln is not None and _starts_reply(ln) for ln in waiting):
                return
            self._unprompted = True
        self._ask_again(proc)

    def _stop_turn(self, proc, lines, hooks) -> bool:
        """The turn was stopped. Ending the process (what a stop otherwise does) would end the agents,
        commands and workflows the session left running in the background with it, so when there are
        any, ask Claude Code to stop just the turn (the stream-json `interrupt` control request) and
        read up to the result that closes it. False when that did not work out within STOP_SECONDS, or
        there is nothing in the background to keep: the caller ends the process as before."""
        keep = getattr(hooks, "background_busy", None)
        try:
            wanted = bool(keep and keep()) or self._bg_until > time.monotonic()   # tracked work, or some this turn just started
        except Exception:  # noqa: BLE001
            wanted = False
        if not wanted or proc is not self._proc or proc.poll() is not None:
            return False
        try:
            proc.stdin.write(json.dumps({"type": "control_request", "request_id": f"kcoder-stop-{int(time.time() * 1000)}",
                                         "request": {"subtype": "interrupt"}}) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            return False
        deadline = time.monotonic() + STOP_SECONDS
        while time.monotonic() < deadline:
            try:
                line = lines.get(timeout=0.25)
            except queue.Empty:
                if proc.poll() is not None:
                    return False
                continue
            if line is None:
                return False
            try:
                d = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(d, dict) and d.get("type") == "result":
                self.session_id = d.get("session_id") or self.session_id
                self._proc_session = self.session_id
                return True
        return False

    def _read_turn(self, proc, lines, err, messages: list, model: str, pinned: bool, hooks, write, after_result) -> None:
        """Read one turn's stream-json up to its result. `write` sends the prompt first; `after_result`
        (a turn whose prompt waits for Claude Code to finish reporting) sends it after the first result."""
        from .engine import Interrupted
        from . import accounts
        account = accounts.normalize(getattr(hooks, "claude_account", None))   # whose limits and usage this turn reports

        self._in_turn = True
        self._proc_used = time.monotonic()
        if hasattr(hooks, "proc"):
            hooks.proc = proc
        if write is not None:
            write()

        emit = getattr(hooks, "emit", None)
        blocks: list = []          # content blocks of the current assistant message
        text = ""                  # text of the current streaming text block
        streaming = False
        got_result = False
        pending_tools: dict[str, str] = {}
        prog_in = prog_out = 0      # running token totals for the live status line
        context = 0                 # prompt size of the latest model call (= the context the session is at)

        def flush_assistant():
            nonlocal blocks
            if blocks:
                messages.append({"role": "assistant", "content": blocks})
                blocks = []

        def drop():
            """This process is done for: kill it and forget it."""
            _kill(proc)
            if proc is self._proc:
                self._proc = None
                self._proc_key = self._proc_session = None
                self._proc_started = None
                self._unprompted = False
                with _live_lock:
                    _live_backends.discard(self)

        try:
            while True:
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    check = getattr(hooks, "_check_interrupt", None)
                    if check:
                        check()
                    if proc.poll() is not None and lines.empty():
                        break        # died between lines: fall through to the exit-code report
                    continue
                if line is None:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = d.get("type")
                if t == "system" and d.get("subtype") == "init":
                    self.session_id = d.get("session_id") or self.session_id
                    if proc is self._proc:
                        self._proc_session = self.session_id
                        self._proc_model = str(d["model"]) if d.get("model") else None
                    if not pinned and d.get("model") and hasattr(hooks, "model_used"):
                        hooks.model_used(str(d["model"]))    # the plan's choice: name it in the pane and the usage log
                    src = d.get("apiKeySource")
                    if src not in (None, "none", "oauth"):
                        drop()
                        forget_claude_auth()
                        raise NotOnPlan(f"Claude Code picked up a per-token credential ({src}) instead of your Claude plan.")
                elif t == "rate_limit_event":
                    info = d.get("rate_limit_info") or {}
                    limit = info.get("rateLimitType")
                    resets = info.get("resetsAt")
                    resets = float(resets) / (1000.0 if resets and float(resets) > 1e11 else 1.0) if resets else None
                    credits = bool(info.get("isUsingOverage"))
                    util = info.get("utilization")
                    # The top-level utilization comes only with a warning; unifiedWindows carries every
                    # window (5-hour, weekly, weekly Fable) on each report, so a meter also falls after a reset.
                    reports = {}
                    for wk, w in (info.get("unifiedWindows") or {}).items():
                        if isinstance(w, dict) and w.get("utilization") is not None:
                            wr = w.get("resetsAt")
                            reports[wk] = (w["utilization"], float(wr) / (1000.0 if float(wr) > 1e11 else 1.0) if wr else None, None)
                    whole = bool(reports)              # unifiedWindows names every window this plan has
                    if util is not None and limit:
                        reports[limit] = (util, resets, info.get("status"))
                    if whole:                          # first, so the frames sent for the windows below carry the trimmed list
                        try:
                            keep_plan_windows(reports, account)
                        except Exception:  # noqa: BLE001 - bookkeeping never stops a turn
                            pass
                    for wk, (wu, wr, ws) in reports.items():
                        try:
                            prev = _load_usage(account).get(wk) or {}
                            record_plan_usage(wk, float(wu), wr, ws if ws is not None else (prev.get("status") if prev.get("resets_at") == wr else ""), account)
                            if getattr(hooks, "plan_usage", None):
                                hooks.plan_usage(wk, float(wu), wr, ws, prev.get("utilization"))
                        except Exception:  # noqa: BLE001 - bookkeeping never stops a turn
                            pass
                    if credits or info.get("status") == "rejected":
                        drop()
                        scope = _LIMIT_SCOPE.get(limit or "", "all")
                        msg = plan_limit_message(scope, limit, resets, credits=credits, model=model)
                        _block(scope, resets or time.time() + 3600, limit, msg, account)
                        raise PlanLimitReached(msg, resets_at=resets, scope=scope, limit=limit)
                    if info.get("status") == "allowed_warning" and not getattr(self, "_warned", None) == limit:
                        self._warned = limit
                        hooks.notice(f"Close to your {_LIMIT_LABEL.get(limit or '', 'plan limit')} (resets {_when(resets)}). "
                                     "kcoder stops at the limit instead of using credits.")
                elif t == "stream_event":
                    ev = d.get("event") or {}
                    et = ev.get("type")
                    if et == "content_block_start" and (ev.get("content_block") or {}).get("type") == "text":
                        text = ""
                        streaming = True
                        if emit:
                            emit("assistant_start")
                    elif et == "content_block_delta":
                        delta = ev.get("delta") or {}
                        if delta.get("type") == "text_delta" and streaming:
                            piece = delta.get("text") or ""
                            text += piece
                            if emit and piece:
                                emit("text", delta=piece)
                    elif et == "content_block_stop" and streaming:
                        streaming = False
                        if emit:
                            emit("assistant_end", text=text)
                elif t == "assistant":
                    mu = (d.get("message") or {}).get("usage") or {}
                    if mu:
                        call_in = int(mu.get("input_tokens") or 0) + int(mu.get("cache_read_input_tokens") or 0) + int(mu.get("cache_creation_input_tokens") or 0)
                        context = call_in or context
                        if hasattr(hooks, "progress"):
                            prog_in += call_in
                            prog_out += int(mu.get("output_tokens") or 0)
                            hooks.progress(prog_in, prog_out)
                    for b in (d.get("message") or {}).get("content") or []:
                        bt = b.get("type")
                        if bt == "text":
                            blocks.append({"type": "text", "text": b.get("text", "")})
                            if not emit:
                                hooks.on_stream(iter([b.get("text", "")]))
                        elif bt == "tool_use":
                            blocks.append({"type": "tool_use", "id": b.get("id"), "name": b.get("name"), "input": b.get("input") or {}})
                            pending_tools[b.get("id")] = b.get("name")
                            if (b.get("input") or {}).get("run_in_background"):
                                self._bg_until = time.monotonic() + CLAUDE_BACKGROUND_SECONDS
                            desc = describe_claude_tool(b.get("name"), b.get("input") or {})
                            if hasattr(hooks, "on_external_tool_call"):
                                hooks.on_external_tool_call(b.get("id"), b.get("name"), b.get("input") or {}, desc)
                elif t == "user":
                    flush_assistant()
                    results = []
                    for b in (d.get("message") or {}).get("content") or []:
                        if b.get("type") != "tool_result":
                            continue
                        content = b.get("content")
                        if isinstance(content, list):
                            content = "\n".join(x.get("text", "") for x in content if isinstance(x, dict))
                        content = str(content or "")
                        results.append({"type": "tool_result", "tool_use_id": b.get("tool_use_id"), "content": content,
                                        **({"is_error": True} if b.get("is_error") else {})})
                        if hasattr(hooks, "on_external_tool_result"):
                            hooks.on_external_tool_result(b.get("tool_use_id"), pending_tools.get(b.get("tool_use_id"), "tool"),
                                                          content, bool(b.get("is_error")))
                    if results:
                        messages.append({"role": "user", "content": results})
                elif t == "result":
                    got_result = True
                    self.session_id = d.get("session_id") or self.session_id
                    if proc is self._proc:
                        self._proc_session = self.session_id
                    # The result's usage is the sum over every model call of the turn (what the
                    # turn cost), not the size of the conversation: a turn with ten tool calls
                    # at 30k context reports 300k input. The context the session is at is the
                    # prompt size of the last call, taken from the assistant messages above.
                    u = d.get("usage") or {}
                    cr = int(u.get("cache_read_input_tokens") or 0)
                    cw = int(u.get("cache_creation_input_tokens") or 0)
                    total_in = int(u.get("input_tokens") or 0) + cr + cw
                    hooks.usage(total_in, int(u.get("output_tokens") or 0), cache_read=cr, cache_write=cw,
                                cost=float(d.get("total_cost_usd") or 0.0), context=min(context, total_in) if context else None)
                    if d.get("is_error") or d.get("subtype") not in (None, "success"):
                        sub = d.get("subtype") or ""
                        text_ = f"{sub} {str(d.get('result') or '')}" if sub != "success" else str(d.get("result") or "")
                        low = text_.lower()
                        if any(k in low for k in ("usage limit", "hit your limit", "session limit", "weekly limit",
                                                  "credit balance", "out of usage", "extra usage", "out of credits")):
                            drop()
                            raise PlanLimitReached("Claude Code: " + text_.strip()[:300] +
                                                   ". kcoder stopped instead of spending credits.", scope="all")
                        if any(k in text_.lower() for k in _OUTAGE_TEXT):
                            drop()
                            raise ProviderOutage(f"Claude Code: {text_.strip()[:200]}")
                        failure = _claude_api_failure(text_, model)
                        if failure is not None:     # a refused sign-in (401) or a model the plan cannot use: say so, with the way out
                            drop()
                            if isinstance(failure, NotOnPlan):
                                forget_claude_auth()
                            raise failure
                        hooks.notice(f"Claude Code: {d.get('subtype')}: {str(d.get('result') or '')[:500]}")
                    if after_result is not None:     # that was Claude Code's own report; now the message this turn carries
                        if hasattr(hooks, "reset_text"):
                            hooks.reset_text()        # a summary must not begin with that report
                        after_result()
                        after_result = None
                        got_result = False
                        continue
                    if proc is self._proc:
                        break        # the turn is over; the process stays up for the next one
        except Interrupted:
            if not self._stop_turn(proc, lines, hooks):
                drop()
            raise
        finally:
            self._in_turn = False
            self._proc_used = time.monotonic()
            if hasattr(hooks, "proc"):
                hooks.proc = None
        flush_assistant()
        if got_result and proc is self._proc:
            self._more_reports(proc, lines)
            return
        if proc is self._proc:         # EOF without a result: the long-lived process is gone
            self._proc = None
            self._proc_key = self._proc_session = None
            with _live_lock:
                _live_backends.discard(self)
        try:
            code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill(proc)
            code = proc.wait(timeout=5)
        if not got_result:
            time.sleep(0.1)           # let the stderr reader catch the last lines
            err = "".join(err or []).strip()
            if "not logged in" in err.lower() or "login" in err.lower():
                forget_claude_auth()
                raise NotOnPlan("Claude Code is not signed in to your Claude account.")
            failure = _claude_api_failure(err, model)
            if failure is not None:
                if isinstance(failure, NotOnPlan):
                    forget_claude_auth()
                raise failure
            if code in (143, -15, 137, -9):
                raise RuntimeError(f"Claude Code was stopped from outside this turn ({'SIGKILL' if code in (137, -9) else 'SIGTERM'}, exit {code}): "
                                   "another kcoderd instance, a kill command, or the system ended it. Nothing was re-run; send the message again.")
            raise RuntimeError(f"claude exited with {code}: {err[-600:] or 'no output'}")


# flag -> (the flag that takes a file instead, the file's ending)
_FILE_FLAGS = {"--append-system-prompt": ("--append-system-prompt-file", ".txt"), "--system-prompt": ("--system-prompt-file", ".txt"),
               "--settings": ("--settings", ".json"), "--mcp-config": ("--mcp-config", ".json")}


def _args_as_files(args: list) -> list:
    """On Windows `claude` is often a .cmd shim (an npm install), and cmd.exe cuts a command line at
    its first newline: everything after the first line of the system prompt was lost, the settings
    with kcoder's approval hook and the --agents file among it, and JSON arguments lost their quotes.
    So there the long values go in as files, which Claude Code takes for each of these flags.
    (KCODER_ARG_FILES=1 does the same anywhere, for tests.)"""
    if not (compat.WINDOWS or os.environ.get("KCODER_ARG_FILES") == "1"):
        return args
    import hashlib
    from . import paths
    folder = os.path.join(paths.DATA_DIR, "claude-args")
    out = []
    i = 0
    while i < len(args):
        flag = args[i]
        swap = _FILE_FLAGS.get(flag)
        if swap and i + 1 < len(args):
            value = str(args[i + 1])
            try:
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, hashlib.sha256(value.encode("utf-8")).hexdigest()[:20] + swap[1])
                if not os.path.exists(path):
                    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
                        f.write(value)
                    os.replace(path + ".tmp", path)
                out += [swap[0], path]
            except OSError:
                out += [flag, value]
            i += 2
            continue
        out.append(flag)
        i += 1
    return out


CARRY_CHARS = 60_000


def _carried_history(messages: list) -> str:
    """The earlier turns of a chat as text, for a Claude session that starts without them."""
    from . import chatlog
    from .engine import REPORT_NOTE
    lines = []
    for m in messages:
        if m.get("role") == "user" and chatlog.is_user_turn(m):
            t = chatlog.user_text(m).strip()
            if t and t != REPORT_NOTE:
                lines.append("User: " + t)
        elif m.get("role") == "assistant":
            t = chatlog.assistant_text(m).strip()
            if t:
                lines.append("Assistant: " + t)
    if not lines:
        return ""
    body = "\n\n".join(lines)
    if len(body) > CARRY_CHARS:
        body = "[...]\n" + body[-CARRY_CHARS:]
    return ("[The conversation so far in this chat, as text. It is given this way because the chat was edited, "
            "rewound or forked, so this is a new Claude Code session. Tool calls are left out; the files on disk are the record of the work.]\n\n"
            + body + "\n\n[The message to answer now]\n\n")


def _prompt_text(msg: dict) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def _prompt_blocks(msg: dict) -> list | None:
    """The user message as Anthropic content blocks when it carries images
    (Claude Code only takes images over stream-json input); None for text."""
    content = msg.get("content")
    if not isinstance(content, list):
        return None
    out = []
    imgs = 0
    for b in content:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            out.append({"type": "text", "text": b.get("text", "")})
        elif b.get("type") == "image":
            out.append(b)
            imgs += 1
        elif b.get("type") == "image_url":   # an OpenAI-style block from an older history
            url = (b.get("image_url") or {}).get("url") or ""
            if url.startswith("data:"):
                header, _, data = url.partition(",")
                out.append({"type": "image", "source": {"type": "base64", "media_type": header[5:].split(";")[0] or "image/png", "data": data}})
                imgs += 1
    return out if imgs else None


def _kill(proc) -> None:
    from . import compat
    try:
        compat.kill_tree(proc.pid)
    except (ProcessLookupError, PermissionError, AttributeError):
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass


def make_backend(provider: Provider, api_key: str | None, base_url: str | None = None):
    if provider.kind == "claude":
        return ClaudeCodeBackend(provider)
    if provider.kind == "cli":
        from .agents import CliAgentBackend
        return CliAgentBackend(provider)
    if provider.kind == "anthropic":
        return AnthropicBackend(provider, api_key)
    return OpenAIBackend(provider, api_key or "", base_url)
