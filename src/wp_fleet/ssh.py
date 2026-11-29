"""Run commands on remote hosts with the system ``ssh`` binary.

wp-fleet deliberately shells out to OpenSSH instead of using a Python SSH library:
your ``~/.ssh/config`` (aliases, ProxyJump, IdentityFile, ControlMaster) and
ssh-agent keep working exactly as they do in your terminal, and no password ever
passes through this program. ``BatchMode=yes`` makes ssh fail instead of prompting.
"""

from __future__ import annotations

import shlex
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from wp_fleet.errors import ConnectionFailed, RemoteError
from wp_fleet.inventory import Site

SSH_CONNECTION_ERROR = 255
_STDERR_LIMIT = 2000


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration: float

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def remote_path(path: str) -> str:
    """Shell-quote a remote path while keeping a leading ``~/`` expandable."""
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def build_remote_command(args: Sequence[str]) -> str:
    """Quote an argument vector into one POSIX shell command string."""
    return " ".join(shlex.quote(a) for a in args)


def short_stderr(text: str) -> str:
    text = text.strip()
    if len(text) > _STDERR_LIMIT:
        return text[:_STDERR_LIMIT] + " ...[truncated]"
    return text


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class SSHClient:
    """Executes shell command strings on one site's host."""

    def __init__(
        self,
        site: Site,
        *,
        ssh_binary: str = "ssh",
        connect_timeout: int = 15,
        runner: Runner | None = None,
    ) -> None:
        self.site = site
        self.ssh_binary = ssh_binary
        self.connect_timeout = connect_timeout
        self._run = runner or subprocess.run

    def argv(self, command: str) -> list[str]:
        argv = [
            self.ssh_binary,
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={self.connect_timeout}",
        ]
        for opt in self.site.ssh_options:
            argv += ["-o", opt]
        if self.site.port is not None:
            argv += ["-p", str(self.site.port)]
        argv += ["--", self.site.destination, command]
        return argv

    def run(self, command: str, *, timeout: int | None = None, check: bool = True) -> CommandResult:
        """Run ``command`` (a shell string) remotely.

        Raises ``ConnectionFailed`` when ssh itself fails or the command times out,
        and ``RemoteError`` for a non-zero remote exit status when ``check`` is true.
        """
        argv = self.argv(command)
        limit = timeout if timeout is not None else self.site.timeout
        start = time.monotonic()
        try:
            proc = self._run(
                argv,
                capture_output=True,
                text=True,
                timeout=limit,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            raise ConnectionFailed(
                f"{self.site.name}: command timed out after {limit}s", returncode=None
            ) from None
        except FileNotFoundError:
            raise ConnectionFailed(
                f"ssh binary '{self.ssh_binary}' not found; install OpenSSH client"
            ) from None
        result = CommandResult(
            argv=tuple(argv),
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            duration=time.monotonic() - start,
        )
        if result.returncode == SSH_CONNECTION_ERROR:
            raise ConnectionFailed(
                f"{self.site.name}: ssh to {self.site.destination} failed: "
                f"{short_stderr(result.stderr) or 'connection error'}",
                returncode=result.returncode,
                stderr=result.stderr,
            )
        if check and not result.ok:
            raise RemoteError(
                f"{self.site.name}: remote command failed (exit {result.returncode}): "
                f"{short_stderr(result.stderr) or short_stderr(result.stdout)}",
                returncode=result.returncode,
                stderr=result.stderr,
            )
        return result
