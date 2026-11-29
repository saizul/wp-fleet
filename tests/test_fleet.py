from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from conftest import FakeWP, World, make_site
from wp_fleet.errors import FleetError
from wp_fleet.fleet import Fleet, UpdateOptions, diff_components
from wp_fleet.health import HttpResponse
from wp_fleet.models import Component, Status

Build = Callable[..., World]


def test_check_collects_inventory(world: Build) -> None:
    w = world("blog")
    run = w.fleet().check([make_site("blog")])
    r = run.sites[0]
    assert r.status is Status.PENDING
    assert r.core_version == "6.5.2"
    assert r.php_version == "8.2.20"
    assert r.disk is not None and r.disk.used_percent == 25.0
    assert r.pending_count == 3  # core + akismet + theme
    assert run.dry_run is True


def test_check_up_to_date_site_is_ok(world: Build) -> None:
    fake = FakeWP(core_latest=None)
    fake.plugins[0]["update_version"] = ""
    fake.themes[0]["update_version"] = ""
    w = world(blog=fake)
    assert w.fleet().check([make_site("blog")]).sites[0].status is Status.OK


def test_unreachable_site_does_not_stop_others(world: Build) -> None:
    w = world("a", b=FakeWP(unreachable=True))
    run = w.fleet().check([make_site("a"), make_site("b")])
    assert [s.status for s in run.sites] == [Status.PENDING, Status.UNREACHABLE]
    assert "ssh" in run.sites[1].errors[0]
    assert len(run.failed_sites) == 1


def test_wp_error_marks_failed(world: Build) -> None:
    w = world(blog=FakeWP(fail={"core version": (1, "", "Error: not a WordPress install")}))
    r = w.fleet().pending([make_site("blog")]).sites[0]
    assert r.status is Status.FAILED
    assert "not a WordPress install" in r.errors[0]


def test_results_keep_inventory_order_in_parallel(world: Build) -> None:
    names = [f"s{i}" for i in range(8)]
    w = world(*names)
    run = w.fleet(parallel=4).pending([make_site(n) for n in names])
    assert [s.site for s in run.sites] == names


def test_parallelism_limit_is_respected(world: Build) -> None:
    names = [f"s{i}" for i in range(6)]
    w = world(*names)
    active = 0
    peak = 0
    lock = threading.Lock()

    def slow_factory(site: Any) -> Any:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.03)
        with lock:
            active -= 1
        return w.factory(site)

    fleet = Fleet(factory=slow_factory, fetch=w.web, parallel=2)
    fleet.pending([make_site(n) for n in names])
    assert peak <= 2


def test_parallel_must_be_positive() -> None:
    with pytest.raises(FleetError):
        Fleet(parallel=0)


def test_update_options_validate_components() -> None:
    with pytest.raises(FleetError, match="unknown component"):
        UpdateOptions(components=("core", "kernel"))
    with pytest.raises(FleetError):
        UpdateOptions(components=())


def test_dry_run_changes_nothing(world: Build) -> None:
    w = world("blog")
    run = w.fleet().update([make_site("blog")], UpdateOptions())
    r = run.sites[0]
    assert r.status is Status.PLANNED
    assert "would update core 6.5.2 -> 6.6.1" in r.changes
    assert "would update plugin akismet 5.3 -> 5.3.3" in r.changes
    calls = w.servers["blog"].calls
    assert not any(re.search(r"\b(core|plugin|theme) update\b", c) for c in calls)
    assert not any("db export" in c for c in calls)
    assert r.backup_file is None


def test_apply_backs_up_then_updates_and_writes_rollback(world: Build) -> None:
    w = world("blog")
    run = w.fleet().update([make_site("blog")], UpdateOptions(apply=True))
    r = run.sites[0]
    assert r.status is Status.UPDATED, r.errors
    calls = w.servers["blog"].calls
    export_idx = next(i for i, c in enumerate(calls) if " db export " in c)
    update_idx = next(i for i, c in enumerate(calls) if c.endswith("core update"))
    assert export_idx < update_idx, "backup must happen before any update"
    assert r.backup_file and r.backup_file.startswith("/home/deploy/wp-fleet-backups/blog-")
    assert set(r.changes) == {
        "core 6.5.2 -> 6.6.1",
        "plugin akismet 5.3 -> 5.3.3",
        "theme twentytwentyfour 1.1 -> 1.2",
    }
    assert r.rollback[0].startswith("wp --path=/var/www/blog db import ")
    assert "wp --path=/var/www/blog plugin install akismet --version=5.3 --force" in r.rollback
    assert "wp --path=/var/www/blog core update --version=6.5.2 --force" in r.rollback
    assert r.health is not None and r.health.ok


def test_only_plugins(world: Build) -> None:
    w = world("blog")
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True, components=("plugins",)))
    r = r.sites[0]
    assert r.changes == ["plugin akismet 5.3 -> 5.3.3"]
    assert not any(c.endswith("core update") for c in w.servers["blog"].calls)


def test_excluded_plugins_are_not_updated(world: Build) -> None:
    w = world("blog")
    site = make_site("blog", exclude_plugins=("akismet",))
    r = w.fleet().update([site], UpdateOptions(apply=True, components=("plugins",))).sites[0]
    assert r.status is Status.OK
    assert "plugin akismet excluded by inventory" in r.notes
    assert "nothing to update" in r.notes


