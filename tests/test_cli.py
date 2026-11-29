from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import FakeWP, World
from wp_fleet.cli import main
from wp_fleet.errors import ExitCode
from wp_fleet.health import HttpResponse

Build = Callable[..., World]

INVENTORY = """\
defaults:
  user: deploy
sites:
  - name: blog
    host: blog.example.com
    path: /var/www/blog
    url: https://blog.example.com
    tags: [prod]
  - name: shop
    host: shop.example.com
    path: /var/www/shop
    url: https://shop.example.com
    tags: [prod, shop]
"""


@pytest.fixture
def inv(tmp_path: Path) -> str:
    p = tmp_path / "fleet.yml"
    p.write_text(INVENTORY, encoding="utf-8")
    return str(p)


def up_to_date() -> FakeWP:
    fake = FakeWP(core_latest=None)
    fake.plugins[0]["update_version"] = ""
    fake.themes[0]["update_version"] = ""
    return fake


def test_validate_ok(inv: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "-i", inv]) == ExitCode.OK
    assert "2 site(s)" in capsys.readouterr().out


def test_missing_inventory_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "-i", str(tmp_path / "none.yml")]) == ExitCode.USAGE
    assert "not found" in capsys.readouterr().err


def test_inventory_from_env(
    inv: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WP_FLEET_INVENTORY", inv)
    assert main(["validate"]) == ExitCode.OK


def test_unknown_site_exits_2(inv: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "-i", inv, "--site", "nope"]) == ExitCode.USAGE


def test_no_matching_tag_exits_2(inv: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", "-i", inv, "--tag", "staging"]) == ExitCode.USAGE
    assert "no sites match" in capsys.readouterr().err


def test_updates_pending_exit_3(inv: str, world: Build, capsys: pytest.CaptureFixture[str]) -> None:
    w = world("blog", "shop")
    assert main(["updates", "-i", inv], fleet=w.fleet()) == ExitCode.UPDATES_PENDING
    assert "akismet" in capsys.readouterr().out


def test_updates_none_pending_exit_0(inv: str, world: Build) -> None:
    w = world(blog=up_to_date(), shop=up_to_date())
    assert main(["updates", "-i", inv], fleet=w.fleet()) == ExitCode.OK


def test_check_ok_even_with_pending_unless_flag(inv: str, world: Build) -> None:
    w = world("blog", "shop")
    assert main(["check", "-i", inv], fleet=w.fleet()) == ExitCode.OK
    assert main(["check", "-i", inv, "--fail-on-pending"], fleet=w.fleet()) == 3


def test_site_failure_exit_1(inv: str, world: Build) -> None:
    w = world("blog", shop=FakeWP(unreachable=True))
    assert main(["check", "-i", inv], fleet=w.fleet()) == ExitCode.SITE_FAILURE


def test_health_exit_codes(inv: str, world: Build) -> None:
    w = world("blog", "shop")
    assert main(["health", "-i", inv], fleet=w.fleet()) == ExitCode.OK
    w.web.pages["https://shop.example.com/"] = HttpResponse(500, "x")
    assert main(["health", "-i", inv], fleet=w.fleet()) == ExitCode.SITE_FAILURE


def test_update_is_dry_run_by_default(
    inv: str, world: Build, capsys: pytest.CaptureFixture[str]
) -> None:
    w = world("blog", "shop")
    assert main(["update", "-i", inv], fleet=w.fleet()) == ExitCode.OK
    out = capsys.readouterr().out
    assert "dry run" in out
    assert not any("db export" in c for c in w.servers["blog"].calls)


def test_update_apply_canary_failure_exit_4(inv: str, world: Build) -> None:
    w = world("shop", blog=FakeWP(fatal_after_update=True))
    code = main(["update", "-i", inv, "--apply"], fleet=w.fleet())
    assert code == ExitCode.CANARY_FAILED


def test_update_only_filters_site_and_component(inv: str, world: Build) -> None:
    w = world("blog", "shop")
    code = main(
        ["update", "-i", inv, "--apply", "--site", "shop", "--only", "themes"], fleet=w.fleet()
    )
    assert code == ExitCode.OK
    assert w.servers["blog"].calls == []
    assert any("theme update --all" in c for c in w.servers["shop"].calls)
    assert not any("plugin update" in c for c in w.servers["shop"].calls)


def test_bad_only_value_is_usage_error(inv: str) -> None:
    with pytest.raises(SystemExit) as info:
        main(["update", "-i", inv, "--only", "kernel"])
    assert info.value.code == 2


def test_bad_parallel_is_usage_error(inv: str) -> None:
    with pytest.raises(SystemExit) as info:
        main(["check", "-i", inv, "--parallel", "0"])
    assert info.value.code == 2


@pytest.mark.parametrize(
    ("name", "start"), [("r.json", "{"), ("r.md", "# wp-fleet"), ("r.html", "<!DOCTYPE")]
)
def test_output_format_from_suffix(
    inv: str, world: Build, tmp_path: Path, name: str, start: str
) -> None:
    w = world("blog", "shop")
    out = tmp_path / name
    main(["check", "-i", inv, "-o", str(out)], fleet=w.fleet())
    assert out.read_text(encoding="utf-8").startswith(start)


def test_json_to_stdout(inv: str, world: Build, capsys: pytest.CaptureFixture[str]) -> None:
    w = world("blog", "shop")
    main(["updates", "-i", inv, "--tag", "shop", "-f", "json"], fleet=w.fleet())
    data = json.loads(capsys.readouterr().out)
    assert [s["site"] for s in data["sites"]] == ["shop"]


def test_unwritable_output_exits_2(inv: str, world: Build, tmp_path: Path) -> None:
    w = world("blog", "shop")
    target = tmp_path / "missing-dir" / "r.json"
    assert main(["check", "-i", inv, "-o", str(target)], fleet=w.fleet()) == ExitCode.USAGE


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "wp-fleet 0.1.0" in capsys.readouterr().out
