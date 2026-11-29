# wp-fleet

[![CI](https://github.com/saizul/wp-fleet/actions/workflows/ci.yml/badge.svg)](https://github.com/saizul/wp-fleet/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/saizul/wp-fleet?sort=semver)](https://github.com/saizul/wp-fleet/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/saizul/wp-fleet?style=social)](https://github.com/saizul/wp-fleet/stargazers)

**Manage many WordPress sites from one YAML file: see what needs updating, then update safely with backups, a canary site and health checks, over plain SSH and WP-CLI.**

Agencies and freelancers often look after 10 to 200 WordPress installs spread across VPSes and shared hosts. `wp-fleet` runs WP-CLI on each server through your own `ssh` client, so it uses the same keys, aliases and jump hosts you already have. It never stores a password, it does nothing destructive unless you pass `--apply`, and it returns exit codes you can use in cron and CI.

```text
$ wp-fleet updates -i fleet.yml
wp-fleet updates: 3 site(s): 1 ok, 2 pending

SITE          STATUS   CORE   PHP  PENDING                              DISK  HEALTH
staging-blog  pending  6.5.2  -    core 6.6.1, 1 plugin(s), 1 theme(s)  -     -
client-a      ok       6.6.1  -    -                                    -     -
shop          pending  6.6.1  -    2 plugin(s), 1 theme(s)              -     -

[staging-blog]
  Pending:
    - core -> 6.6.1 (minor)
    - plugin akismet 5.3 -> 5.3.3
    - theme twentytwentyfour 1.1 -> 1.2
...
```

## Features

- **Inventory check** (`check`): WordPress core version, PHP version, plugins, themes and disk usage for every site.
- **Pending updates report** (`updates`): core, plugin and theme updates. Exits `3` when anything is pending, which makes a simple weekly cron alert.
- **Safe updates** (`update`):
  - **Dry run by default.** Nothing changes without `--apply`.
  - **Database backup first** with `wp db export` into a private (`umask 077`) folder on the server. If the backup fails, the site is not touched.
  - **Canary first.** One site (or every site marked `canary: true`) is updated alone. If it fails or is unhealthy afterwards, the rollout stops and the other sites are left as they were.
  - **Pre-check.** A site that is already broken is skipped rather than updated.
  - **Rollback notes.** Exact `wp db import`, `wp plugin install --version=<old> --force` and `wp core update --version=<old> --force` commands for each site.
  - Per-site `exclude_plugins` / `exclude_themes`, and `--only core,plugins,themes`.
- **Health checks** (`health`, and after every update): HTTP 200 on the site URL, no PHP fatal or WordPress "critical error" text in the page, and WordPress loads through WP-CLI.
- **Parallelism limit** (`--parallel`, default 4). Results are always reported in inventory order.
- **Reports**: text, JSON, Markdown and standalone HTML (`-f` or the file suffix of `-o`).
- **CI and cron friendly**: stable exit codes and no prompts (`BatchMode=yes`).
- **Small footprint**: Python 3.11+, one dependency (PyYAML), typed (mypy strict).

## Requirements

- On your machine: Python 3.11+ and an OpenSSH client (`ssh`).
- On each server: [WP-CLI](https://wp-cli.org/) and a shell user that can run it for the site. `mysqldump` must be available for `wp db export`.
- SSH key authentication (key file or ssh-agent). Password prompts are switched off.

## Install

From a GitHub release (download the wheel from the [Releases](https://github.com/saizul/wp-fleet/releases) page):

```bash
pipx install ./wp_fleet-0.1.0-py3-none-any.whl
```

From source:

```bash
pipx install git+https://github.com/saizul/wp-fleet.git
# or
git clone https://github.com/saizul/wp-fleet.git && cd wp-fleet && pip install .
```

## Quick start

1. Write an inventory (copy [`examples/fleet.yml`](examples/fleet.yml)):

   ```yaml
   defaults:
     user: deploy
   sites:
     - name: staging-blog
       host: staging.example.com
       path: /var/www/staging-blog
       url: https://staging.example.com
       canary: true
     - name: shop
       host: shop          # alias from ~/.ssh/config
       path: /var/www/shop
       url: https://shop.example.com
       exclude_plugins: [woocommerce]
   ```

2. Check it and look around:

   ```bash
   wp-fleet validate -i fleet.yml
   wp-fleet check    -i fleet.yml
   wp-fleet updates  -i fleet.yml -o pending.html
   ```

3. Preview the update, then run it:

   ```bash
   wp-fleet update -i fleet.yml               # dry run: shows "would update ..."
   wp-fleet update -i fleet.yml --apply -o update-report.md
   ```

## CLI reference

```text
wp-fleet validate   validate the inventory file and exit
wp-fleet check      inventory: core/plugin/theme versions, PHP, disk
wp-fleet updates    report pending updates (exit 3 if any are pending)
wp-fleet health     HTTP 200 + no PHP fatal + WP-CLI boots
wp-fleet update     update sites (dry run unless --apply)
```

Options for every command:

| Option | Default | Meaning |
|---|---|---|
| `-i, --inventory FILE` | `$WP_FLEET_INVENTORY` or `./fleet.yml` | Inventory YAML |
| `-s, --site NAME` | all | Only this site (repeatable) |
| `-t, --tag TAG` | all | Only sites with this tag (repeatable; all tags must match) |
| `-p, --parallel N` | `4` | Max sites handled at the same time |
| `-f, --format` | `text` | `text`, `json`, `markdown` or `html` |
| `-o, --output FILE` | stdout | Write the report to a file; format follows `.json`, `.md`, `.html` |
| `--http-timeout S` | `20` | Health check HTTP timeout |
| `-v, --verbose` | off | Debug logging to stderr |

`check` also takes `--fail-on-pending`. `update` takes:

| Option | Meaning |
|---|---|
| `--apply` | Really update. Without it, `update` only prints the plan |
| `--only core,plugins,themes` | Limit which components are updated |
| `--no-canary` | Update all selected sites in parallel straight away |
| `--skip-precheck` | Update even if the site fails its health check before the update |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success, nothing wrong |
| `1` | At least one site failed: unreachable, WP-CLI error, update error or unhealthy |
| `2` | Usage or inventory error |
| `3` | Updates are pending (`updates`, or `check --fail-on-pending`) |
| `4` | The canary did not pass, so the rollout was stopped (`update --apply`) |

## What `update --apply` does on each site

1. Reads the core version, `wp core check-update`, `wp plugin list` and `wp theme list`.
2. Leaves the site alone if there is nothing to do after exclusions.
3. Runs the health check first, and skips the site if it is already unhealthy.
4. Runs `umask 077 && mkdir -p <backup_dir> && wp db export <backup_dir>/<site>-<UTC time>.sql --porcelain`.
5. Runs `wp core update` + `wp core update-db`, `wp plugin update --all [--exclude=...]` and `wp theme update --all [--exclude=...]`, stopping at the first error.
6. Reads the versions again, records every change and writes rollback commands.
7. Runs the health check again. The site is marked `unhealthy` if it fails.

Canary order: sites with `canary: true` run first, one at a time. If none is flagged, the first selected site is the canary. If any canary ends as `failed`, `unhealthy`, `unreachable` or `skipped`, no other site is touched and the exit code is `4`.

## Inventory reference

Top level: `defaults` (optional mapping) and `sites` (list). Any site key except `name`, `host`, `path`, `url` and `canary` can go in `defaults`.

| Key | Required | Default | Meaning |
|---|---|---|---|
| `name` | yes | | Unique short name (`[A-Za-z0-9._-]`) |
| `host` | yes | | Hostname, IP or `~/.ssh/config` alias |
| `path` | yes | | Absolute WordPress root on the server (`~/...` allowed) |
| `url` | yes | | Public site URL used for health checks |
| `user` | no | from ssh config | SSH user |
| `port` | no | from ssh config | SSH port |
| `wp_cli` | no | `wp` | How to run WP-CLI, e.g. `php ~/bin/wp-cli.phar` |
| `backup_dir` | no | `~/wp-fleet-backups` | Where database exports go on the server |
| `tags` | no | `[]` | Labels for `--tag` |
| `canary` | no | `false` | Update this site first, alone |
| `exclude_plugins` / `exclude_themes` | no | `[]` | Never update these slugs |
| `health_path` | no | `/` | Path appended to `url` for the health check |
| `timeout` | no | `300` | Seconds allowed per remote command |
| `ssh_options` | no | `[]` | Extra `-o Key=value` options for ssh |

Keys such as `password` or `ssh_password` are refused on purpose.

## Examples

Weekly cron mail when something needs updating:

```cron
0 8 * * 1  cd ~/fleet && wp-fleet updates -o pending.html || mail -s "WordPress updates pending" me@example.com < pending.html
```

Only plugin updates on one client's sites, two at a time:

```bash
wp-fleet update -t client-a --only plugins --apply -p 2
```

GitHub Actions or another CI job that fails when a site is down:

```bash
wp-fleet health -f json -o health.json
```

## FAQ

**Does it store passwords or database credentials?**
No. SSH authentication is done by your `ssh` client (keys, agent, `~/.ssh/config`). `wp db export` reads the database credentials from `wp-config.php` on the server. Inventories with password keys are refused.

**Does it need anything installed on the servers?**
Only WP-CLI, which most WordPress hosts already have. Nothing is uploaded.

**Can it roll back automatically?**
Not yet. It always takes a database backup and prints exact rollback commands, but it does not run them for you. Restoring files and database together without checking first can make things worse, so for now a person decides. See the roadmap.

**Why did the health check flag a page that looks fine?**
The check looks for text such as `Fatal error:` and "There has been a critical error on this website". A blog post that quotes those words will trip it. Point `health_path` at a page that does not.

**Shared hosting without WP-CLI on `PATH`?**
Set `wp_cli: php ~/wp-cli.phar` (or wherever it lives).

**Windows?**
It should work wherever OpenSSH and Python run, but only Linux and macOS are tested.

## Verified against

The WP-CLI commands and flags used here were checked against the official WP-CLI handbook (developer.wordpress.org/cli/commands): `plugin list` fields including `update_version`, `core check-update --format=json`, `plugin update` / `theme update` with `--all` and `--exclude`, `db export` with `--porcelain`, and `core update`. Not verified: the exact text WP-CLI prints for `core check-update` when WordPress is already current. wp-fleet treats empty output or any "latest version" message as no update.

## Roadmap

Ideas for contributors (marked `good first issue` when opened):

- [ ] `--minor` / `--patch` mode that passes WP-CLI's `--minor` / `--patch` flags
- [ ] Compress backups (`wp db export - | gzip`) and prune old ones (`--keep N`)
- [ ] Optional file backup (`tar` of `wp-content`) before updates
- [ ] `wp-fleet rollback <site>` that runs the recorded rollback commands after a confirmation
- [ ] Check the PHP error log for new fatal errors after an update
- [ ] Maintenance mode toggling via `wp maintenance-mode`
- [ ] Slack / webhook notification with the Markdown summary
- [ ] `--report-dir` that keeps a dated history of reports
- [ ] Translation (language pack) updates via `wp language core update`
- [ ] Inventory import from an existing ManageWP/MainWP CSV export

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests and beginner-friendly issues. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md), and report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © Saizul Amin