def test_exclude_flag_is_forwarded(world: Build) -> None:
    fake = FakeWP()
    fake.plugins[1]["update_version"] = "9.1.0"
    w = world(blog=fake)
    site = make_site("blog", exclude_plugins=("woocommerce",))
    r = w.fleet().update([site], UpdateOptions(apply=True, components=("plugins",))).sites[0]
    assert any("--exclude=woocommerce" in c for c in fake.calls)
    assert r.changes == ["plugin akismet 5.3 -> 5.3.3"]


def test_nothing_to_update_skips_backup(world: Build) -> None:
    fake = FakeWP(core_latest=None)
    fake.plugins[0]["update_version"] = ""
    fake.themes[0]["update_version"] = ""
    w = world(blog=fake)
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True)).sites[0]
    assert r.status is Status.OK
    assert not any("db export" in c for c in fake.calls)


def test_backup_failure_blocks_updates(world: Build) -> None:
    fake = FakeWP(fail={"db export": (1, "", "mysqldump: Access denied")})
    w = world(blog=fake)
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True)).sites[0]
    assert r.status is Status.FAILED
    assert "no updates were attempted" in " ".join(r.notes)
    assert not any(c.endswith("core update") for c in fake.calls)


def test_unhealthy_before_update_is_skipped(world: Build) -> None:
    w = world("blog")
    w.web.pages["https://blog.example.com/"] = HttpResponse(500, "oops")
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True, canary=False)).sites[0]
    assert r.status is Status.SKIPPED
    assert not any("db export" in c for c in w.servers["blog"].calls)


def test_skip_precheck_updates_anyway(world: Build) -> None:
    w = world("blog")
    calls = {"n": 0}

    def flaky() -> HttpResponse:
        calls["n"] += 1
        return HttpResponse(200, "fine")

    w.web.pages["https://blog.example.com/"] = flaky
    opts = UpdateOptions(apply=True, precheck=False)
    r = w.fleet().update([make_site("blog")], opts).sites[0]
    assert r.status is Status.UPDATED
    assert calls["n"] == 1  # only the post-update check


def test_fatal_after_update_marks_unhealthy_with_rollback(world: Build) -> None:
    w = world(blog=FakeWP(fatal_after_update=True))
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True)).sites[0]
    assert r.status is Status.UNHEALTHY
    assert r.rollback, "rollback notes must be present when health fails"
    assert r.failed


def test_update_step_failure_is_reported_and_health_still_checked(world: Build) -> None:
    fake = FakeWP(fail={"plugin update": (1, "", "Error: Download failed.")})
    w = world(blog=fake)
    r = w.fleet().update([make_site("blog")], UpdateOptions(apply=True)).sites[0]
    assert r.status is Status.FAILED
    assert "Download failed" in r.errors[0]
    assert r.health is not None
    assert "core 6.5.2 -> 6.6.1" in r.changes


def test_canary_runs_first_then_rest(world: Build) -> None:
    w = world("a", "b", "c")
    order: list[str] = []

    def tracking(site: Any) -> Any:
        order.append(site.name)
        return w.factory(site)

    fleet = Fleet(factory=tracking, fetch=w.web, parallel=1)
    sites = [make_site("a"), make_site("b", canary=True), make_site("c")]
    run = fleet.update(sites, UpdateOptions(apply=True))
    assert order[0] == "b"
    assert run.sites[0].site == "b"
    assert run.sites[0].notes[0] == "canary"
    assert all(s.status is Status.UPDATED for s in run.sites)
    assert not run.aborted


def test_first_site_is_canary_by_default() -> None:
    sites = [make_site("a"), make_site("b")]
    assert [s.name for s in Fleet.canaries(sites)] == ["a"]


def test_canary_failure_aborts_rollout(world: Build) -> None:
    w = world("b", "c", a=FakeWP(fatal_after_update=True))
    run = w.fleet().update(
        [make_site("a"), make_site("b"), make_site("c")], UpdateOptions(apply=True)
    )
    assert run.aborted
    assert run.sites[0].status is Status.UNHEALTHY
    assert [s.status for s in run.sites[1:]] == [Status.SKIPPED, Status.SKIPPED]
    assert run.message and "2 remaining site(s) were not touched" in run.message
    assert not any("db export" in c for c in w.servers["b"].calls + w.servers["c"].calls)


def test_no_canary_updates_everything(world: Build) -> None:
    w = world("b", a=FakeWP(fatal_after_update=True))
    opts = UpdateOptions(apply=True, canary=False)
    run = w.fleet().update([make_site("a"), make_site("b")], opts)
    assert not run.aborted
    assert [s.status for s in run.sites] == [Status.UNHEALTHY, Status.UPDATED]


def test_health_command(world: Build) -> None:
    w = world("a", "b")
    w.web.pages["https://b.example.com/"] = HttpResponse(404, "nope")
    run = w.fleet().health([make_site("a"), make_site("b")])
    assert [s.status for s in run.sites] == [Status.OK, Status.UNHEALTHY]


def test_diff_components_ignores_new_and_removed() -> None:
    before = [Component("a", "active", "1"), Component("b", "active", "1")]
    after = [Component("a", "active", "2"), Component("c", "active", "1")]
    assert diff_components(before, after) == [("a", "1", "2")]


def test_unexpected_exception_is_contained(world: Build) -> None:
    w = world("a")

    def broken(site: Any) -> Any:
        raise RuntimeError("kaboom")

    fleet = Fleet(factory=broken, fetch=w.web)
    run = fleet.check([make_site("a")])
    assert run.sites[0].status is Status.FAILED
    assert "kaboom" in run.sites[0].errors[0]
