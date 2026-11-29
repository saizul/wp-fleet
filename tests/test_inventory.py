from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from wp_fleet.errors import InventoryError
from wp_fleet.inventory import DEFAULT_BACKUP_DIR, load_inventory, parse_inventory


def doc(**site: Any) -> dict[str, Any]:
    base = {"name": "blog", "host": "blog.example.com", "path": "/var/www/blog"}
    base["url"] = "https://blog.example.com"
    base.update(site)
    return {"sites": [base]}


def test_minimal_site_gets_defaults() -> None:
    inv = parse_inventory(doc())
    site = inv.sites[0]
    assert site.name == "blog"
    assert site.user is None
    assert site.port is None
    assert site.wp_cli == "wp"
    assert site.backup_dir == DEFAULT_BACKUP_DIR
    assert site.health_url == "https://blog.example.com/"
    assert site.destination == "blog.example.com"


def test_defaults_are_merged_and_site_overrides() -> None:
    data = doc(user="alice")
    data["defaults"] = {"user": "deploy", "port": 2222, "tags": ["prod"], "timeout": 60}
    site = parse_inventory(data).sites[0]
    assert site.user == "alice"
    assert site.port == 2222
    assert site.tags == ("prod",)
    assert site.timeout == 60
    assert site.destination == "alice@blog.example.com"


def test_tags_accept_comma_string() -> None:
    site = parse_inventory(doc(tags="a, b,c")).sites[0]
    assert site.tags == ("a", "b", "c")


def test_health_url_joins_path() -> None:
    site = parse_inventory(doc(url="https://x.test/", health_path="/shop/")).sites[0]
    assert site.health_url == "https://x.test/shop/"


def test_trailing_slash_stripped_from_path() -> None:
    assert parse_inventory(doc(path="/var/www/blog/")).sites[0].path == "/var/www/blog"


@pytest.mark.parametrize("key", ["password", "ssh_password", "PASSWORD", "db_password"])
def test_passwords_are_rejected(key: str) -> None:
    with pytest.raises(InventoryError, match="never stores passwords"):
        parse_inventory(doc(**{key: "x"}))


def test_password_in_defaults_rejected() -> None:
    data = doc()
    data["defaults"] = {"password": "x"}
    with pytest.raises(InventoryError, match="passwords"):
        parse_inventory(data)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"name": "bad name"}, "'name'"),
        ({"host": ""}, "'host'"),
        ({"host": "a;rm -rf"}, "'host'"),
        ({"path": "relative/dir"}, "'path'"),
        ({"url": "ftp://x"}, "'url'"),
        ({"port": 70000}, "'port'"),
        ({"port": True}, "'port'"),
        ({"timeout": 0}, "'timeout'"),
        ({"canary": "yes"}, "'canary'"),
        ({"user": "bad user"}, "'user'"),
        ({"backup_dir": "backups"}, "'backup_dir'"),
        ({"health_path": "health"}, "'health_path'"),
        ({"tags": [1, 2]}, "'tags'"),
        ({"ssh_options": ["-oProxyCommand=evil"]}, "ssh option"),
        ({"wp_cli": " "}, "'wp_cli'"),
        ({"colour": "blue"}, "unknown key"),
    ],
)
def test_invalid_site_fields(override: dict[str, Any], message: str) -> None:
    with pytest.raises(InventoryError, match=message):
        parse_inventory(doc(**override))


def test_duplicate_names_rejected() -> None:
    data = doc()
    data["sites"].append(dict(data["sites"][0]))
    with pytest.raises(InventoryError, match="duplicate"):
        parse_inventory(data)


@pytest.mark.parametrize("data", [None, [], {"sites": []}, {"sites": "x"}, {"other": 1}])
def test_bad_document_shapes(data: Any) -> None:
    with pytest.raises(InventoryError):
        parse_inventory(data)


def test_unsupported_default_key() -> None:
    data = doc()
    data["defaults"] = {"name": "x"}
    with pytest.raises(InventoryError, match="unsupported"):
        parse_inventory(data)


def make_inv() -> Any:
    data = {
        "sites": [
            {"name": "a", "host": "a", "path": "/a", "url": "https://a.test", "tags": ["prod"]},
            {
                "name": "b",
                "host": "b",
                "path": "/b",
                "url": "https://b.test",
                "tags": ["prod", "shop"],
            },
            {"name": "c", "host": "c", "path": "/c", "url": "https://c.test", "tags": ["staging"]},
        ]
    }
    return parse_inventory(data)


def test_select_all() -> None:
    assert [s.name for s in make_inv().select()] == ["a", "b", "c"]


def test_select_by_name_and_tag() -> None:
    inv = make_inv()
    assert [s.name for s in inv.select(names=["c", "a"])] == ["a", "c"]
    assert [s.name for s in inv.select(tags=["prod"])] == ["a", "b"]
    assert [s.name for s in inv.select(tags=["prod", "shop"])] == ["b"]
    assert inv.select(names=["c"], tags=["prod"]) == []


def test_select_unknown_name_raises() -> None:
    with pytest.raises(InventoryError, match="unknown site"):
        make_inv().select(names=["zzz"])


def test_load_inventory_from_file(tmp_path: Path) -> None:
    f = tmp_path / "fleet.yml"
    f.write_text(
        "defaults:\n  user: deploy\nsites:\n"
        "  - name: blog\n    host: blog\n    path: /srv/blog\n    url: https://blog.test\n",
        encoding="utf-8",
    )
    inv = load_inventory(f)
    assert inv.source == f
    assert inv.sites[0].user == "deploy"


def test_load_missing_file(tmp_path: Path) -> None:
    with pytest.raises(InventoryError, match="not found"):
        load_inventory(tmp_path / "nope.yml")


def test_load_invalid_yaml(tmp_path: Path) -> None:
    f = tmp_path / "bad.yml"
    f.write_text("sites: [\n", encoding="utf-8")
    with pytest.raises(InventoryError, match="invalid YAML"):
        load_inventory(f)


def test_example_inventory_is_valid() -> None:
    example = Path(__file__).resolve().parent.parent / "examples" / "fleet.yml"
    inv = load_inventory(example)
    assert len(inv.sites) >= 2
    assert any(s.canary for s in inv.sites)
