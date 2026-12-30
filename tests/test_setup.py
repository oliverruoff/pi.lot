"""First run and channel changes in an isolated checkout with a fake Docker CLI."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def deploy(tmp_path):
    (tmp_path / ".git").mkdir()
    shutil.copy(ROOT / "deploy.sh", tmp_path)
    docker = tmp_path / "docker"
    docker.write_text(r"""#!/bin/bash
echo "$*" >> actions
if [[ "$1 $2" == "run --rm" ]]; then
    sed -n 's/^PILOT_MODE=//p' .env
fi
if [[ "$1" == logs ]]; then
    sed -n 's/^PILOT_MODE=\(.*\)$/pi.lot ready (\1)/p' .env
fi
if [[ "$1 $2" == "build -f" && -f fail-build ]]; then exit 1; fi
""")
    docker.chmod(0o700)

    def run(*args, answers=""):
        return subprocess.run(
            ["./deploy.sh", *args], input=answers, text=True, cwd=tmp_path, capture_output=True,
            env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "BACKUP_ENABLED": "false"},
            timeout=10,
        )

    return run


def test_new_setup_defaults_to_android_and_keeps_codes_out_of_logs(tmp_path, deploy):
    result = deploy("setup", answers="\n")
    assert result.returncode == 0, result.stderr
    assert "Android app only (default)" in result.stdout
    assert "Send /connect in chat" in result.stdout
    env = tmp_path / ".env"
    assert env.read_text() == "PILOT_MODE=android\n"
    assert env.stat().st_mode & 0o077 == 0
    actions = (tmp_path / "actions").read_text()
    assert "companion/Dockerfile" in actions and "127.0.0.1:8765:8765" in actions
    assert "python -m companion pair" not in actions
    assert "./deploy.sh pair" in result.stdout


def test_pair_with_custom_url_has_english_instructions(tmp_path, deploy):
    result = deploy("pair", "https://server.example")
    assert result.returncode == 0, result.stderr
    assert "expires in 3 minutes" in result.stdout
    assert "Server URL" in result.stdout and "tap Connect" in result.stdout
    assert "python -m companion pair --url https://server.example" in (tmp_path / "actions").read_text()


def test_change_modes_preserves_custom_settings_and_token(tmp_path, deploy):
    env = tmp_path / ".env"
    custom = "# settings\nPI_ARGS=--model foo\nCUSTOM=$(touch unexpected)\n"
    env.write_text(custom + "PILOT_COMPANION=1\nPILOT_ANDROID_ONLY=1\n")
    token = "123456:example-token"
    result = deploy("setup", answers=f"4\n2\nbad\n{token}\n")
    assert result.returncode == 0, result.stderr
    assert env.read_text() == custom + f"PILOT_MODE=telegram\nTELEGRAM_BOT_TOKEN={token}\n"
    actions = (tmp_path / "actions").read_text()
    assert "companion/Dockerfile" not in actions
    assert token not in result.stdout + result.stderr + actions
    assert not (tmp_path / "unexpected").exists()
    assert deploy("setup", answers="3\n\n").returncode == 0
    assert env.read_text() == custom + f"TELEGRAM_BOT_TOKEN={token}\nPILOT_MODE=both\n"
    assert deploy("setup", answers="1\n").returncode == 0
    assert "PILOT_MODE=android\n" in env.read_text()
    assert "-e TELEGRAM_BOT_TOKEN= -e BOT_TOKEN=" in (tmp_path / "actions").read_text()


def test_cancel_and_build_failure_leave_service_alone(tmp_path, deploy):
    assert deploy("setup", answers="2\n").returncode != 0
    assert not (tmp_path / ".env").exists()
    (tmp_path / "fail-build").touch()
    assert deploy("setup", answers="1\n").returncode != 0
    actions = (tmp_path / "actions").read_text()
    assert "ps -a" not in actions and "run -d" not in actions
