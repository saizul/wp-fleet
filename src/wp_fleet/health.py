"""Post-update health checks: HTTP 200, no PHP fatal in the page, WP-CLI boots."""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from wp_fleet import __version__
from wp_fleet.errors import RemoteError
from wp_fleet.inventory import Site
from wp_fleet.models import HealthResult
from wp_fleet.wpcli import WPCLI

# Markers WordPress/PHP print when a page dies. WordPress 5.2+ shows the
# "critical error" message from its fatal error handler.
FATAL_MARKERS = (
    "there has been a critical error on this website",
    "there has been a critical error on your website",
    "fatal error:",
    "parse error:",
    "error establishing a database connection",
)

MAX_BODY_BYTES = 2_000_000
_TAG_RE = re.compile(r"<[^>]{0,200}>")


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: str


Fetcher = Callable[[str, float], HttpResponse]


def urllib_fetch(url: str, timeout: float) -> HttpResponse:
    """GET ``url`` and return status + (truncated) body. Redirects are followed."""
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"refusing non-HTTP URL: {url!r}")
    req = urllib.request.Request(  # noqa: S310 - scheme checked above
        url,
        headers={
            "User-Agent": f"wp-fleet/{__version__} (health check)",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - scheme checked above
            body = resp.read(MAX_BODY_BYTES).decode("utf-8", errors="replace")
            return HttpResponse(status=resp.status, body=body)
    except urllib.error.HTTPError as exc:
        body = exc.read(MAX_BODY_BYTES).decode("utf-8", errors="replace") if exc.fp else ""
        return HttpResponse(status=exc.code, body=body)


def find_fatal(body: str) -> str | None:
    """Return the first PHP/WordPress error marker found in a page, ignoring HTML tags."""
    lowered = _TAG_RE.sub("", body).lower()
    for marker in FATAL_MARKERS:
        if marker in lowered:
            return marker
    return None


def check_site(
    site: Site,
    wp: WPCLI | None,
    *,
    fetch: Fetcher = urllib_fetch,
    timeout: float = 20.0,
) -> HealthResult:
    """Run all health checks for one site. Never raises for check failures."""
    result = HealthResult(ok=True)
    start = time.monotonic()
    url = site.health_url
    try:
        resp = fetch(url, timeout)
        result.http_status = resp.status
        result.checks["http_200"] = resp.status == 200
        if resp.status != 200:
            result.problems.append(f"{url} returned HTTP {resp.status}")
        marker = find_fatal(resp.body)
        result.checks["no_php_fatal"] = marker is None
        if marker:
            result.problems.append(f"page contains PHP error marker: {marker!r}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        result.checks["http_200"] = False
        result.problems.append(f"{url} request failed: {reason}")

    if wp is not None:
        try:
            boots = wp.eval_ok()
        except RemoteError as exc:
            boots = False
            result.problems.append(str(exc))
        result.checks["wp_cli_boots"] = boots
        if not boots and not any("wp-cli" in p.lower() for p in result.problems):
            result.problems.append("WP-CLI could not load WordPress (possible PHP fatal)")

    result.elapsed_ms = int((time.monotonic() - start) * 1000)
    result.ok = all(result.checks.values()) and not result.problems
    return result
