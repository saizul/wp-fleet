"""Typed wrappers around the WP-CLI commands wp-fleet runs on each server.

Commands used (see https://developer.wordpress.org/cli/commands/):

* ``wp core version`` / ``wp core check-update --format=json``
* ``wp plugin list --format=json --fields=name,status,version,update_version``
* ``wp theme list --format=json --fields=name,status,version,update_version``
* ``wp eval 'echo PHP_VERSION;'``
* ``wp db export <file> --porcelain``
* ``wp core update`` + ``wp core update-db``
* ``wp plugin update --all [--exclude=...]`` / ``wp theme update --all [--exclude=...]``
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from wp_fleet.errors import ParseError
from wp_fleet.models import Component, CoreUpdate, DiskUsage
from wp_fleet.ssh import CommandResult, SSHClient, build_remote_command, remote_path

LIST_FIELDS = "name,status,version,update_version"


def extract_json(text: str) -> Any:
    """Parse JSON from WP-CLI output, tolerating PHP notices printed before it."""
    stripped = text.strip()
    if not stripped:
        raise ParseError("empty output where JSON was expected")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    for line in reversed(stripped.splitlines()):
        line = line.strip()
        if line.startswith(("[", "{")):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    raise ParseError(f"could not find JSON in WP-CLI output: {stripped[:200]!r}")


def parse_components(text: str) -> list[Component]:
    data = extract_json(text)
    if not isinstance(data, list):
        raise ParseError("expected a JSON list of plugins/themes")
    out: list[Component] = []
    for row in data:
        if not isinstance(row, dict) or "name" not in row:
            raise ParseError(f"unexpected row in list output: {row!r}")
        update_version = row.get("update_version") or None
        out.append(
            Component(
                name=str(row["name"]),
                status=str(row.get("status", "")),
                version=str(row.get("version", "")),
                update_version=str(update_version) if update_version else None,
            )
        )
    return out


def parse_core_updates(text: str) -> list[CoreUpdate]:
    """Parse ``wp core check-update --format=json``.

    When WordPress is current WP-CLI prints a success line instead of JSON.
    """
    stripped = text.strip()
    if not stripped or "latest version" in stripped.lower():
        return []
    data = extract_json(stripped)
    if not isinstance(data, list):
        raise ParseError("expected a JSON list from core check-update")
    return [
        CoreUpdate(version=str(r.get("version", "")), update_type=str(r.get("update_type", "")))
        for r in data
        if isinstance(r, dict) and r.get("version")
    ]


def parse_df(text: str) -> DiskUsage:
    """Parse POSIX ``df -Pk <path>`` output (1024-byte blocks)."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) < 2:
        raise ParseError("unexpected df output")
    parts = lines[-1].split()
    if len(parts) < 4:
        raise ParseError("unexpected df output")
    try:
        total, used, avail = int(parts[1]), int(parts[2]), int(parts[3])
    except ValueError:
        raise ParseError("unexpected df output") from None
    return DiskUsage(total_kb=total, used_kb=used, available_kb=avail)


def backup_filename(site_name: str, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"{site_name}-{stamp}.sql"


class WPCLI:
    """Runs WP-CLI for one site through an :class:`SSHClient`."""

    def __init__(self, ssh: SSHClient) -> None:
        self.ssh = ssh
        self.site = ssh.site

    def command(self, args: Sequence[str]) -> str:
        wp = build_remote_command(shlex.split(self.site.wp_cli))
        path = remote_path(self.site.path)
        return f"cd {path} && {wp} --path={path} --no-color {build_remote_command(args)}"

    def wp(self, args: Sequence[str], *, check: bool = True) -> CommandResult:
        return self.ssh.run(self.command(args), check=check)

    # --- read-only -------------------------------------------------------
    def core_version(self) -> str:
        return self.wp(["core", "version"]).stdout.strip().splitlines()[-1].strip()

    def core_updates(self) -> list[CoreUpdate]:
        return parse_core_updates(self.wp(["core", "check-update", "--format=json"]).stdout)

    def plugins(self) -> list[Component]:
        return parse_components(
            self.wp(["plugin", "list", "--format=json", f"--fields={LIST_FIELDS}"]).stdout
        )

    def themes(self) -> list[Component]:
        return parse_components(
            self.wp(["theme", "list", "--format=json", f"--fields={LIST_FIELDS}"]).stdout
        )

    def php_version(self) -> str:
        out = self.wp(["eval", "echo PHP_VERSION;"]).stdout.strip()
        return out.splitlines()[-1].strip() if out else ""

    def disk_usage(self) -> DiskUsage:
        return parse_df(self.ssh.run(f"df -Pk {remote_path(self.site.path)}").stdout)

    def eval_ok(self) -> bool:
        """True when WordPress boots through WP-CLI without a PHP fatal error."""
        result = self.wp(["eval", "echo 'wp-fleet-ok';"], check=False)
        return result.ok and "wp-fleet-ok" in result.stdout

    # --- changes ---------------------------------------------------------
    def db_export(self, filename: str) -> str:
        """Export the database into ``backup_dir`` and return the remote file path."""
        directory = self.site.backup_dir
        target = f"{directory}/{filename}"
        mkdir = f"umask 077 && mkdir -p {remote_path(directory)}"
        # remote_path() keeps a leading ~/ expandable, so the path is appended pre-quoted.
        export = f"{self.command(['db', 'export'])} {remote_path(target)} --porcelain"
        result = self.ssh.run(f"{mkdir} && {export}")
        reported = result.stdout.strip().splitlines()
        return reported[-1].strip() if reported else target

    def core_update(self) -> None:
        self.wp(["core", "update"])
        self.wp(["core", "update-db"])

    def plugin_update_all(self, exclude: Sequence[str] = ()) -> None:
        args = ["plugin", "update", "--all"]
        if exclude:
            args.append("--exclude=" + ",".join(exclude))
        self.wp(args)

    def theme_update_all(self, exclude: Sequence[str] = ()) -> None:
        args = ["theme", "update", "--all"]
        if exclude:
            args.append("--exclude=" + ",".join(exclude))
        self.wp(args)
