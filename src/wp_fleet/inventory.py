"""Load and validate the YAML site inventory."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from wp_fleet.errors import InventoryError

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")
_USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$", re.IGNORECASE)

# Keys that must never appear in the inventory: wp-fleet relies on SSH keys/agent only.
_FORBIDDEN_KEYS = frozenset({"password", "pass", "passwd", "ssh_password", "db_password"})

_SITE_KEYS = frozenset(
    {
        "name",
        "host",
        "user",
        "port",
        "path",
        "url",
        "wp_cli",
        "backup_dir",
        "tags",
        "canary",
        "exclude_plugins",
        "exclude_themes",
        "health_path",
        "timeout",
        "ssh_options",
    }
)
_DEFAULT_KEYS = _SITE_KEYS - {"name", "host", "path", "url", "canary"}

DEFAULT_BACKUP_DIR = "~/wp-fleet-backups"
DEFAULT_TIMEOUT = 300


@dataclass(frozen=True)
class Site:
    """One WordPress install reachable over SSH."""

    name: str
    host: str
    path: str
    url: str
    user: str | None = None
    port: int | None = None
    wp_cli: str = "wp"
    backup_dir: str = DEFAULT_BACKUP_DIR
    tags: tuple[str, ...] = ()
    canary: bool = False
    exclude_plugins: tuple[str, ...] = ()
    exclude_themes: tuple[str, ...] = ()
    health_path: str = "/"
    timeout: int = DEFAULT_TIMEOUT
    ssh_options: tuple[str, ...] = ()

    @property
    def destination(self) -> str:
        """The ``[user@]host`` argument passed to ssh."""
        return f"{self.user}@{self.host}" if self.user else self.host

    @property
    def health_url(self) -> str:
        return self.url.rstrip("/") + "/" + self.health_path.lstrip("/")


@dataclass
class Inventory:
    sites: list[Site] = field(default_factory=list)
    source: Path | None = None

    def names(self) -> list[str]:
        return [s.name for s in self.sites]

    def select(
        self,
        names: Iterable[str] = (),
        tags: Iterable[str] = (),
    ) -> list[Site]:
        """Return sites matching any given name and carrying all given tags.

        With no filters every site is returned. Unknown names raise ``InventoryError``
        so a typo in a cron job does not silently do nothing.
        """
        wanted = list(names)
        tag_set = set(tags)
        known = set(self.names())
        unknown = [n for n in wanted if n not in known]
        if unknown:
            raise InventoryError(f"unknown site(s): {', '.join(sorted(unknown))}")
        out = []
        for site in self.sites:
            if wanted and site.name not in wanted:
                continue
            if tag_set and not tag_set.issubset(site.tags):
                continue
            out.append(site)
        return out


def _str_list(value: Any, key: str, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise InventoryError(f"{where}: '{key}' must be a list of strings")
    return tuple(value)


def _check_forbidden(data: Mapping[str, Any], where: str) -> None:
    bad = sorted(k for k in data if str(k).lower() in _FORBIDDEN_KEYS)
    if bad:
        raise InventoryError(
            f"{where}: '{bad[0]}' is not allowed; wp-fleet never stores passwords. "
            "Use SSH keys or ssh-agent and ~/.ssh/config instead."
        )


def _parse_site(raw: Any, defaults: Mapping[str, Any], index: int) -> Site:
    where = f"sites[{index}]"
    if not isinstance(raw, dict):
        raise InventoryError(f"{where}: must be a mapping")
    _check_forbidden(raw, where)
    unknown = sorted(set(raw) - _SITE_KEYS)
    if unknown:
        raise InventoryError(f"{where}: unknown key(s): {', '.join(unknown)}")

    merged: dict[str, Any] = {**defaults, **raw}
    name = merged.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise InventoryError(f"{where}: 'name' is required (letters, digits, . _ -)")
    where = f"site '{name}'"

    host = merged.get("host")
    if not isinstance(host, str) or not _HOST_RE.match(host):
        raise InventoryError(f"{where}: 'host' is required (hostname, IP or ~/.ssh/config alias)")

    path = merged.get("path")
    if not isinstance(path, str) or not path.startswith(("/", "~")):
        raise InventoryError(f"{where}: 'path' must be an absolute path to the WordPress root")

    url = merged.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise InventoryError(f"{where}: 'url' must start with http:// or https://")

    user = merged.get("user")
    if user is not None and (not isinstance(user, str) or not _USER_RE.match(user)):
        raise InventoryError(f"{where}: 'user' is not a valid user name")

    port = merged.get("port")
    if port is not None and (
        isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
    ):
        raise InventoryError(f"{where}: 'port' must be an integer between 1 and 65535")

    timeout = merged.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise InventoryError(f"{where}: 'timeout' must be a positive integer (seconds)")

    canary = merged.get("canary", False)
    if not isinstance(canary, bool):
        raise InventoryError(f"{where}: 'canary' must be true or false")

    wp_cli = merged.get("wp_cli", "wp")
    if not isinstance(wp_cli, str) or not wp_cli.strip():
        raise InventoryError(f"{where}: 'wp_cli' must be a non-empty string")

    backup_dir = merged.get("backup_dir", DEFAULT_BACKUP_DIR)
    if not isinstance(backup_dir, str) or not backup_dir.startswith(("/", "~")):
        raise InventoryError(f"{where}: 'backup_dir' must be an absolute path")

    health_path = merged.get("health_path", "/")
    if not isinstance(health_path, str) or not health_path.startswith("/"):
        raise InventoryError(f"{where}: 'health_path' must start with '/'")

    ssh_options = _str_list(merged.get("ssh_options"), "ssh_options", where)
    for opt in ssh_options:
        if not re.match(r"^[A-Za-z]+=\S+$", opt):
            raise InventoryError(f"{where}: ssh option '{opt}' must look like Key=value")

    return Site(
        name=name,
        host=host,
        path=path.rstrip("/") or "/",
        url=url,
        user=user,
        port=port,
        wp_cli=wp_cli,
        backup_dir=backup_dir.rstrip("/") or "/",
        tags=_str_list(merged.get("tags"), "tags", where),
        canary=canary,
        exclude_plugins=_str_list(merged.get("exclude_plugins"), "exclude_plugins", where),
        exclude_themes=_str_list(merged.get("exclude_themes"), "exclude_themes", where),
        health_path=health_path,
        timeout=timeout,
        ssh_options=ssh_options,
    )


def parse_inventory(data: Any, source: Path | None = None) -> Inventory:
    """Validate an already-parsed YAML document."""
    if not isinstance(data, dict):
        raise InventoryError("inventory must be a mapping with a 'sites' list")
    unknown = sorted(set(data) - {"defaults", "sites"})
    if unknown:
        raise InventoryError(f"unknown top-level key(s): {', '.join(unknown)}")

    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise InventoryError("'defaults' must be a mapping")
    _check_forbidden(defaults, "defaults")
    bad_defaults = sorted(set(defaults) - _DEFAULT_KEYS)
    if bad_defaults:
        raise InventoryError(f"defaults: unsupported key(s): {', '.join(bad_defaults)}")

    raw_sites = data.get("sites")
    if not isinstance(raw_sites, list) or not raw_sites:
        raise InventoryError("'sites' must be a non-empty list")

    sites = [_parse_site(raw, defaults, i) for i, raw in enumerate(raw_sites)]
    seen: set[str] = set()
    for site in sites:
        if site.name in seen:
            raise InventoryError(f"duplicate site name '{site.name}'")
        seen.add(site.name)
    return Inventory(sites=sites, source=source)


def load_inventory(path: str | Path) -> Inventory:
    """Read and validate an inventory YAML file."""
    p = Path(path).expanduser()
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise InventoryError(f"inventory file not found: {p}") from None
    except OSError as exc:
        raise InventoryError(f"cannot read inventory {p}: {exc.strerror}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InventoryError(f"invalid YAML in {p}: {exc}") from None
    return parse_inventory(data, source=p)
