"""The optional AI add-on: [ai] prefs, backend selection, each backend's call shape.

No real CLI or network is touched: subprocess.run and requests.post are replaced.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from jobhunt import eligibility
from jobhunt.connectors import ai, claude_cli
from jobhunt.eligibility import AIConfig, load_ai

PROMPT = "Line one of the task.\nLine two, with a newline.\n\nLine four."
SECRET = "sk-test-SECRET-1234567890"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBHUNT_HOME", str(tmp_path))
    monkeypatch.delenv("JOBHUNT_AI_KEY", raising=False)
    monkeypatch.delenv("SPEND_OK", raising=False)
    return tmp_path


# ---- prefs -----------------------------------------------------------------------------------


def test_unset_table_is_default_and_template_has_no_active_ai_table():
    assert load_ai(None) == AIConfig()
    assert eligibility.load_preferences(eligibility.TEMPLATE_PREFERENCES_PATH).ai == AIConfig()


def test_load_ai_accepts_every_backend():
    for name in eligibility.AI_BACKENDS:
        raw = {"backend": name.upper(), "base_url": "http://localhost:11434/v1", "model": " m "}
        cfg = load_ai(raw)
        assert cfg.backend == name and cfg.model == "m"


@pytest.mark.parametrize(
    "raw, message",
    [
        ("x", "must be a table"),
        ({"backend": "gpt"}, "backend must be one of"),
        ({"backend": 3}, "backend must be a string"),
        ({"backend": "openai_compatible"}, "base_url is required"),
        ({"base_url": "ftp://x"}, "must start with http"),
        ({"price_in_per_m": -1}, "price_in_per_m"),
        ({"price_out_per_m": "free"}, "price_out_per_m"),
    ],
)
def test_load_ai_rejects_bad_values(raw, message):
    with pytest.raises(ValueError, match=message):
        load_ai(raw)


def test_effective_backend_unset_follows_claude_cli(monkeypatch, caplog):
    monkeypatch.setattr(claude_cli, "cli_found", lambda: True)
    with caplog.at_level(logging.INFO, logger="jobhunt.connectors.ai"):
        assert ai.effective_backend(AIConfig()) == "claude"
    assert "claude CLI" in caplog.text
    monkeypatch.setattr(claude_cli, "cli_found", lambda: False)
    assert ai.effective_backend(AIConfig()) == "none"
    assert ai.effective_backend(AIConfig(backend="codex")) == "codex"


def test_none_is_unavailable_and_complete_refuses(monkeypatch):
    ok, reason = ai.available(AIConfig(backend="none"))
    assert not ok and "off" in reason
    with pytest.raises(ai.AIUnavailableError):
        ai.complete("hi", cfg=AIConfig(backend="none"))


def test_unavailable_error_is_a_spend_gate_error():
    from jobhunt.connectors.openrouter import SpendGateError

    assert issubclass(ai.AIUnavailableError, SpendGateError)


# ---- CLI backends: argv and stdin ------------------------------------------------------------


class FakeRun:
    def __init__(self, stdout="", stderr="", returncode=0, answer=None):
        self.calls = []
        self.stdout, self.stderr, self.returncode, self.answer = stdout, stderr, returncode, answer

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.answer is not None and "-o" in argv:
            Path(argv[argv.index("-o") + 1]).write_text(self.answer, encoding="utf-8")
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


def _fake_bin(tmp_path, monkeypatch, name):
    binary = tmp_path / name
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv(f"JOBHUNT_{name.upper()}_BIN", str(binary))
    return str(binary)


def test_codex_argv_and_prompt_on_stdin(tmp_path, monkeypatch):
    binary = _fake_bin(tmp_path, monkeypatch, "codex")
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("CODEX_API_KEY", SECRET)
    run = FakeRun(answer="the answer\n")
    monkeypatch.setattr(ai.subprocess, "run", run)

    out = ai.complete(PROMPT, system="Be brief.\nReally.", cfg=AIConfig(backend="codex", model="gpt-x"))

    assert out == "the answer"
    argv, kwargs = run.calls[0]
    assert argv[:2] == [binary, "exec"]
    assert argv[argv.index("-s") + 1] == "read-only"
    for flag in ("--skip-git-repo-check", "--ephemeral"):
        assert flag in argv
    assert argv[argv.index("-m") + 1] == "gpt-x"
    assert argv[-1] == "-"
    assert "--json" not in argv
    assert kwargs["input"] == "Be brief.\nReally.\n\n" + PROMPT
    assert all("\n" not in part for part in argv)
    assert "OPENAI_API_KEY" not in kwargs["env"] and "CODEX_API_KEY" not in kwargs["env"]
    assert kwargs["cwd"] == argv[argv.index("-C") + 1]


def test_codex_signed_out_is_plain_english(tmp_path, monkeypatch):
    _fake_bin(tmp_path, monkeypatch, "codex")
    monkeypatch.setattr(ai.subprocess, "run", FakeRun(stderr="Error: not logged in\n", returncode=1))
    with pytest.raises(ai.AIUnavailableError, match="codex login"):
        ai.complete("hi", cfg=AIConfig(backend="codex"))


def test_copilot_argv_and_prompt_on_stdin_unverified_cli(tmp_path, monkeypatch):
    # The copilot CLI is not installed where this was written: this pins the call shape only.
    binary = _fake_bin(tmp_path, monkeypatch, "copilot")
    run = FakeRun(stdout="  copilot says hi \n")
    monkeypatch.setattr(ai.subprocess, "run", run)

    out = ai.complete(PROMPT, cfg=AIConfig(backend="copilot", model="m1"))

    assert out == "copilot says hi"
    argv, kwargs = run.calls[0]
    assert argv[0] == binary and "-p" in argv and "-s" in argv
    assert "--deny-tool=write" in argv and "--deny-tool=shell" in argv
    assert not any(a.startswith(("--allow-all", "--yolo")) for a in argv)
    assert argv[argv.index("--model") + 1] == "m1"
    assert all("\n" not in part for part in argv)
    assert kwargs["input"] == PROMPT


def test_missing_cli_is_unavailable(monkeypatch):
    monkeypatch.setenv("JOBHUNT_CODEX_BIN", "/nonexistent/codex")
    ok, reason = ai.available(AIConfig(backend="codex"))
    assert not ok and "not installed" in reason
    with pytest.raises(ai.AIUnavailableError):
        ai.complete("hi", cfg=AIConfig(backend="codex"))


def test_json_mode_adds_rule_and_strips_fence(tmp_path, monkeypatch):
    _fake_bin(tmp_path, monkeypatch, "codex")
    run = FakeRun(answer='```json\n{"a": 1}\n```')
    monkeypatch.setattr(ai.subprocess, "run", run)
    out = ai.complete("hi", json=True, cfg=AIConfig(backend="codex"))
    assert out == '{"a": 1}'
    assert "JSON" in run.calls[0][1]["input"]


# ---- claude backend --------------------------------------------------------------------------


def test_call_with_claude_is_claude_cli_complete_unchanged(monkeypatch):
    seen = {}

    def fake(prompt, model="sonnet", max_tokens=1400, *, system=None, timeout_s=300):
        seen.update(prompt=prompt, model=model, max_tokens=max_tokens, system=system)
        return {"text": "x", "tokens_in": 1, "tokens_out": 2, "cost_usd": 0.0, "model": "claude-cli:haiku"}

    monkeypatch.setattr(claude_cli, "complete", fake)
    out = ai.call(PROMPT, model="haiku", max_tokens=800, system="S")
    assert out["model"] == "claude-cli:haiku"
    assert seen == {"prompt": PROMPT, "model": "haiku", "max_tokens": 800, "system": "S"}


def test_call_with_none_backend_raises_gate_error(monkeypatch):
    monkeypatch.setattr(ai, "_config", lambda cfg=None: AIConfig(backend="none"))
    with pytest.raises(ai.AIUnavailableError):
        ai.call("hi")


def test_call_with_other_backend_returns_claude_shaped_dict(tmp_path, monkeypatch):
    _fake_bin(tmp_path, monkeypatch, "codex")
    monkeypatch.setattr(ai, "_config", lambda cfg=None: AIConfig(backend="codex", model="gpt-x"))
    monkeypatch.setattr(ai.subprocess, "run", FakeRun(answer="hello"))
    out = ai.call("hi", model="sonnet")
    assert out == {"text": "hello", "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "model": "codex:gpt-x"}


# ---- openai_compatible -----------------------------------------------------------------------


def _response(status=200, body=None):
    data = body if body is not None else {
        "choices": [{"message": {"content": " OK "}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1},
    }
    return SimpleNamespace(status_code=status, json=lambda: data)


GROQ = AIConfig(backend="openai_compatible", base_url="https://api.example-groq.test/openai/v1/", model="llama-x")


def test_http_request_shape_and_key_from_file(home, monkeypatch):
    ai.save_key(SECRET)
    posted = {}

    def fake_post(url, **kwargs):
        posted.update(url=url, **kwargs)
        return _response()

    monkeypatch.setattr(ai.requests, "post", fake_post)
    out = ai.complete("hi", system="sys", cfg=GROQ, max_tokens=50)

    assert out == "OK"
    assert posted["url"] == "https://api.example-groq.test/openai/v1/chat/completions"
    assert posted["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert posted["json"] == {
        "model": "llama-x",
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        "max_tokens": 50,
    }
    assert "JOBHUNT_AI_KEY" not in os.environ  # never pushed into the environment


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_key_file_is_owner_only(home):
    path = ai.save_key(SECRET)
    assert path == home / "data" / "ai.local.env"
    assert (path.stat().st_mode & 0o777) == 0o600
    assert path.read_text(encoding="utf-8") == f"JOBHUNT_AI_KEY={SECRET}\n"


def test_missing_key_is_plain_english(home):
    ok, reason = ai.available(GROQ)
    assert not ok and "JOBHUNT_AI_KEY" in reason
    with pytest.raises(ai.AIUnavailableError, match="no API key"):
        ai.complete("hi", cfg=GROQ)


def test_local_ollama_needs_no_key(home, monkeypatch):
    cfg = AIConfig(backend="openai_compatible", base_url="http://localhost:11434/v1", model="llama3")
    posted = {}
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: posted.update(kw) or _response())
    assert ai.available(cfg)[0]
    assert ai.complete("hi", cfg=cfg) == "OK"
    assert "Authorization" not in posted["headers"]


def test_key_never_in_errors_or_logs(home, monkeypatch, caplog):
    ai.save_key(SECRET)

    def boom(url, **kwargs):
        raise requests.ConnectionError(f"failed for header Bearer {SECRET} at {url}")

    monkeypatch.setattr(ai.requests, "post", boom)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ai.AIUnavailableError) as info:
            ai.complete("hi", cfg=GROQ)
    assert SECRET not in str(info.value) and SECRET not in repr(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert SECRET not in caplog.text

    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: _response(401))
    with pytest.raises(ai.AIUnavailableError, match="rejected the API key") as info:
        ai.complete("hi", cfg=GROQ)
    assert SECRET not in str(info.value)


def test_http_rate_limit_and_server_error(home, monkeypatch):
    ai.save_key(SECRET)
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: _response(429))
    with pytest.raises(ai.AIUnavailableError, match="rate limit"):
        ai.complete("hi", cfg=GROQ)
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: _response(500))
    with pytest.raises(RuntimeError, match="HTTP 500"):
        ai.complete("hi", cfg=GROQ)


def test_priced_endpoint_needs_spend_ok_free_does_not(home, monkeypatch):
    ai.save_key(SECRET)
    priced = AIConfig(**{**GROQ.__dict__, "price_in_per_m": 1.0, "price_out_per_m": 2.0})
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: pytest.fail("must not post"))
    ok, reason = ai.available(priced)
    assert not ok and "SPEND_OK" in reason
    with pytest.raises(ai.AIUnavailableError, match="SPEND_OK"):
        ai.complete("hi", cfg=priced)
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: _response())
    assert ai.complete("hi", cfg=GROQ) == "OK"  # free: no SPEND_OK, no caps


def test_priced_endpoint_records_spend(home, monkeypatch):
    from jobhunt import db, spend

    ai.save_key(SECRET)
    monkeypatch.setenv("SPEND_OK", "1")
    priced = AIConfig(**{**GROQ.__dict__, "price_in_per_m": 10.0, "price_out_per_m": 20.0})
    monkeypatch.setattr(ai.requests, "post", lambda url, **kw: _response())
    seen = {}
    real_connect = db.connect

    def connect():
        seen["conn"] = real_connect(home / "t.db")
        return seen["conn"]

    monkeypatch.setattr(db, "connect", connect)
    monkeypatch.setattr(db, "DEFAULT_DB_PATH", home / "t.db")
    ai.complete("hi", cfg=priced)
    conn = real_connect(home / "t.db")
    assert spend.today_spend(conn) == pytest.approx(0.00007)
    conn.close()


# ---- check -----------------------------------------------------------------------------------


def test_check_reports_ok_and_failures(monkeypatch):
    monkeypatch.setattr(ai, "complete", lambda *a, **k: "OK")
    monkeypatch.setattr(claude_cli, "cli_found", lambda: True)
    assert ai.check(AIConfig(backend="claude")) == (True, "the AI answered OK")

    def signed_out(*a, **k):
        raise claude_cli.SubscriptionUnavailableError("signed out")

    monkeypatch.setattr(ai, "complete", signed_out)
    ok, message = ai.check(AIConfig(backend="claude"))
    assert not ok and "signed out" in message
    assert ai.check(AIConfig(backend="none"))[0] is False
