"""The one place the tool asks an AI anything.

AI is an optional add-on: the tool works with no AI at all. The student picks whatever they
already have in `[ai]` (data/search-preferences.local.toml):

    backend = "none" | "claude" | "codex" | "copilot" | "openai_compatible"

* claude            the claude CLI on a Claude subscription (connectors/claude_cli.py).
* codex             `codex exec` on a ChatGPT login: read-only sandbox, no repo, final message only.
* copilot           the GitHub Copilot CLI in non-interactive mode, write and shell tools denied.
                    Flags from GitHub's docs; not yet run on a real install (mocked test only).
* openai_compatible any OpenAI-style chat endpoint (`base_url`): a free Groq key, or Ollama on the
                    student's own computer. Free unless `price_in_per_m` / `price_out_per_m` are set;
                    a priced endpoint needs SPEND_OK=1 and obeys the daily and per-run dollar caps.

Every CLI backend receives the prompt on STDIN, never as a multi-line argument: a Windows
npm-installed `.cmd` shim ends the command line at the first newline.

The API key lives in <home>/data/ai.local.env (`JOBHUNT_AI_KEY=...`, owner-only where the OS
supports it), never in the prefs file, never in a log or an error message.

Entry points: `available()`, `complete()` (plain text in, text out) and `call()`, a dict-returning
adapter with the `claude_cli.complete` shape that autotailor and tailor_answers use.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import requests

from jobhunt import paths
from jobhunt.connectors import claude_cli
from jobhunt.connectors.openrouter import SpendGateError

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 300
KEY_FILE = "ai.local.env"
KEY_VAR = "JOBHUNT_AI_KEY"
_JSON_RULE = "Reply with exactly one JSON value and nothing else: no markdown fences, no commentary."
_COPILOT_INSTRUCTION = "Do the task given on standard input. Reply with only the final answer."
_SIGNED_OUT = re.compile(
    r"not logged in|log ?in|sign ?in|unauthori[sz]ed|authenticat|credential|\b401\b|\b403\b",
    re.IGNORECASE,
)
# Env vars that would move a CLI off the student's login onto a metered key.
_STRIPPED_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL")
_ERROR_CHARS = 200


class AIUnavailableError(SpendGateError):
    """No usable AI right now (off, not installed, signed out, no key, unreachable). A
    SpendGateError so every existing "backend unavailable, degrade" branch covers it."""


# ---- configuration -------------------------------------------------------------------------


def _config(cfg=None):
    if cfg is not None:
        return cfg
    from jobhunt import eligibility

    return eligibility.user_preferences().ai


def effective_backend(cfg=None) -> str:
    """The backend that will run: the [ai] one, else "claude" if its CLI is installed (today's
    behaviour for existing users, logged), else "none"."""
    cfg = _config(cfg)
    if cfg.backend:
        return cfg.backend
    if claude_cli.cli_found():
        logger.info("ai: [ai] backend not set; using the claude CLI found on this computer")
        return "claude"
    return "none"


def _call_backend(cfg) -> str:
    """Like effective_backend but an unset backend always means claude, so a missing CLI
    fails with the same message it always has. Only an explicit "none" turns AI off."""
    return cfg.backend or "claude"


def key_path() -> Path:
    return paths.data_dir() / KEY_FILE


def _read_key() -> str:
    path = key_path()
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                name, sep, value = line.partition("=")
                if sep and name.strip() == KEY_VAR:
                    return value.strip().strip("'\"")
        except OSError:
            pass
    return os.environ.get(KEY_VAR, "").strip()


def save_key(key: str) -> Path:
    """Write the API key to data/ai.local.env, owner-only where the OS supports it."""
    key = key.strip()
    if not key or "\n" in key or "\r" in key:
        raise ValueError("the key must be a single line")
    path = key_path()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"{KEY_VAR}={key}\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _is_local(base_url: str) -> bool:
    return urlsplit(base_url).hostname in {"localhost", "127.0.0.1", "::1"}


def _priced(cfg) -> bool:
    return cfg.price_in_per_m > 0 or cfg.price_out_per_m > 0


def _binary(name: str) -> str | None:
    env_bin = os.environ.get(f"JOBHUNT_{name.upper()}_BIN")
    if env_bin:
        return env_bin if Path(env_bin).expanduser().is_file() else None
    return shutil.which(name)  # honours PATHEXT on Windows


def available(cfg=None) -> tuple[bool, str]:
    """(usable, plain-English reason). Cheap: checks installation and settings, makes no call."""
    cfg = _config(cfg)
    backend = effective_backend(cfg)
    if backend == "none":
        return False, "AI is off. Everything still works without it. Set [ai] backend to turn it on."
    if backend == "claude":
        if claude_cli.cli_found():
            return True, "the claude CLI is installed"
        return False, "the claude CLI is not installed (install Claude Code and sign in)"
    if backend in ("codex", "copilot"):
        if _binary(backend):
            return True, f"the {backend} CLI is installed"
        return False, f"the {backend} CLI is not installed"
    if backend == "openai_compatible":
        if not cfg.base_url:
            return False, "[ai] base_url is not set"
        if not cfg.model:
            return False, "[ai] model is not set (the endpoint needs a model name)"
        if not _is_local(cfg.base_url) and not _read_key():
            return False, f"no API key: put {KEY_VAR}=... in data/{KEY_FILE}"
        if _priced(cfg) and os.environ.get("SPEND_OK") != "1":
            return False, "this endpoint is priced; set SPEND_OK=1 to allow the spend"
        return True, "endpoint settings look complete"
    return False, f"unknown backend {backend!r}"


# ---- CLI backends --------------------------------------------------------------------------


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _STRIPPED_ENV}


def _short(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:_ERROR_CHARS]
    return ""


def _run_cli(argv: list[str], prompt: str, timeout_s: int, name: str, workdir: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=workdir,
            env=_clean_env(),
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"the {name} CLI timed out after {timeout_s}s") from None
    except OSError as exc:
        raise AIUnavailableError(f"the {name} CLI could not start: {exc.strerror or type(exc).__name__}") from None


def _cli_failure(name: str, proc: subprocess.CompletedProcess, hint: str) -> Exception:
    detail = _short(proc.stderr) or _short(proc.stdout)
    if _SIGNED_OUT.search(detail or ""):
        return AIUnavailableError(f"the {name} CLI says you are signed out or not allowed: {detail}. {hint}")
    return RuntimeError(f"the {name} CLI exited {proc.returncode}: {detail}".rstrip(": "))


def codex_argv(binary: str, workdir: str, out_file: str, model: str = "") -> list[str]:
    argv = [
        binary,
        "exec",
        "-s",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--color",
        "never",
        "-C",
        workdir,
        "-o",
        out_file,
    ]
    if model:
        argv += ["-m", model]
    return argv + ["-"]  # "-": read the instructions from stdin


def copilot_argv(binary: str, model: str = "") -> list[str]:
    # Flags checked against GitHub's CLI programmatic reference (2026-12-09): `-p` runs one
    # prompt non-interactively, `-s` prints only the agent's answer, and with no permission
    # flags any tool needing approval is denied; the explicit denials make that certain.
    # Still unverified on a real install: piped stdin (the docs mention "a piped prompt" but
    # give no example). The task arrives on stdin, so the one-line argument has no newline.
    argv = [binary, "-s", "-p", _COPILOT_INSTRUCTION, "--deny-tool=write", "--deny-tool=shell"]
    if model:
        argv += ["--model", model]
    return argv


def _full_prompt(prompt: str, system: str | None) -> str:
    return f"{system}\n\n{prompt}" if system else prompt


def _codex(prompt: str, system: str | None, model: str, timeout_s: int) -> str:
    binary = _binary("codex")
    if not binary:
        raise AIUnavailableError("the codex CLI is not installed (npm i -g @openai/codex, then codex login)")
    with tempfile.TemporaryDirectory(prefix="jobhunt-codex-") as workdir:
        out_file = str(Path(workdir) / "answer.txt")
        proc = _run_cli(codex_argv(binary, workdir, out_file, model), _full_prompt(prompt, system), timeout_s, "codex", workdir)
        if proc.returncode:
            raise _cli_failure("codex", proc, "Run `codex login` and choose your ChatGPT account.")
        try:
            text = Path(out_file).read_text(encoding="utf-8")
        except OSError:
            text = ""
    if not text.strip():
        raise RuntimeError("the codex CLI returned no answer")
    return text.strip()


def _copilot(prompt: str, system: str | None, model: str, timeout_s: int) -> str:
    binary = _binary("copilot")
    if not binary:
        raise AIUnavailableError("the copilot CLI is not installed (npm i -g @github/copilot, then sign in)")
    with tempfile.TemporaryDirectory(prefix="jobhunt-copilot-") as workdir:
        proc = _run_cli(copilot_argv(binary, model), _full_prompt(prompt, system), timeout_s, "copilot", workdir)
    if proc.returncode:
        raise _cli_failure("copilot", proc, "Run `copilot` once and sign in with GitHub.")
    if not proc.stdout.strip():
        raise RuntimeError("the copilot CLI returned no answer")
    return proc.stdout.strip()


# ---- OpenAI-compatible HTTP ----------------------------------------------------------------


def _estimate_cost(cfg, tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * cfg.price_in_per_m + tokens_out * cfg.price_out_per_m) / 1_000_000


def _http(cfg, prompt: str, system: str | None, max_tokens: int, timeout_s: int) -> tuple[str, int, int]:
    base = cfg.base_url.rstrip("/")
    host = urlsplit(base).hostname or "the endpoint"
    key = _read_key()
    if not _is_local(base) and not key:
        raise AIUnavailableError(f"no API key for {host}: put {KEY_VAR}=... in data/{KEY_FILE}")
    if not cfg.model:
        raise AIUnavailableError("[ai] model is not set (the endpoint needs a model name)")
    conn = None
    if _priced(cfg):
        if os.environ.get("SPEND_OK") != "1":
            raise AIUnavailableError("this endpoint is priced; set SPEND_OK=1 to allow the spend")
        from jobhunt import db, spend

        conn = db.connect()
        try:
            spend.check_budget(conn, _estimate_cost(cfg, max(1, (len(prompt) + 2) // 3), max_tokens))
        except spend.SpendCapError as exc:
            conn.close()
            raise AIUnavailableError(str(exc)) from None
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        try:
            response = requests.post(
                base + "/chat/completions",
                headers=headers,
                json={"model": cfg.model, "messages": messages, "max_tokens": max_tokens},
                timeout=timeout_s,
            )
        except requests.Timeout:
            raise RuntimeError(f"{host} did not answer within {timeout_s}s") from None
        except requests.RequestException:
            raise AIUnavailableError(f"cannot reach {host}: check [ai] base_url and your connection") from None
        if response.status_code in (401, 403):
            raise AIUnavailableError(f"{host} rejected the API key (HTTP {response.status_code})")
        if response.status_code == 429:
            raise AIUnavailableError(f"{host} says you hit its rate limit (HTTP 429); wait and retry")
        if response.status_code >= 400:
            raise RuntimeError(f"{host} returned HTTP {response.status_code}")
        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError(f"{host} sent a reply this tool cannot read") from None
        usage = data.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens", 0) or 0)
        tokens_out = int(usage.get("completion_tokens", 0) or 0)
        if conn is not None:
            from jobhunt import spend

            spend.record_spend(conn, None, _estimate_cost(cfg, tokens_in, tokens_out), job="ai", kind="complete")
    finally:
        if conn is not None:
            conn.close()
    return str(text).strip(), tokens_in, tokens_out


# ---- entry points --------------------------------------------------------------------------


def _strip_fences(text: str) -> str:
    match = re.fullmatch(r"\s*```[a-zA-Z]*\s*\n(.*?)\n?```\s*", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


def _dispatch(cfg, backend: str, prompt: str, system: str | None, max_tokens: int, timeout_s: int) -> tuple[str, int, int]:
    if backend == "none":
        raise AIUnavailableError("AI is off ([ai] backend = none); this step needs an AI tool")
    if backend == "claude":
        model = cfg.model if cfg.model in claude_cli.ALLOWED_MODELS else claude_cli.DEFAULT_MODEL
        out = claude_cli.complete(prompt, model=model, max_tokens=max_tokens, system=system, timeout_s=timeout_s)
        return out["text"], out["tokens_in"], out["tokens_out"]
    if backend == "codex":
        return _codex(prompt, system, cfg.model, timeout_s), 0, 0
    if backend == "copilot":
        return _copilot(prompt, system, cfg.model, timeout_s), 0, 0
    if backend == "openai_compatible":
        return _http(cfg, prompt, system, max_tokens, timeout_s)
    raise AIUnavailableError(f"unknown AI backend {backend!r}")


def complete(
    prompt: str,
    *,
    system: str | None = None,
    json: bool = False,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    max_tokens: int = 3000,
    cfg=None,
) -> str:
    """Ask the configured AI and return its text. With json=True the reply is asked to be one JSON
    value and any markdown fence around it is removed."""
    cfg = _config(cfg)
    backend = effective_backend(cfg)
    if json:
        system = f"{system}\n\n{_JSON_RULE}" if system else _JSON_RULE
    text, _, _ = _dispatch(cfg, backend, prompt, system, max_tokens, timeout_s)
    return _strip_fences(text) if json else text


def call(
    prompt: str,
    model: str = "",
    max_tokens: int = 1400,
    *,
    system: str | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
) -> dict:
    """`claude_cli.complete`-shaped adapter ({text, tokens_in, tokens_out, cost_usd, model}).

    With the claude backend (or none set) this is exactly `claude_cli.complete`, model alias and
    all, looked up at call time. Any other backend ignores the caller's claude alias and uses
    `[ai] model`."""
    cfg = _config()
    backend = _call_backend(cfg)
    if backend == "claude":
        return claude_cli.complete(prompt, model=model or claude_cli.DEFAULT_MODEL, max_tokens=max_tokens, system=system)
    text, tokens_in, tokens_out = _dispatch(cfg, backend, prompt, system, max_tokens, timeout_s)
    cost = _estimate_cost(cfg, tokens_in, tokens_out) if backend == "openai_compatible" and _priced(cfg) else 0.0
    return {
        "text": text,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": cost,
        "model": f"{backend}:{cfg.model or 'default'}",
    }


def check(cfg=None) -> tuple[bool, str]:
    """Run one tiny prompt to prove the backend works. Returns (ok, plain-English message)."""
    cfg = _config(cfg)
    ok, reason = available(cfg)
    if not ok:
        return False, reason
    try:
        reply = complete("Reply with OK", cfg=cfg, timeout_s=120, max_tokens=20)
    except AIUnavailableError as exc:
        return False, str(exc)
    except SpendGateError as exc:
        return False, f"not signed in or at its limit: {exc}"
    except Exception as exc:  # noqa: BLE001 - report any backend failure in plain words
        return False, f"{type(exc).__name__}: {exc}"
    if "ok" not in reply.lower():
        return False, f"the AI answered, but not with OK: {reply[:80]!r}"
    return True, "the AI answered OK"

