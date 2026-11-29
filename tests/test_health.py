from __future__ import annotations

import urllib.error

import pytest

from conftest import FakeWeb, FakeWP, make_site
from wp_fleet.health import HttpResponse, check_site, find_fatal, urllib_fetch
from wp_fleet.ssh import SSHClient
from wp_fleet.wpcli import WPCLI


def wp_for(fake: FakeWP) -> WPCLI:
    return WPCLI(SSHClient(make_site(), runner=fake))


def test_healthy_site() -> None:
    web = FakeWeb()
    result = check_site(make_site(), wp_for(FakeWP()), fetch=web)
    assert result.ok
    assert result.http_status == 200
    assert result.checks == {"http_200": True, "no_php_fatal": True, "wp_cli_boots": True}
    assert web.calls == ["https://blog.example.com/"]


def test_non_200_is_unhealthy() -> None:
    web = FakeWeb()
    web.pages["https://blog.example.com/"] = HttpResponse(503, "Service Unavailable")
    result = check_site(make_site(), None, fetch=web)
    assert not result.ok
    assert result.checks["http_200"] is False
    assert "HTTP 503" in result.problems[0]


def test_critical_error_page_is_detected_even_with_200() -> None:
    web = FakeWeb()
    web.pages["https://blog.example.com/"] = HttpResponse(
        200, "<p>There has been a critical error on this website.</p>"
    )
    result = check_site(make_site(), None, fetch=web)
    assert not result.ok
    assert result.checks["no_php_fatal"] is False


def test_network_error_is_reported() -> None:
    web = FakeWeb()
    web.pages["https://blog.example.com/"] = urllib.error.URLError("Name or service not known")
    result = check_site(make_site(), None, fetch=web)
    assert not result.ok
    assert "Name or service not known" in result.problems[0]


def test_wp_cli_fatal_fails_health() -> None:
    fake = FakeWP(fatal_after_update=True, updated=True)
    result = check_site(make_site(), wp_for(fake), fetch=FakeWeb())
    assert not result.ok
    assert result.checks["wp_cli_boots"] is False
    assert any("WP-CLI" in p for p in result.problems)


def test_wp_cli_unreachable_fails_health() -> None:
    result = check_site(make_site(), wp_for(FakeWP(unreachable=True)), fetch=FakeWeb())
    assert not result.ok
    assert any("ssh" in p for p in result.problems)


def test_custom_health_path() -> None:
    web = FakeWeb()
    check_site(make_site(health_path="/wp-login.php"), None, fetch=web)
    assert web.calls == ["https://blog.example.com/wp-login.php"]


@pytest.mark.parametrize(
    ("body", "found"),
    [
        ("<b>Fatal error</b>: Uncaught Error", "fatal error:"),
        ("Parse error: syntax error", "parse error:"),
        ("Error establishing a database connection", "error establishing a database connection"),
        ("all good", None),
    ],
)
def test_find_fatal(body: str, found: str | None) -> None:
    assert find_fatal(body) == found


def test_urllib_fetch_refuses_non_http() -> None:
    with pytest.raises(ValueError, match="non-HTTP"):
        urllib_fetch("file:///etc/passwd", 1.0)
