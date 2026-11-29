from __future__ import annotations

from datetime import UTC, datetime

import pytest

from conftest import FakeWP, make_site
from wp_fleet.errors import ParseError, RemoteError
from wp_fleet.ssh import SSHClient
from wp_fleet.wpcli import (
    WPCLI,
    backup_filename,
    extract_json,
    parse_components,
    parse_core_updates,
    parse_df,
)


def client(fake: FakeWP | None = None, **site_kw: object) -> tuple[WPCLI, FakeWP]:
    fake = fake or FakeWP()
    return WPCLI(SSHClient(make_site(**site_kw), runner=fake)), fake  # type: ignore[arg-type]


def test_command_cds_and_passes_path() -> None:
    wp, _ = client()
    cmd = wp.command(["core", "version"])
    assert cmd == "cd /var/www/blog && wp --path=/var/www/blog --no-color core version"


def test_command_with_custom_wp_cli_and_home_path() -> None:
    wp, _ = client(wp_cli="php /opt/wp-cli.phar", path="~/public_html")
    cmd = wp.command(["plugin", "list"])
    assert cmd.startswith('cd "$HOME"/public_html && php /opt/wp-cli.phar --path="$HOME"/')


def test_extract_json_skips_php_notices() -> None:
    text = 'PHP Deprecated:  foo in bar.php on line 3\n[{"name": "x"}]'
    assert extract_json(text) == [{"name": "x"}]


@pytest.mark.parametrize("text", ["", "   ", "not json at all"])
def test_extract_json_errors(text: str) -> None:
    with pytest.raises(ParseError):
        extract_json(text)


def test_parse_components_update_version() -> None:
    rows = parse_components(
        '[{"name":"a","status":"active","version":"1.0","update_version":"1.1"},'
        '{"name":"b","status":"inactive","version":"2.0","update_version":""}]'
    )
    assert rows[0].has_update and rows[0].update_version == "1.1"
    assert not rows[1].has_update and rows[1].update_version is None


def test_parse_components_rejects_bad_rows() -> None:
    with pytest.raises(ParseError):
        parse_components('[{"version": "1"}]')
    with pytest.raises(ParseError):
        parse_components('{"name": "a"}')


def test_parse_core_updates_latest_message() -> None:
    assert parse_core_updates("Success: WordPress is at the latest version.") == []
    assert parse_core_updates("") == []


def test_parse_core_updates_json() -> None:
    ups = parse_core_updates('[{"version":"6.6.1","update_type":"minor","package_url":"u"}]')
    assert ups[0].version == "6.6.1" and ups[0].update_type == "minor"


def test_parse_df() -> None:
    header = "Filesystem 1024-blocks Used Available Capacity Mounted on"
    du = parse_df(header + "\n/dev/x 200 50 150 25% /")
    assert (du.total_kb, du.used_kb, du.available_kb) == (200, 50, 150)
    assert du.used_percent == 25.0


@pytest.mark.parametrize("text", ["", "header only", "h\n/dev/x a b c"])
def test_parse_df_errors(text: str) -> None:
    with pytest.raises(ParseError):
        parse_df(text)


def test_backup_filename_is_timestamped() -> None:
    name = backup_filename("blog", datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    assert name == "blog-20260102T030405Z.sql"


def test_read_methods_against_fake_server() -> None:
    wp, _ = client(FakeWP(noise="PHP Notice: x\n"))
    assert wp.core_version() == "6.5.2"
    assert wp.core_updates()[0].version == "6.6.1"
    assert [p.name for p in wp.plugins()] == ["akismet", "woocommerce"]
    assert wp.themes()[0].update_version == "1.2"
    assert wp.php_version() == "8.2.20"
    assert wp.disk_usage().used_percent == 25.0
    assert wp.eval_ok()


def test_db_export_creates_private_dir_and_returns_path() -> None:
    wp, fake = client(backup_dir="/srv/backups")
    path = wp.db_export("blog-1.sql")
    assert path == "/srv/backups/blog-1.sql"
    cmd = fake.calls[-1]
    assert cmd.startswith("umask 077 && mkdir -p /srv/backups && cd /var/www/blog")
    assert "db export /srv/backups/blog-1.sql --porcelain" in cmd


def test_db_export_failure_raises() -> None:
    wp, _ = client(FakeWP(fail={"db export": (1, "", "mysqldump: Got error")}))
    with pytest.raises(RemoteError, match="mysqldump"):
        wp.db_export("x.sql")


def test_update_commands_pass_exclude() -> None:
    wp, fake = client()
    wp.plugin_update_all(["woocommerce", "akismet"])
    assert fake.calls[-1].endswith("plugin update --all --exclude=woocommerce,akismet")
    wp.theme_update_all()
    assert fake.calls[-1].endswith("theme update --all")


def test_core_update_runs_update_db() -> None:
    wp, fake = client()
    wp.core_update()
    assert fake.calls[-2].endswith("core update")
    assert fake.calls[-1].endswith("core update-db")
    assert fake.core == "6.6.1"


def test_eval_ok_false_on_fatal() -> None:
    fake = FakeWP(fatal_after_update=True, updated=True)
    wp, _ = client(fake)
    assert wp.eval_ok() is False
