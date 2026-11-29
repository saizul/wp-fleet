"""Exception types and process exit codes."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Exit codes returned by the ``wp-fleet`` CLI.

    They are stable and meant to be consumed by cron jobs and CI pipelines.
    """

    OK = 0
    SITE_FAILURE = 1
    USAGE = 2
    UPDATES_PENDING = 3
    CANARY_FAILED = 4


class FleetError(Exception):
    """Base class for all wp-fleet errors."""


class InventoryError(FleetError):
    """The inventory file is missing, unreadable or invalid."""


class RemoteError(FleetError):
    """A remote command failed (non-zero exit status)."""

    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = "") -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class ConnectionFailed(RemoteError):
    """SSH could not connect or authenticate (ssh exit status 255) or timed out."""


class ParseError(FleetError):
    """WP-CLI output could not be parsed."""
