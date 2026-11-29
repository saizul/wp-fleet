from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from conftest import FakeWP, World, make_site
from wp_fleet.fleet import UpdateOptions
from wp_fleet.models import RunReport, SiteReport, Status
from wp_fleet.report import render, render_html, render_json, render_markdown, render_text

Build = Callable[..., World]


@pytest.fixture
def updated_run(world: Build) -> RunReport:
    w = world("blog", down=FakeWP(unreachable=True))
    return w.fleet().update(
        [make_site("blog"), make_site("down")], UpdateOptions(apply=True, canary=False)
    )


def test_text_report_has_table_and_details(updated_run: RunReport) -> None:
    out = render_text(updated_run)
    assert out.splitlines()[0].startswith("wp-fleet update: 2 site(s)")
    assert "SITE" in out and "STATUS" in out
    assert "[blog]" in out and "Rollback:" in out
    assert "unreachable" in out


def test_json_report_is_machine_readable(updated_run: RunReport) -> None:
    data = json.loads(render_json(updated_run))
    assert data["tool"] == "wp-fleet"
    assert data["command"] == "update"
    assert data["summary"] == {"updated": 1, "unreachable": 1}
    blog = data["sites"][0]
    assert blog["status"] == "updated"
    assert blog["backup_file"].endswith(".sql")
    assert blog["disk"] is None


def test_markdown_report(updated_run: RunReport) -> None:
    out = render_markdown(updated_run)
    assert out.startswith("# wp-fleet update")
    assert "| Site | Status |" in out
    assert "```sh" in out


def test_html_report_escapes_content() -> None:
    run = RunReport("check", "2026-01-01T00:00:00+00:00", True)
    bad = SiteReport(site="x", status=Status.FAILED)
    bad.errors.append("<script>alert(1)</script>")
    run.sites.append(bad)
    out = render_html(run)
    assert out.startswith("<!DOCTYPE html>")
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;" in out


def test_markdown_escapes_pipes() -> None:
    run = RunReport("check", "t", True)
    r = SiteReport(site="a|b")
    run.sites.append(r)
    assert "a\\|b" in render_markdown(run)


def test_dry_run_headline(world: Build) -> None:
    run = world("blog").fleet().update([make_site("blog")], UpdateOptions())
    assert "(dry run)" in render_text(run)
    assert "would update" in render_text(run)


def test_check_report_shows_php_and_disk(world: Build) -> None:
    run = world("blog").fleet().check([make_site("blog")])
    out = render_text(run)
    assert "8.2.20" in out and "25.0%" in out
    assert "Pending:" in out


def test_render_dispatch_and_unknown_format(updated_run: RunReport) -> None:
    assert render(updated_run, "json").startswith("{")
    with pytest.raises(ValueError, match="unknown format"):
        render(updated_run, "xml")
