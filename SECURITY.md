# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | yes |

## Reporting a vulnerability

Please do **not** open a public issue for security problems.

Use GitHub private vulnerability reporting instead: open the
[Security tab](https://github.com/saizul/wp-fleet/security) of this repository and
click **Report a vulnerability**. Include the version, what you ran, what happened and,
if possible, a minimal inventory that shows the problem (with real hostnames removed).

You can expect a first reply within 7 days. Once a fix is ready it will be released and
credited to you in the changelog, unless you prefer to stay anonymous.

## Design notes

- wp-fleet never stores or asks for passwords. SSH authentication is done by your OpenSSH
  client with `BatchMode=yes`, so it fails instead of prompting.
- Inventory values that end up in remote shell commands are validated and shell-quoted.
- Database backups are written with `umask 077` so only the SSH user can read them.
  They contain your full database: protect and rotate them.
- Reports can contain hostnames, paths and plugin versions. Treat them as internal.
