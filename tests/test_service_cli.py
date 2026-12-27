from __future__ import annotations

from pathlib import Path

import pytest

from phonepad import cli, doctor, service
from phonepad.network import Connection
from phonepad.paths import state_dir


def test_unit_file() -> None:
    text = service.unit_text("/home/me/miniconda3/envs/phonepad/bin/python")
    assert "ExecStart=/home/me/miniconda3/envs/phonepad/bin/python -m phonepad serve" in text
    assert "RestartPreventExitStatus=2" in text
    assert "StartLimitBurst=" in text
    quoted = service.unit_text("/home/me/my envs/python")
    assert 'ExecStart="/home/me/my envs/python" -m phonepad serve' in quoted


def test_autostart_imports_the_session_environment() -> None:
    text = service.autostart_text()
    assert "import-environment DISPLAY XAUTHORITY" in text
    assert "systemctl --user start phonepad.service" in text


def test_install_and_uninstall_write_only_user_files(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(service, "_systemctl", lambda *a: calls.append(a) or 0)
    written, started = service.install(python="/usr/bin/python3")
    assert started
    assert all(str(p).startswith(str(isolated_home)) for p in written)
    assert service.installed()
    assert ("restart", "phonepad.service") in calls
    assert service.uninstall() == [service.autostart_path(), service.unit_path()]
    assert not service.installed()


def test_trusting_a_wired_profile_needs_confirmation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wired = Connection("uuid-wired", "Wired connection 1", "802-3-ethernet", "eth0")
    monkeypatch.setattr(cli, "_active", lambda: [wired])
    assert cli.main(["trust"]) == 1
    assert "every network" in capsys.readouterr().out
    assert cli.main(["trust", "--yes"]) == 0
    assert cli.main(["networks"]) == 0


def test_bad_settings_exit_with_status_2(isolated_home: Path) -> None:
    config = isolated_home / "bad.toml"
    config.write_text("port = 'x'")
    with pytest.raises(SystemExit) as exc:
        cli.main(["--config", str(config), "pair"])
    assert exc.value.code == cli.EXIT_CONFIG


def test_install_reports_a_service_that_did_not_start(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(service, "_systemctl", lambda *a: 1 if a[0] == "restart" else 0)
    assert cli.main(["service", "install"]) == 1
    out, err = capsys.readouterr()
    assert "Started" not in out and "could not start" in err


@pytest.fixture
def corrupt_state() -> None:
    state_dir().mkdir(parents=True)
    for name in ("devices.json", "networks.json"):
        (state_dir() / name).write_text("{broken")


@pytest.mark.usefixtures("corrupt_state")
@pytest.mark.parametrize("command", ["devices", "networks"])
def test_corrupt_state_is_an_error_message(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([command]) == 1
    assert "phonepad: cannot read" in capsys.readouterr().err


@pytest.mark.usefixtures("corrupt_state")
def test_doctor_reports_corrupt_state_and_uses_the_given_settings(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ports: list[int] = []
    monkeypatch.setattr(doctor, "fetch_status", lambda port: ports.append(port))
    monkeypatch.setattr(doctor, "_x_check", lambda: doctor.Check(True, "X display"))
    config = isolated_home / "other.toml"
    config.write_text("port = 9123")
    assert cli.main(["--config", str(config), "doctor"]) == 1
    out = capsys.readouterr().out
    assert "devices.json" in out and "networks.json" in out
    assert "no trusted network" not in out and "no paired devices" not in out
    assert ports == [9123] and str(config) in out
