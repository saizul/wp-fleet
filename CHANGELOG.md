# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-11-29

### Added

- YAML inventory with `defaults`, tags, canary flag, per-site exclusions and strict validation (password keys are refused).
- `validate`, `check`, `updates`, `health` and `update` commands.
- SSH through the system `ssh` binary with `BatchMode=yes`, so `~/.ssh/config` and ssh-agent are respected.
- Safe updates: dry run by default, `wp db export` backup before any change, canary-first rollout that stops on failure, health pre-check, rollback notes.
- Health checks: HTTP 200, no PHP fatal / WordPress critical error text, WordPress boots through WP-CLI.
- Parallelism limit (`--parallel`).
- Text, JSON, Markdown and HTML reports.
- Stable exit codes for cron and CI (0, 1, 2, 3, 4).

[Unreleased]: https://github.com/saizul/wp-fleet/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/saizul/wp-fleet/releases/tag/v0.1.0
