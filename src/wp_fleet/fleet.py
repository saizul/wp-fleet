"""Orchestration: run checks and updates across many sites with a parallelism limit."""

from __future__ import annotations

import logging
import shlex
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from wp_fleet.errors import ConnectionFailed, FleetError, RemoteError
from wp_fleet.health import Fetcher, check_site, urllib_fetch
from wp_fleet.inventory import Site
from wp_fleet.models import Component, RunReport, SiteReport, Status
from wp_fleet.ssh import SSHClient
from wp_fleet.wpcli import WPCLI, backup_filename

log = logging.getLogger("wp_fleet")

COMPONENTS = ("core", "plugins", "themes")

ClientFactory = Callable[[Site], WPCLI]


def default_factory(site: Site) -> WPCLI:
    return WPCLI(SSHClient(site))


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _fail(report: SiteReport, exc: Exception) -> SiteReport:
    report.status = Status.UNREACHABLE if isinstance(exc, ConnectionFailed) else Status.FAILED
    report.errors.append(str(exc))
    return report


@dataclass
class UpdateOptions:
    apply: bool = False
    components: tuple[str, ...] = COMPONENTS
    canary: bool = True
    precheck: bool = True

    def __post_init__(self) -> None:
        bad = [c for c in self.components if c not in COMPONENTS]
        if bad:
            raise FleetError(f"unknown component(s): {', '.join(bad)}; use core, plugins, themes")
        if not self.components:
            raise FleetError("select at least one component to update")


def _wp_hint(site: Site, args: Sequence[str]) -> str:
    """A copy-pasteable WP-CLI command for rollback notes."""
    return " ".join(["wp", f"--path={shlex.quote(site.path)}", *(shlex.quote(a) for a in args)])


def diff_components(
    before: Iterable[Component], after: Iterable[Component]
) -> list[tuple[str, str, str]]:
    """Return ``(name, old, new)`` for every component whose version changed."""
    old = {c.name: c.version for c in before}
    changes = []
    for comp in after:
        prev = old.get(comp.name)
        if prev is not None and prev != comp.version:
            changes.append((comp.name, prev, comp.version))
    return changes


