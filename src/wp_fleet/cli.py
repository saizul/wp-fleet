"""Command-line interface: ``wp-fleet <command> [options]``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from wp_fleet import __version__
from wp_fleet.errors import ExitCode, FleetError
from wp_fleet.fleet import COMPONENTS, Fleet, UpdateOptions
from wp_fleet.inventory import load_inventory
from wp_fleet.models import RunReport
from wp_fleet.report import FORMATS, render, render_text

DEFAULT_INVENTORY = "fleet.yml"
ENV_INVENTORY = "WP_FLEET_INVENTORY"
_EXT_FORMATS = {".json": "json", ".md": "markdown", ".markdown": "markdown", ".html": "html"}


def _components(value: str) -> tuple[str, ...]:
    items = tuple(v.strip() for v in value.split(",") if v.strip())
    bad = [c for c in items if c not in COMPONENTS]
    if bad or not items:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(COMPONENTS)} (comma-separated)")
    return items


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an integer") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-i",
        "--inventory",
        default=os.environ.get(ENV_INVENTORY, DEFAULT_INVENTORY),
        help=f"inventory YAML (default: ${ENV_INVENTORY} or ./{DEFAULT_INVENTORY})",
    )
    common.add_argument(
        "-s", "--site", action="append", default=[], help="only this site (repeatable)"
    )
    common.add_argument(
        "-t", "--tag", action="append", default=[], help="only sites with this tag (repeatable)"
    )
    common.add_argument(
        "-p", "--parallel", type=_positive, default=4, help="max sites at once (default: 4)"
    )
    common.add_argument(
        "-f", "--format", choices=FORMATS, help="output format (default: text, or from -o suffix)"
    )
    common.add_argument("-o", "--output", help="write the report to this file")
    common.add_argument(
        "--http-timeout", type=_positive, default=20, help="health check timeout in seconds"
    )
    common.add_argument("-v", "--verbose", action="store_true", help="debug logging to stderr")

    parser = argparse.ArgumentParser(
        prog="wp-fleet",
        description="Manage many WordPress sites from one YAML inventory over SSH + WP-CLI.",
        epilog=(
            "exit codes: 0 ok, 1 site failure, 2 usage/inventory error, "
            "3 updates pending (updates), 4 canary failed (update --apply)"
        ),
    )
    parser.add_argument("--version", action="version", version=f"wp-fleet {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    sub.add_parser("validate", parents=[common], help="validate the inventory file and exit")
    check = sub.add_parser(
        "check", parents=[common], help="inventory: core/plugin/theme versions, PHP, disk"
    )
    check.add_argument(
        "--fail-on-pending", action="store_true", help="exit 3 when any update is pending"
    )
    sub.add_parser(
        "updates", parents=[common], help="report pending updates (exit 3 if any are pending)"
    )
    sub.add_parser("health", parents=[common], help="HTTP 200 + no PHP fatal + WP-CLI boots")

    upd = sub.add_parser(
        "update",
        parents=[common],
        help="update sites (dry run unless --apply): backup, canary, health check",
    )
    upd.add_argument("--apply", action="store_true", help="actually change sites")
    upd.add_argument(
        "--only",
        type=_components,
        default=COMPONENTS,
        metavar="LIST",
        help="components to update: core,plugins,themes (default: all)",
    )
    upd.add_argument("--no-canary", action="store_true", help="do not update a canary site first")
    upd.add_argument(
        "--skip-precheck",
        action="store_true",
        help="update even if the site is unhealthy before the update",
    )
    return parser


def _exit_code(command: str, run: RunReport, fail_on_pending: bool) -> ExitCode:
    if run.aborted:
        return ExitCode.CANARY_FAILED
    if run.failed_sites:
        return ExitCode.SITE_FAILURE
    if (command == "updates" or fail_on_pending) and run.pending_total:
        return ExitCode.UPDATES_PENDING
    return ExitCode.OK


def _emit(run: RunReport, fmt: str | None, output: str | None) -> None:
    if output:
        chosen = fmt or _EXT_FORMATS.get(Path(output).suffix.lower(), "text")
        Path(output).write_text(render(run, chosen), encoding="utf-8")
        sys.stdout.write(render_text(run))
        sys.stdout.write(f"\nreport written to {output}\n")
    else:
        sys.stdout.write(render(run, fmt or "text"))


def main(argv: Sequence[str] | None = None, *, fleet: Fleet | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        inventory = load_inventory(args.inventory)
        sites = inventory.select(args.site, args.tag)
    except FleetError as exc:
        print(f"wp-fleet: error: {exc}", file=sys.stderr)
        return ExitCode.USAGE

    if args.command == "validate":
        print(f"inventory OK: {len(inventory.sites)} site(s) in {inventory.source}")
        return ExitCode.OK
    if not sites:
        print("wp-fleet: error: no sites match the given --site/--tag filters", file=sys.stderr)
        return ExitCode.USAGE

    try:
        runner = fleet or Fleet(parallel=args.parallel, http_timeout=float(args.http_timeout))
        if args.command == "check":
            run = runner.check(sites)
        elif args.command == "updates":
            run = runner.pending(sites)
        elif args.command == "health":
            run = runner.health(sites)
        else:
            options = UpdateOptions(
                apply=args.apply,
                components=args.only,
                canary=not args.no_canary,
                precheck=not args.skip_precheck,
            )
            run = runner.update(sites, options)
    except FleetError as exc:
        print(f"wp-fleet: error: {exc}", file=sys.stderr)
        return ExitCode.USAGE

    try:
        _emit(run, args.format, args.output)
    except OSError as exc:
        print(f"wp-fleet: error: cannot write report: {exc}", file=sys.stderr)
        return ExitCode.USAGE
    return _exit_code(args.command, run, getattr(args, "fail_on_pending", False))
