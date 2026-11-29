"""Render a :class:`RunReport` as text, JSON, Markdown or a standalone HTML page."""

from __future__ import annotations

import html
import json

from wp_fleet import __version__
from wp_fleet.models import RunReport, SiteReport

FORMATS = ("text", "json", "markdown", "html")


def _pending_summary(s: SiteReport) -> str:
    parts = []
    if s.core_updates:
        parts.append(f"core {s.core_updates[0].version}")
    if s.plugin_updates:
        parts.append(f"{len(s.plugin_updates)} plugin(s)")
    if s.theme_updates:
        parts.append(f"{len(s.theme_updates)} theme(s)")
    return ", ".join(parts) or "-"


def _disk(s: SiteReport) -> str:
    return f"{s.disk.used_percent}%" if s.disk else "-"


def _health(s: SiteReport) -> str:
    if s.health is None:
        return "-"
    code = s.health.http_status if s.health.http_status is not None else "n/a"
    return f"{'ok' if s.health.ok else 'FAIL'} ({code})"


def _headline(run: RunReport) -> str:
    summary = ", ".join(f"{v} {k}" for k, v in sorted(run.summary().items())) or "no sites"
    mode = " (dry run)" if run.dry_run and run.command == "update" else ""
    return f"wp-fleet {run.command}{mode}: {len(run.sites)} site(s): {summary}"


def _details(s: SiteReport) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    pending = [f"core -> {u.version} ({u.update_type})" for u in s.core_updates[:1]]
    pending += [f"plugin {p.name} {p.version} -> {p.update_version}" for p in s.plugin_updates]
    pending += [f"theme {t.name} {t.version} -> {t.update_version}" for t in s.theme_updates]
    if pending and not s.changes:
        sections.append(("Pending", pending))
    if s.changes:
        sections.append(("Changes", s.changes))
    if s.backup_file:
        sections.append(("Backup", [s.backup_file]))
    if s.rollback:
        sections.append(("Rollback", s.rollback))
    if s.errors:
        sections.append(("Errors", s.errors))
    if s.notes:
        sections.append(("Notes", s.notes))
    return sections


def render_text(run: RunReport) -> str:
    rows = [("SITE", "STATUS", "CORE", "PHP", "PENDING", "DISK", "HEALTH")]
    for s in run.sites:
        rows.append(
            (
                s.site,
                s.status.value,
                s.core_version or "-",
                s.php_version or "-",
                _pending_summary(s),
                _disk(s),
                _health(s),
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = [_headline(run), ""]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip() for r in rows]
    for s in run.sites:
        details = _details(s)
        if not details:
            continue
        lines += ["", f"[{s.site}]"]
        for title, items in details:
            lines.append(f"  {title}:")
            lines += [f"    - {item}" for item in items]
    if run.message:
        lines += ["", run.message]
    return "\n".join(lines) + "\n"


def render_json(run: RunReport) -> str:
    data = {"tool": "wp-fleet", "version": __version__, **run.to_dict()}
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(run: RunReport) -> str:
    lines = [f"# {_md(_headline(run))}", "", f"Started: {run.started_at}", ""]
    if run.message:
        lines += [f"> **{_md(run.message)}**", ""]
    lines += [
        "| Site | Status | Core | PHP | Pending | Disk | Health |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in run.sites:
        cells = [
            s.site,
            s.status.value,
            s.core_version or "-",
            s.php_version or "-",
            _pending_summary(s),
            _disk(s),
            _health(s),
        ]
        lines.append("| " + " | ".join(_md(c) for c in cells) + " |")
    for s in run.sites:
        details = _details(s)
        if not details:
            continue
        lines += ["", f"## {_md(s.site)}"]
        for title, items in details:
            lines += ["", f"**{title}**", ""]
            if title == "Rollback":
                lines += ["```sh", *items, "```"]
            else:
                lines += [f"- {_md(i)}" for i in items]
    return "\n".join(lines) + "\n"


_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:2rem;color:#1d2327}
h1{font-size:1.3rem}table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border:1px solid #dcdcde;padding:.4rem .6rem;text-align:left;font-size:.9rem}
th{background:#f6f7f7}.s-ok,.s-updated{color:#00a32a}.s-pending,.s-planned{color:#996800}
.s-failed,.s-unhealthy,.s-unreachable{color:#d63638;font-weight:600}.s-skipped{color:#646970}
pre{background:#f6f7f7;padding:.6rem;overflow:auto}section{margin-top:1.5rem}
""".strip()


def render_html(run: RunReport) -> str:
    e = html.escape
    rows = []
    for s in run.sites:
        cells = [
            s.core_version or "-",
            s.php_version or "-",
            _pending_summary(s),
            _disk(s),
            _health(s),
        ]
        rows.append(
            f"<tr><td>{e(s.site)}</td><td class='s-{e(s.status.value)}'>{e(s.status.value)}</td>"
            + "".join(f"<td>{e(c)}</td>" for c in cells)
            + "</tr>"
        )
    sections = []
    for s in run.sites:
        details = _details(s)
        if not details:
            continue
        body = [f"<section><h2>{e(s.site)}</h2>"]
        for title, items in details:
            body.append(f"<h3>{e(title)}</h3>")
            if title == "Rollback":
                body.append("<pre>" + e("\n".join(items)) + "</pre>")
            else:
                body.append("<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>")
        body.append("</section>")
        sections.append("".join(body))
    message = f"<p><strong>{e(run.message)}</strong></p>" if run.message else ""
    return (
        "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
        f"<title>{e(_headline(run))}</title><style>{_CSS}</style></head><body>"
        f"<h1>{e(_headline(run))}</h1><p>Started {e(run.started_at)}</p>{message}"
        "<table><thead><tr><th>Site</th><th>Status</th><th>Core</th><th>PHP</th>"
        "<th>Pending</th><th>Disk</th><th>Health</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
        + "".join(sections)
        + f"<footer><p>Generated by wp-fleet {e(__version__)}</p></footer></body></html>\n"
    )


def render(run: RunReport, fmt: str) -> str:
    if fmt == "json":
        return render_json(run)
    if fmt == "markdown":
        return render_markdown(run)
    if fmt == "html":
        return render_html(run)
    if fmt == "text":
        return render_text(run)
    raise ValueError(f"unknown format {fmt!r}; choose one of {', '.join(FORMATS)}")
