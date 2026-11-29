from __future__ import annotations

import subprocess
from typing import Any

import pytest

from conftest import make_site
from wp_fleet.errors import ConnectionFailed, RemoteError
from wp_fleet.ssh import SSHClient, build_remote_command, remote_path, short_stderr


class Recorder:
    def __init__(self, rc: int = 0, out: str = "", err: str = "") -> None:
        self.rc, self.out, self.err = rc, out, err
        self.argv: list[str] = []
        self.kwargs: dict[str, Any] = {}

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.argv, self.kwargs = argv, kwargs
        return subprocess.CompletedProcess(argv, self.rc, self.out, self.err)


def test_argv_uses_batch_mode_and_destination() -> None:
    client = SSHClient(make_site(user="deploy"))
    argv = client.argv("uptime")
    assert argv[0] == "ssh"
    assert "BatchMode=yes" in argv
    assert argv[-3:] == ["--", "deploy@blog.example.com", "uptime"]
    assert "-p" not in argv


def test_argv_port_and_extra_options() -> None:
    client = SSHClient(make_site(port=2222, ssh_options=("StrictHostKeyChecking=yes",)))
    argv = client.argv("true")
    assert argv[argv.index("-p") + 1] == "2222"
    assert "StrictHostKeyChecking=yes" in argv


def test_alias_host_without_user_relies_on_ssh_config() -> None:
    argv = SSHClient(make_site(host="client-a")).argv("true")
    assert argv[-2] == "client-a"


def test_run_success_passes_timeout_and_no_stdin() -> None:
    rec = Recorder(out="hello\n")
    result = SSHClient(make_site(timeout=42), runner=rec).run("echo hello")
    assert result.ok and result.stdout == "hello\n"
    assert rec.kwargs["timeout"] == 42
    assert rec.kwargs["stdin"] is subprocess.DEVNULL
    assert rec.kwargs["check"] is False


def test_run_exit_255_is_connection_failure() -> None:
    rec = Recorder(rc=255, err="Permission denied (publickey).")
    with pytest.raises(ConnectionFailed, match="Permission denied"):
        SSHClient(make_site(), runner=rec).run("true")


def test_run_nonzero_raises_remote_error() -> None:
    rec = Recorder(rc=1, err="Error: This does not seem to be a WordPress installation.")
    with pytest.raises(RemoteError, match="exit 1") as info:
        SSHClient(make_site(), runner=rec).run("wp core version")
    assert info.value.returncode == 1
    assert not isinstance(info.value, ConnectionFailed)


def test_run_nonzero_without_check_returns_result() -> None:
    rec = Recorder(rc=3)
    assert SSHClient(make_site(), runner=rec).run("x", check=False).returncode == 3


def test_timeout_becomes_connection_failure() -> None:
    def boom(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    with pytest.raises(ConnectionFailed, match="timed out after 9s"):
        SSHClient(make_site(), runner=boom).run("sleep 100", timeout=9)


def test_missing_ssh_binary() -> None:
    def missing(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError

    with pytest.raises(ConnectionFailed, match="not found"):
        SSHClient(make_site(), runner=missing).run("true")


def test_remote_path_quoting() -> None:
    assert remote_path("/var/www/my site") == "'/var/www/my site'"
    assert remote_path("~/backups") == '"$HOME"/backups'
    assert remote_path("~") == '"$HOME"'
    assert remote_path("/a;rm -rf /") == "'/a;rm -rf /'"


def test_build_remote_command_quotes_metacharacters() -> None:
    assert build_remote_command(["eval", "echo 1;"]) == "eval 'echo 1;'"


def test_short_stderr_truncates() -> None:
    assert short_stderr("x" * 5000).endswith("[truncated]")
    assert short_stderr("  ok \n") == "ok"
