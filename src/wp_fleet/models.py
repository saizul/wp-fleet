"""Plain data structures shared by commands and reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    OK = "ok"
    PENDING = "pending"
    PLANNED = "planned"
    UPDATED = "updated"
    SKIPPED = "skipped"
    FAILED = "failed"
    UNHEALTHY = "unhealthy"
    UNREACHABLE = "unreachable"


FAILURE_STATUSES = frozenset({Status.FAILED, Status.UNHEALTHY, Status.UNREACHABLE})


@dataclass
class Component:
    """A plugin or theme as reported by ``wp plugin list`` / ``wp theme list``."""

    name: str
    status: str
    version: str
    update_version: str | None = None

    @property
    def has_update(self) -> bool:
        return bool(self.update_version) and self.update_version != self.version


@dataclass
class CoreUpdate:
    version: str
    update_type: str


@dataclass
class DiskUsage:
    total_kb: int
    used_kb: int
    available_kb: int

    @property
    def used_percent(self) -> float:
        if self.total_kb <= 0:
            return 0.0
        return round(100.0 * self.used_kb / self.total_kb, 1)


@dataclass
class HealthResult:
    ok: bool
    http_status: int | None = None
    checks: dict[str, bool] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    elapsed_ms: int | None = None


@dataclass
class SiteReport:
    """Everything wp-fleet learned or did for one site during one run."""

    site: str
    status: Status = Status.OK
    core_version: str | None = None
    php_version: str | None = None
    core_updates: list[CoreUpdate] = field(default_factory=list)
    plugins: list[Component] = field(default_factory=list)
    themes: list[Component] = field(default_factory=list)
    disk: DiskUsage | None = None
    health: HealthResult | None = None
    backup_file: str | None = None
    changes: list[str] = field(default_factory=list)
    rollback: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    duration_s: float | None = None

    @property
    def failed(self) -> bool:
        return self.status in FAILURE_STATUSES

    @property
    def plugin_updates(self) -> list[Component]:
        return [p for p in self.plugins if p.has_update]

    @property
    def theme_updates(self) -> list[Component]:
        return [t for t in self.themes if t.has_update]

    @property
    def pending_count(self) -> int:
        return len(self.core_updates[:1]) + len(self.plugin_updates) + len(self.theme_updates)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["pending_count"] = self.pending_count
        if self.disk is not None:
            data["disk"]["used_percent"] = self.disk.used_percent
        return data


@dataclass
class RunReport:
    command: str
    started_at: str
    dry_run: bool
    sites: list[SiteReport] = field(default_factory=list)
    aborted: bool = False
    message: str | None = None

    @property
    def failed_sites(self) -> list[SiteReport]:
        return [s for s in self.sites if s.failed]

    @property
    def pending_total(self) -> int:
        return sum(s.pending_count for s in self.sites)

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for s in self.sites:
            counts[s.status.value] = counts.get(s.status.value, 0) + 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "started_at": self.started_at,
            "dry_run": self.dry_run,
            "aborted": self.aborted,
            "message": self.message,
            "summary": self.summary(),
            "pending_total": self.pending_total,
            "sites": [s.to_dict() for s in self.sites],
        }
