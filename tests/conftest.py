"""Test doubles: a fake ``subprocess.run`` that simulates WP-CLI on a remote host.

No test ever spawns a real ssh process or makes a network request.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from wp_fleet.fleet import Fleet
from wp_fleet.health import HttpResponse
from wp_fleet.inventory import Site
from wp_fleet.ssh import SSHClient
from wp_fleet.wpcli import WPCLI


def make_site(name: str = "blog", **kw: Any) -> Site:
    base: dict[str, Any] = {
        "host": f"{name}.example.com",
        "path": f"/var/www/{name}",
        "url": f"https://{name}.example.com",
    }
    base.update(kw)
    return Site(name=name, **base)


@dataclass
class FakeWP:
    """Simulates one server running WordPress + WP-CLI."""

    core: str = "6.5.2"
    core_latest: str | None = "6.6.1"
    php: str = "8.2.20"
    plugins: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"name": "akismet", "status": "active", "version": "5.3", "update_version": "5.3.3"},
            {"name": "woocommerce", "status": "active", "version": "9.0.0", "update_version": ""},
        ]
    )
    themes: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "name": "twentytwentyfour",
                "status": "active",
                "version": "1.1",
                "update_version": "1.2",
            },
        ]
    )
    fail: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    unreachable: bool = False
    fatal_after_update: bool = False
    updated: bool = False
    noise: str = ""
    calls: list[str] = field(default_factory=list)

    def _rows(self, items: list[dict[str, Any]]) -> str:
        return self.noise + json.dumps(items)

    @staticmethod
    def _bump(items: list[dict[str, Any]], cmd: str) -> None:
        excluded: set[str] = set()
        for part in cmd.split():
            if part.startswith("--exclude="):
                excluded = set(part.split("=", 1)[1].split(","))
        for item in items:
            if item["name"] not in excluded and item.get("update_version"):
                item["version"] = item["update_version"]
                item["update_version"] = ""

    def handle(self, cmd: str) -> tuple[int, str, str]:
        for key, result in self.fail.items():
            if key in cmd:
                return result
        if "wp-fleet-ok" in cmd:
            if self.fatal_after_update and self.updated:
                return 1, "", "PHP Fatal error:  Uncaught Error in plugin.php"
            return 0, "wp-fleet-ok", ""
        if "PHP_VERSION" in cmd:
            return 0, self.php + "\n", ""
        if cmd.startswith("df -Pk"):
            return (
                0,
                "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                "/dev/sda1 1000000 250000 750000 25% /\n",
                "",
            )
        if " db export " in cmd:
            path = cmd.split(" db export ", 1)[1].split(" --porcelain")[0].strip("'")
            path = path.replace('"$HOME"', "/home/deploy")  # what the remote shell would do
            return 0, path + "\n", ""
        if "core version" in cmd:
            return 0, self.core + "\n", ""
        if "core check-update" in cmd:
            if not self.core_latest or self.core_latest == self.core:
                return 0, "Success: WordPress is at the latest version.\n", ""
            payload = [{"version": self.core_latest, "update_type": "minor", "package_url": "x"}]
            return 0, self.noise + json.dumps(payload), ""
        if "core update-db" in cmd:
            return 0, "Success: WordPress database upgraded successfully", ""
        if "core update" in cmd:
            if self.core_latest:
                self.core = self.core_latest
            self.updated = True
            return 0, "Success: WordPress updated successfully.", ""
        if "plugin list" in cmd:
            return 0, self._rows(self.plugins), ""
        if "theme list" in cmd:
            return 0, self._rows(self.themes), ""
        if "plugin update --all" in cmd:
            self._bump(self.plugins, cmd)
            self.updated = True
            return 0, "Success: Updated.", ""
        if "theme update --all" in cmd:
            self._bump(self.themes, cmd)
            self.updated = True
            return 0, "Success: Updated.", ""
        return 1, "", f"fake: unhandled command {cmd}"

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmd = argv[-1]
        self.calls.append(cmd)
        if self.unreachable:
            return subprocess.CompletedProcess(argv, 255, "", "ssh: connect to host: timed out")
        rc, out, err = self.handle(cmd)
        return subprocess.CompletedProcess(argv, rc, out, err)


class FakeWeb:
    """Fake HTTP fetcher keyed by URL; default is a healthy 200 page."""

    def __init__(self) -> None:
        self.pages: dict[str, HttpResponse | Callable[[], HttpResponse] | Exception] = {}
        self.calls: list[str] = []

    def __call__(self, url: str, timeout: float) -> HttpResponse:
        self.calls.append(url)
        page = self.pages.get(url, HttpResponse(200, "<html>Hello world</html>"))
        if isinstance(page, Exception):
            raise page
        if callable(page):
            return page()
        return page


@dataclass
class World:
    servers: dict[str, FakeWP]
    web: FakeWeb

    def factory(self, site: Site) -> WPCLI:
        return WPCLI(SSHClient(site, runner=self.servers[site.name]))

    def fleet(self, parallel: int = 4) -> Fleet:
        return Fleet(factory=self.factory, fetch=self.web, parallel=parallel)


@pytest.fixture
def world() -> Callable[..., World]:
    def build(*names: str, **servers: FakeWP) -> World:
        all_servers = {n: FakeWP() for n in names}
        all_servers.update(servers)
        return World(servers=all_servers, web=FakeWeb())

    return build
