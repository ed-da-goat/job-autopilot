
import json

import pytest

from jobhunt import release

PAYLOAD = {
    "assets": [
        {"name": "notes.txt", "browser_download_url": "https://example.test/notes.txt"},
        {"name": "jobhunt-1.2.3-py3-none-any.whl", "browser_download_url": "https://example.test/jobhunt-1.2.3-py3-none-any.whl"},
    ]
}


def test_picks_the_wheel_asset():
    assert release.wheel_url_from_release(PAYLOAD) == "https://example.test/jobhunt-1.2.3-py3-none-any.whl"


def test_no_wheel_is_a_plain_error():
    with pytest.raises(RuntimeError, match="no installable file"):
        release.wheel_url_from_release({"assets": []})


def test_latest_wheel_url_reads_the_api(monkeypatch):
    seen = []

    def fake_get(url, **kwargs):
        seen.append(url)
        response = release.requests.Response()
        response.status_code = 200
        response._content = json.dumps(PAYLOAD).encode("utf-8")
        return response

    monkeypatch.setattr(release.requests, "get", fake_get)
    assert release.latest_wheel_url().endswith(".whl")
    assert seen == [release.LATEST_URL]


def test_latest_wheel_url_does_not_depend_on_the_python_certificate_store():
    """v0.1.0/v0.1.1 used urllib, which fails on python.org macOS Python until its
    "Install Certificates" step runs. The lookup must use requests (certifi's bundle), a runtime dependency."""
    import inspect

    source = inspect.getsource(release)
    assert "import urllib" not in source and "urlopen(" not in source
    assert "requests.get(" in source and "import httpx" not in source


def test_unreachable_github_is_a_plain_error(monkeypatch):
    def fail(url, **kwargs):
        raise release.requests.ConnectionError("certificate verify failed")

    monkeypatch.setattr(release.requests, "get", fail)
    with pytest.raises(RuntimeError, match="Could not reach GitHub"):
        release.latest_wheel_url()


def test_update_command_unix_runs_uv(monkeypatch):
    from typer.testing import CliRunner

    from jobhunt import cli

    calls = []
    monkeypatch.setattr(release, "latest_wheel_url", lambda: "https://example.test/x.whl")
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd: calls.append(cmd) or 0)
    result = CliRunner().invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert calls == [["uv", "tool", "install", "--force", "--python", "3.12", "https://example.test/x.whl"]]


def test_update_command_windows_prints_the_line(monkeypatch):
    from typer.testing import CliRunner

    from jobhunt import cli

    monkeypatch.setattr(cli.sys, "platform", "win32")
    result = CliRunner().invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert release.WINDOWS_UPDATE_LINE in result.output