class Fleet:
    def __init__(
        self,
        *,
        factory: ClientFactory = default_factory,
        fetch: Fetcher = urllib_fetch,
        parallel: int = 4,
        http_timeout: float = 20.0,
    ) -> None:
        if parallel < 1:
            raise FleetError("--parallel must be at least 1")
        self.factory = factory
        self.fetch = fetch
        self.parallel = parallel
        self.http_timeout = http_timeout

    # -- helpers ---------------------------------------------------------
    def _map(self, sites: Sequence[Site], fn: Callable[[Site], SiteReport]) -> list[SiteReport]:
        def timed(site: Site) -> SiteReport:
            start = time.monotonic()
            try:
                report = fn(site)
            except Exception as exc:  # last-resort guard: one site never kills the run
                log.exception("unexpected error on %s", site.name)
                report = _fail(SiteReport(site=site.name), exc)
            report.duration_s = round(time.monotonic() - start, 2)
            return report

        if len(sites) <= 1 or self.parallel == 1:
            return [timed(s) for s in sites]
        with ThreadPoolExecutor(max_workers=min(self.parallel, len(sites))) as pool:
            return list(pool.map(timed, sites))

    @staticmethod
    def _collect_pending(wp: WPCLI, report: SiteReport) -> None:
        report.core_version = wp.core_version()
        report.core_updates = wp.core_updates()
        report.plugins = wp.plugins()
        report.themes = wp.themes()

    # -- read-only commands ---------------------------------------------
    def check_one(self, site: Site) -> SiteReport:
        report = SiteReport(site=site.name)
        wp = self.factory(site)
        try:
            self._collect_pending(wp, report)
            report.php_version = wp.php_version()
            report.disk = wp.disk_usage()
        except (RemoteError, FleetError) as exc:
            return _fail(report, exc)
        report.status = Status.PENDING if report.pending_count else Status.OK
        return report

    def pending_one(self, site: Site) -> SiteReport:
        report = SiteReport(site=site.name)
        try:
            self._collect_pending(self.factory(site), report)
        except (RemoteError, FleetError) as exc:
            return _fail(report, exc)
        report.status = Status.PENDING if report.pending_count else Status.OK
        return report

    def health_one(self, site: Site) -> SiteReport:
        report = SiteReport(site=site.name)
        report.health = check_site(
            site, self.factory(site), fetch=self.fetch, timeout=self.http_timeout
        )
        if not report.health.ok:
            report.status = Status.UNHEALTHY
            report.errors.extend(report.health.problems)
        return report

    def check(self, sites: Sequence[Site]) -> RunReport:
        return RunReport("check", _now(), True, self._map(sites, self.check_one))

    def pending(self, sites: Sequence[Site]) -> RunReport:
        return RunReport("updates", _now(), True, self._map(sites, self.pending_one))

    def health(self, sites: Sequence[Site]) -> RunReport:
        return RunReport("health", _now(), True, self._map(sites, self.health_one))

    # -- updates ---------------------------------------------------------
    @staticmethod
    def plan(site: Site, report: SiteReport, components: Sequence[str]) -> list[str]:
        steps: list[str] = []
        if "core" in components and report.core_updates:
            steps.append(f"core {report.core_version} -> {report.core_updates[0].version}")
        if "plugins" in components:
            for p in report.plugin_updates:
                if p.name in site.exclude_plugins:
                    report.notes.append(f"plugin {p.name} excluded by inventory")
                    continue
                steps.append(f"plugin {p.name} {p.version} -> {p.update_version}")
        if "themes" in components:
            for t in report.theme_updates:
                if t.name in site.exclude_themes:
                    report.notes.append(f"theme {t.name} excluded by inventory")
                    continue
                steps.append(f"theme {t.name} {t.version} -> {t.update_version}")
        return steps

    def update_one(self, site: Site, options: UpdateOptions) -> SiteReport:
        report = SiteReport(site=site.name)
        wp = self.factory(site)
        try:
            self._collect_pending(wp, report)
        except (RemoteError, FleetError) as exc:
            return _fail(report, exc)

        steps = self.plan(site, report, options.components)
        if not steps:
            report.status = Status.OK
            report.notes.append("nothing to update")
            return report

        if not options.apply:
            report.status = Status.PLANNED
            report.changes = [f"would update {s}" for s in steps]
            report.notes.append("dry run: nothing was changed (pass --apply to update)")
            return report

        if options.precheck:
            pre = check_site(site, wp, fetch=self.fetch, timeout=self.http_timeout)
            if not pre.ok:
                report.health = pre
                report.status = Status.SKIPPED
                report.errors.extend(pre.problems)
                report.notes.append(
                    "site was unhealthy before updating; not touched "
                    "(fix it first or pass --skip-precheck)"
                )
                return report

        # 1. backup first: never update without a fresh database export.
        try:
            report.backup_file = wp.db_export(backup_filename(site.name))
        except (RemoteError, FleetError) as exc:
            report.notes.append("database backup failed; no updates were attempted")
            return _fail(report, exc)
        report.rollback.append(_wp_hint(site, ["db", "import", report.backup_file]))

        before_core = report.core_version
        before_plugins = list(report.plugins)
        before_themes = list(report.themes)

        # 2. updates; stop at the first failing step but still health-check.
        try:
            if "core" in options.components and report.core_updates:
                wp.core_update()
            if "plugins" in options.components and any(
                p.name not in site.exclude_plugins for p in report.plugin_updates
            ):
                wp.plugin_update_all(site.exclude_plugins)
            if "themes" in options.components and any(
                t.name not in site.exclude_themes for t in report.theme_updates
            ):
                wp.theme_update_all(site.exclude_themes)
        except (RemoteError, FleetError) as exc:
            _fail(report, exc)

        # 3. record what actually changed and how to undo it.
        try:
            after_core: str | None = wp.core_version()
            report.plugins = wp.plugins()
            report.themes = wp.themes()
        except (RemoteError, FleetError) as exc:
            report.errors.append(f"could not re-read versions after update: {exc}")
            after_core = before_core
        report.core_version = after_core
        if before_core and after_core and before_core != after_core:
            report.changes.append(f"core {before_core} -> {after_core}")
            report.rollback.append(
                _wp_hint(site, ["core", "update", f"--version={before_core}", "--force"])
            )
        for name, old, new in diff_components(before_plugins, report.plugins):
            report.changes.append(f"plugin {name} {old} -> {new}")
            report.rollback.append(
                _wp_hint(site, ["plugin", "install", name, f"--version={old}", "--force"])
            )
        for name, old, new in diff_components(before_themes, report.themes):
            report.changes.append(f"theme {name} {old} -> {new}")
            report.rollback.append(
                _wp_hint(site, ["theme", "install", name, f"--version={old}", "--force"])
            )

        # 4. health check after the update.
        report.health = check_site(site, wp, fetch=self.fetch, timeout=self.http_timeout)
        if report.status in (Status.FAILED, Status.UNREACHABLE):
            return report
        if not report.health.ok:
            report.status = Status.UNHEALTHY
            report.errors.extend(report.health.problems)
            report.notes.append("site is unhealthy after update: see rollback notes")
            return report
        report.status = Status.UPDATED if report.changes else Status.OK
        return report

    @staticmethod
    def canaries(sites: Sequence[Site]) -> list[Site]:
        flagged = [s for s in sites if s.canary]
        return flagged or list(sites[:1])

    def update(self, sites: Sequence[Site], options: UpdateOptions) -> RunReport:
        run = RunReport("update", _now(), not options.apply)

        def one(site: Site) -> SiteReport:
            return self.update_one(site, options)

        if not options.apply or not options.canary or len(sites) <= 1:
            run.sites = self._map(sites, one)
            return run

        canaries = self.canaries(sites)
        canary_names = {s.name for s in canaries}
        rest = [s for s in sites if s.name not in canary_names]

        # Canaries run one at a time, before anything else.
        canary_reports = [self._map([s], one)[0] for s in canaries]
        for r in canary_reports:
            r.notes.insert(0, "canary")
        run.sites.extend(canary_reports)

        failed = [r for r in canary_reports if r.failed or r.status is Status.SKIPPED]
        if failed:
            run.aborted = True
            run.message = (
                f"canary {', '.join(r.site for r in failed)} did not pass; "
                f"{len(rest)} remaining site(s) were not touched"
            )
            for site in rest:
                skipped = SiteReport(site=site.name, status=Status.SKIPPED)
                skipped.notes.append("skipped: canary did not pass")
                run.sites.append(skipped)
            return run

        run.sites.extend(self._map(rest, one))
        return run
