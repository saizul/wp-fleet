# Contributing to wp-fleet

Thanks for helping. Bug reports, docs fixes and code are all welcome.

## Development setup

```bash
git clone https://github.com/saizul/wp-fleet.git
cd wp-fleet
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Checks (the same ones CI runs)

```bash
ruff check .
ruff format --check .
mypy
pytest
```

`ruff format .` fixes formatting for you.

## Tests

- Tests never open a real SSH connection or make a real HTTP request.
- `tests/conftest.py` has `FakeWP`, a fake `subprocess.run` that behaves like WP-CLI on
  a server (versions, updates, failures, unreachable hosts, PHP fatals), and `FakeWeb`, a
  fake HTTP fetcher for health checks.
- Every bug fix should come with a test that fails without the fix.
- New WP-CLI commands or flags must be checked against the official handbook at
  https://developer.wordpress.org/cli/commands/ and linked in the pull request.

## Project layout

```text
src/wp_fleet/
  inventory.py   YAML loading and validation
  ssh.py         system ssh wrapper (BatchMode, quoting, timeouts)
  wpcli.py       WP-CLI commands and output parsing
  health.py      HTTP + PHP fatal + WP-CLI boot checks
  fleet.py       parallel runs, canary rollout, backups, rollback notes
  report.py      text / JSON / Markdown / HTML output
  cli.py         argparse entry point and exit codes
```

## Pull requests

1. Open an issue first for larger changes so we can agree on the approach.
2. Keep pull requests focused: one change per PR.
3. Update `README.md` and `CHANGELOG.md` (under "Unreleased") when behaviour changes.
4. Make sure all checks above pass.

## Good first issues

These are small, well-defined and a good way to learn the code:

1. Add `--minor` / `--patch` to `update`, passed to `wp plugin update` and `wp theme update`.
2. Add a `--keep N` option that deletes old backups for a site after a successful export.
3. Gzip backups: export with `wp db export -` piped into `gzip`, and name files `.sql.gz`.
4. Show PHP version in the `updates` report (reuse `WPCLI.php_version`).
5. Add a `--fail-on-disk PERCENT` option to `check` that exits 1 when disk usage is above it.
6. Add a CSV output format to `report.py`.
7. Print a short "next steps" hint after a dry run (for example the exact `--apply` command).
8. Add `wp-fleet list` that prints the sites, tags and canary flags from the inventory.
9. Support `NO_COLOR` / `--color` once coloured text output exists.
10. Add an `examples/cron.md` page with systemd timer and cron examples.

## Code of Conduct

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
