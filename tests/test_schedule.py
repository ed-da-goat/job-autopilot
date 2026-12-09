"""jobhunt.schedule: the command lines per OS. Nothing here runs launchctl, schtasks or crontab."""

from __future__ import annotations

import plistlib
import subprocess

import pytest
from typer.testing import CliRunner

from jobhunt import cli, schedule

EXE = "/opt/app/bin/jobhunt"


class Recorder:
    def __init__(self, crontab=""):
        self.calls = []
        self.crontab = crontab
        self.fail = set()

    def __call__(self, argv, input_text=None):
        self.calls.append(argv)
        code = 1 if argv[0] in self.fail else 0
        out = ""
        if argv[:2] == ["crontab", "-l"]:
            out = self.crontab
        if argv[:2] == ["crontab", "-"]:
            self.crontab = input_text
        return subprocess.CompletedProcess(argv, code, stdout=out, stderr="")


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(home))
    monkeypatch.setattr(schedule, "program", lambda: [EXE])
    monkeypatch.setattr(schedule.Path, "home", classmethod(lambda cls: tmp_path))
    rec = Recorder()
    monkeypatch.setattr(schedule, "_run", rec)
    return rec, home, tmp_path


def test_macos_install_writes_plist_and_bootstraps(env, monkeypatch):
    rec, home, tmp = env
    monkeypatch.setattr(schedule.sys, "platform", "darwin")
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501, raising=False)
    schedule.install("19:05")
    plist = tmp / "Library" / "LaunchAgents" / "com.jobautopilot.daily.plist"
    data = plistlib.loads(plist.read_bytes())
    assert data["Label"] == "com.jobautopilot.daily"
    assert data["ProgramArguments"] == [EXE, "autoapply", "run"]
    assert data["StartCalendarInterval"] == {"Hour": 19, "Minute": 5}
    assert data["EnvironmentVariables"]["JOBHUNT_HOME"] == str(home)
    assert data["StandardOutPath"].startswith(str(home))
    assert rec.calls == [
        ["launchctl", "bootout", "gui/501/com.jobautopilot.daily"],
        ["launchctl", "bootstrap", "gui/501", str(plist)],
    ]
    assert schedule.status() == {"installed": True, "how": "launchd"}


def test_macos_falls_back_to_load(env, monkeypatch):
    rec, _, tmp = env
    monkeypatch.setattr(schedule.sys, "platform", "darwin")
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501, raising=False)

    def run(argv, input_text=None):
        rec.calls.append(argv)
        return subprocess.CompletedProcess(argv, 1 if argv[1] == "bootstrap" else 0, stdout="", stderr="")

    monkeypatch.setattr(schedule, "_run", run)
    schedule.install("07:00")
    assert rec.calls[-1][:3] == ["launchctl", "load", "-w"]


def test_macos_remove(env, monkeypatch):
    rec, _, tmp = env
    monkeypatch.setattr(schedule.sys, "platform", "darwin")
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501, raising=False)
    schedule.install("19:00")
    rec.calls.clear()
    schedule.remove()
    assert rec.calls == [["launchctl", "bootout", "gui/501/com.jobautopilot.daily"]]
    assert schedule.status()["installed"] is False


def test_windows_commands(env, monkeypatch):
    rec, _, _ = env
    monkeypatch.setattr(schedule.sys, "platform", "win32")
    monkeypatch.setattr(schedule, "program", lambda: [r"C:\Users\Sam Lee\app\jobhunt.exe"])
    schedule.install("19:00")
    assert rec.calls[-1] == [
        "schtasks", "/Create", "/SC", "DAILY", "/ST", "19:00", "/TN", "JobAutopilot daily",
        "/TR", r'\"C:\Users\Sam Lee\app\jobhunt.exe\" autoapply run', "/F",
    ]
    assert schedule.status() == {"installed": True, "how": "task-scheduler"}
    assert rec.calls[-1] == ["schtasks", "/Query", "/TN", "JobAutopilot daily"]
    schedule.remove()
    assert rec.calls[-1] == ["schtasks", "/Delete", "/TN", "JobAutopilot daily", "/F"]


def test_windows_refusal_raises(env, monkeypatch):
    rec, _, _ = env
    monkeypatch.setattr(schedule.sys, "platform", "win32")
    rec.fail.add("schtasks")
    with pytest.raises(schedule.ScheduleError):
        schedule.install("19:00")
    assert schedule.status()["installed"] is False


def test_linux_cron_is_idempotent_and_tagged(env, monkeypatch):
    rec, home, _ = env
    monkeypatch.setattr(schedule.sys, "platform", "linux")
    rec.crontab = "0 1 * * * echo mine\n"
    schedule.install("19:30")
    schedule.install("06:15")
    lines = rec.crontab.strip().splitlines()
    assert lines[0] == "0 1 * * * echo mine"
    tagged = [ln for ln in lines if "# jobautopilot-daily" in ln]
    assert len(tagged) == 1
    assert tagged[0].startswith("15 6 * * * JOBHUNT_HOME=")
    assert f"{EXE} autoapply run" in tagged[0]
    assert schedule.status() == {"installed": True, "how": "cron"}
    schedule.remove()
    assert rec.crontab.strip() == "0 1 * * * echo mine"
    assert schedule.status()["installed"] is False


def test_bad_times_rejected(env):
    for bad in ("7pm", "24:00", "19:60", "", "1:00", None, 1900):
        with pytest.raises(schedule.ScheduleError):
            schedule.install(bad)


def test_cli_commands(env, monkeypatch):
    rec, _, _ = env
    monkeypatch.setattr(schedule.sys, "platform", "linux")
    runner = CliRunner()
    on = runner.invoke(cli.app, ["schedule", "on", "--time", "18:00"])
    assert on.exit_code == 0 and "18:00" in on.output
    assert "cron" in runner.invoke(cli.app, ["schedule", "status"]).output
    assert runner.invoke(cli.app, ["schedule", "on", "--time", "nope"]).exit_code == 1
    assert runner.invoke(cli.app, ["schedule", "off"]).exit_code == 0
