"""Markdown and HTML report rendering."""

from __future__ import annotations

import argparse
import datetime as dt
from collections import Counter
from pathlib import Path

from .base import (
    ANSI_RE,
    APP_NAME,
    Issue,
    P9Finding,
    RepoContext,
    ValidationResult,
    esc,
    version_tuple,
)
from .tooling import TOOLCHAIN_MINIMUMS

CSS = r"""
:root {
  color-scheme: light;
  --bg: #f1f5f9;
  --panel: #ffffff;
  --ink: #0f172a;
  --muted: #64748b;
  --line: #e2e8f0;
  --accent: #2563eb;
  --accent-soft: #dbeafe;
  --error: #dc2626;
  --error-soft: #fee2e2;
  --warning: #d97706;
  --warning-soft: #fef3c7;
  --convention: #0891b2;
  --convention-soft: #cffafe;
  --pass: #16a34a;
  --pass-soft: #dcfce7;
  --skipped: #64748b;
  --skipped-soft: #e2e8f0;
  --shadow: 0 10px 30px rgba(15, 23, 42, .08);
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  background: var(--bg);
  color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.45;
}
code, pre, .mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
}
a { color: var(--accent); }
.hero {
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 65%, #1d4ed8 160%);
  color: #fff;
  padding: 30px 24px 26px;
}
.hero-inner {
  max-width: 1380px;
  margin: 0 auto;
  display: flex;
  gap: 22px;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
}
.hero h1 { margin: 0; font-size: clamp(1.7rem, 3vw, 2.5rem); letter-spacing: -.02em; }
.hero .subtitle { margin: 6px 0 0; color: #cbd5e1; }
.hero .repo {
  margin-top: 10px;
  display: inline-block;
  background: rgba(255,255,255,.09);
  border: 1px solid rgba(255,255,255,.16);
  border-radius: 999px;
  padding: 6px 12px;
  font-size: .88rem;
  color: #e2e8f0;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.hero .generated { color: #cbd5e1; font-size: .84rem; text-align: right; }
main { max-width: 1380px; margin: 0 auto; padding: 24px; }
.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 14px;
  margin-top: -46px;
  position: relative;
}
.stat {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 16px 18px;
  box-shadow: var(--shadow);
}
.stat .label { color: var(--muted); font-size: .78rem; font-weight: 700; text-transform: uppercase; letter-spacing: .07em; }
.stat .value { font-size: 1.9rem; line-height: 1.1; font-weight: 800; margin-top: 4px; }
.stat .hint { color: var(--muted); font-size: .78rem; margin-top: 4px; }
.stat.errors { border-top: 4px solid var(--error); }
.stat.warnings { border-top: 4px solid var(--warning); }
.stat.conventions { border-top: 4px solid var(--convention); }
.stat.modules { border-top: 4px solid var(--accent); }
.stat.passing { border-top: 4px solid var(--pass); }
.stat.files { border-top: 4px solid var(--convention); }
.toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  margin: 22px 0 14px;
}
.search-wrap { flex: 1 1 320px; position: relative; }
.search-wrap input {
  width: 100%;
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--ink);
  border-radius: 10px;
  padding: 11px 14px;
  font-size: .95rem;
  outline: none;
  box-shadow: 0 2px 8px rgba(15,23,42,.03);
}
.search-wrap input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.filters { display: flex; gap: 8px; flex-wrap: wrap; }
.filters button {
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--ink);
  border-radius: 999px;
  padding: 8px 13px;
  font-size: .84rem;
  font-weight: 650;
  cursor: pointer;
}
.filters button:hover { border-color: #94a3b8; }
.filters button.active { background: var(--ink); border-color: var(--ink); color: #fff; }
.visible-count { color: var(--muted); font-size: .84rem; margin-left: 4px; }
.top-rules {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 16px 18px;
  margin-bottom: 18px;
  box-shadow: 0 3px 14px rgba(15,23,42,.04);
}
.top-rules h2 { font-size: 1rem; margin: 0 0 10px; }
.rule-list { display: flex; flex-wrap: wrap; gap: 8px; margin: 0; padding: 0; list-style: none; }
.rule-list li {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--line);
  background: #f8fafc;
  border-radius: 999px;
  padding: 6px 10px;
  font-size: .8rem;
}
.rule-list .count { font-weight: 800; }
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.panel-head h2 { margin: 0; }
.context-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
}
.context-card {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #f8fafc;
  padding: 13px 14px;
  min-width: 0;
}
.context-card.wide { grid-column: 1 / -1; }
.context-card h3 {
  margin: 0 0 8px;
  font-size: .78rem;
  letter-spacing: .06em;
  text-transform: uppercase;
  color: var(--muted);
}
.context-card p { margin: 6px 0; font-size: .84rem; }
.muted { color: var(--muted); }
.hierarchy {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}
.hierarchy li {
  display: flex;
  gap: 10px;
  justify-content: space-between;
  padding: 5px 0;
  border-bottom: 1px dashed var(--line);
  font-size: .8rem;
}
.hierarchy li:last-child { border-bottom: none; }
.context-table-wrap {
  max-height: 320px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--panel);
}
.context-table {
  width: 100%;
  border-collapse: collapse;
  font-size: .82rem;
}
.context-table th {
  text-align: left;
  padding: 8px 10px;
  background: #f8fafc;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: .7rem;
  letter-spacing: .06em;
  text-transform: uppercase;
  white-space: nowrap;
  position: sticky;
  top: 0;
}
.context-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #eef2f7;
  vertical-align: top;
  overflow-wrap: anywhere;
}
.context-table tr:last-child td { border-bottom: none; }
.badge.unpinned { background: var(--warning-soft); color: #92400e; }
.inventory-lists {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
  padding: 14px 18px 18px;
  border-top: 1px solid var(--line);
}
.inventory-lists h4 {
  margin: 0 0 6px;
  font-size: .76rem;
  letter-spacing: .05em;
  text-transform: uppercase;
  color: var(--muted);
}
.inventory-lists ul {
  margin: 0;
  padding-left: 18px;
  max-height: 220px;
  overflow: auto;
  font-size: .8rem;
}
.inventory-lists li { margin: 2px 0; overflow-wrap: anywhere; }
.role-lists { display: grid; gap: 8px; margin-top: 12px; }
.role-lists details { border-top: 1px solid var(--line); padding-top: 9px; }
.role-lists summary {
  cursor: pointer;
  color: var(--muted);
  font-size: .8rem;
  font-weight: 700;
  user-select: none;
}
.role-lists .chips { padding: 8px 0 0; max-height: 220px; overflow: auto; }
.p9-passed { border-top: 1px solid var(--line); padding-top: 10px; margin-top: 12px; }
.p9-passed summary {
  cursor: pointer;
  color: var(--muted);
  font-size: .8rem;
  font-weight: 700;
  user-select: none;
}
.bundle-files { margin: 8px 0 0; padding-left: 18px; columns: 2; font-size: .8rem; }
.bundle-files li { margin: 2px 0; overflow-wrap: anywhere; }
.stat.coverage { border-top: 4px solid var(--accent); }
.stat.p9 { border-top: 4px solid var(--ink); }

.module-card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: 0 4px 18px rgba(15,23,42,.05);
  margin-bottom: 18px;
  overflow: hidden;
}
.module-card[hidden] { display: none; }
.module-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 17px 18px 12px;
  border-bottom: 1px solid var(--line);
}
.module-head h2 { margin: 0; font-size: 1.12rem; letter-spacing: -.01em; overflow-wrap: anywhere; }
.module-path { color: var(--muted); font-size: .82rem; margin-top: 3px; overflow-wrap: anywhere; }
.badges { display: flex; gap: 7px; flex-wrap: wrap; justify-content: flex-end; }
.badge {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 5px 10px;
  font-size: .74rem;
  font-weight: 800;
  letter-spacing: .03em;
  text-transform: uppercase;
  white-space: nowrap;
}
.badge.fail { background: var(--error-soft); color: #991b1b; }
.badge.warn { background: var(--warning-soft); color: #92400e; }
.badge.review { background: var(--convention-soft); color: #155e75; }
.badge.pass { background: var(--pass-soft); color: #166534; }
.badge.skipped { background: var(--skipped-soft); color: #475569; }
.chips { display: flex; flex-wrap: wrap; gap: 7px; padding: 12px 18px; }
.chip {
  border: 1px solid var(--line);
  background: #f8fafc;
  border-radius: 999px;
  padding: 5px 9px;
  font-size: .76rem;
  color: #334155;
}
.chip.error { background: var(--error-soft); border-color: #fecaca; color: #991b1b; }
.chip.warning { background: var(--warning-soft); border-color: #fde68a; color: #92400e; }
.chip.convention { background: var(--convention-soft); border-color: #a5f3fc; color: #155e75; }
.chip.good { background: var(--pass-soft); border-color: #bbf7d0; color: #166534; }
.notes { margin: 0 18px 12px; padding: 10px 12px; border-radius: 10px; background: #f8fafc; border: 1px solid var(--line); }
.notes p { margin: 0 0 5px; color: #475569; font-size: .84rem; }
.notes p:last-child { margin-bottom: 0; }
.issue-table-wrap { overflow-x: auto; }
table.issues { width: 100%; border-collapse: collapse; font-size: .86rem; }
table.issues th {
  text-align: left;
  color: var(--muted);
  font-size: .72rem;
  text-transform: uppercase;
  letter-spacing: .06em;
  padding: 9px 12px;
  background: #f8fafc;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}
table.issues td { padding: 10px 12px; border-bottom: 1px solid #eef2f7; vertical-align: top; }
table.issues tr:last-child td { border-bottom: none; }
table.issues tr.error td:first-child { box-shadow: inset 4px 0 0 var(--error); }
table.issues tr.warning td:first-child { box-shadow: inset 4px 0 0 var(--warning); }
table.issues tr.convention td:first-child { box-shadow: inset 4px 0 0 var(--convention); }
table.issues tr.info td:first-child { box-shadow: inset 4px 0 0 var(--skipped); }
.sev { font-weight: 800; font-size: .72rem; text-transform: uppercase; letter-spacing: .04em; white-space: nowrap; }
.sev.error { color: var(--error); }
.sev.warning { color: var(--warning); }
.sev.convention { color: var(--convention); }
.sev.info { color: var(--skipped); }
.rule { color: #334155; font-size: .8rem; }
.location { font-size: .78rem; color: #334155; overflow-wrap: anywhere; }
.message { overflow-wrap: anywhere; }
.empty {
  margin: 0;
  padding: 18px;
  color: var(--pass);
  font-weight: 700;
  background: linear-gradient(90deg, var(--pass-soft), transparent);
}
.empty.skipped {
  color: var(--skipped);
  background: linear-gradient(90deg, var(--skipped-soft), transparent);
}
details.raw { border-top: 1px solid var(--line); }
details.raw summary {
  cursor: pointer;
  padding: 10px 18px;
  font-size: .8rem;
  font-weight: 700;
  color: var(--muted);
  user-select: none;
}
details.raw pre {
  margin: 0;
  padding: 14px 18px 18px;
  background: #0f172a;
  color: #e2e8f0;
  font-size: .76rem;
  line-height: 1.5;
  overflow-x: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.no-results {
  background: var(--panel);
  border: 1px dashed #cbd5e1;
  border-radius: 14px;
  padding: 24px;
  text-align: center;
  color: var(--muted);
}
footer { max-width: 1380px; margin: 0 auto; padding: 8px 24px 36px; color: var(--muted); font-size: .78rem; }
@media (max-width: 640px) {
  main { padding: 18px 14px; }
  .hero { padding: 24px 14px 22px; }
  .hero .generated { text-align: left; }
  .module-head { flex-direction: column; }
  .badges { justify-content: flex-start; }
  table.issues th:nth-child(2), table.issues td:nth-child(2) { display: none; }
}
"""


JS = r"""
(function () {
  const search = document.getElementById('search');
  const buttons = Array.from(document.querySelectorAll('[data-filter]'));
  const cards = Array.from(document.querySelectorAll('.module-card'));
  const noResults = document.getElementById('no-results');
  const visibleCount = document.getElementById('visible-count');
  let filter = 'all';

  function matchesFilter(card) {
    if (filter === 'all') return true;
    if (filter === 'errors') return Number(card.dataset.errors) > 0;
    if (filter === 'warnings') return Number(card.dataset.warnings) > 0;
    if (filter === 'conventions') return Number(card.dataset.conventions) > 0;
    if (filter === 'passing') return card.dataset.status === 'pass';
    if (filter === 'skipped') return card.dataset.status === 'skipped';
    return true;
  }

  function apply() {
    const query = (search.value || '').trim().toLowerCase();
    let visible = 0;
    cards.forEach(function (card) {
      const haystack = card.dataset.search || '';
      const show = (!query || haystack.indexOf(query) !== -1) && matchesFilter(card);
      card.hidden = !show;
      if (show) visible += 1;
    });
    if (visibleCount) visibleCount.textContent = String(visible);
    if (noResults) noResults.hidden = visible !== 0;
  }

  buttons.forEach(function (button) {
    button.addEventListener('click', function () {
      buttons.forEach(function (b) { b.classList.remove('active'); });
      button.classList.add('active');
      filter = button.dataset.filter || 'all';
      apply();
    });
  });
  if (search) search.addEventListener('input', apply);
  apply();
})();
"""


def issue_rows(issues: list[Issue]) -> str:
    if not issues:
        return ""
    order = {"error": 0, "warning": 1, "convention": 2, "info": 3}
    sorted_issues = sorted(
        issues,
        key=lambda item: (
            order.get(item.severity, 9),
            item.file or "",
            item.line or 0,
            item.column or 0,
            item.validator,
            item.rule,
            item.message,
        ),
    )
    rows = []
    for issue in sorted_issues:
        rule = issue.rule
        validator = issue.validator
        rule_text = f"{validator} / {rule}" if rule else validator
        location = issue.location()
        detail = issue.detail if issue.detail and issue.detail != issue.message else ""
        title = f' title="{esc(detail[:1000])}"' if detail else ""
        rows.append(
            f'<tr class="{esc(issue.severity)}"{title}>'
            f'<td><span class="sev {esc(issue.severity)}">{esc(issue.severity)}</span></td>'
            f'<td><span class="rule">{esc(rule_text)}</span></td>'
            f'<td><span class="location mono">{esc(location)}</span></td>'
            f'<td><span class="message">{esc(issue.message)}</span></td>'
            f'</tr>'
        )
    return "\n".join(rows)


def render_target_rspec(result: ValidationResult) -> str:
    if not result.rspec_ran and not result.rspec_issues:
        if result.rspec_skip_reason and result.rspec_skip_reason not in {
            "No spec/**/*_spec.rb files found.",
            "RSpec disabled by --unit-tests never.",
        }:
            return f'<div class="notes"><p>RSpec: {esc(result.rspec_skip_reason)}</p></div>'
        return ""
    summary = f"{result.rspec_tests} example(s), {result.rspec_failures} failure(s)"
    if result.rspec_skipped:
        summary += f", {result.rspec_skipped} skipped"
    issues_html = ""
    if result.rspec_issues:
        issues_html = (
            '<div class="issue-table-wrap"><table class="issues">'
            '<thead><tr><th>Severity</th><th>Validator / rule</th><th>Location</th><th>Message</th></tr></thead>'
            f'<tbody>{issue_rows(result.rspec_issues)}</tbody></table></div>'
        )
    raw_text = ANSI_RE.sub(
        "", result.rspec_stdout + ("\n" + result.rspec_stderr if result.rspec_stderr else "")
    ).strip()
    if len(raw_text) > 12000:
        raw_text = raw_text[:12000] + "\n\n[output truncated]"
    raw_html = f'<pre>{esc(raw_text)}</pre>' if raw_text else ""
    return (
        '<details class="raw rspec-details">'
        f'<summary>RSpec unit tests — {esc(summary)}</summary>'
        f'{issues_html}{raw_html}</details>'
    )


def render_module_card(result: ValidationResult) -> str:
    target = result.target
    status = result.status
    status_label = {
        "fail": "Errors",
        "warn": "Warnings",
        "review": "Conventions",
        "pass": "Pass",
        "skipped": "Skipped",
    }.get(status, status.title())

    kind_label = {
        "module": "Module",
        "control_repo": "Repository root",
        "root_module": "Repository root",
    }.get(target.kind, target.kind)
    chips = [
        f'<span class="chip">{esc(kind_label)}</span>',
        f'<span class="chip error">{result.errors} error(s)</span>',
        f'<span class="chip warning">{result.warnings} warning(s)</span>',
        f'<span class="chip convention">{result.conventions} convention(s)</span>',
        f'<span class="chip">{result.files_checked} file(s)</span>',
        f'<span class="chip">{result.tests_run - result.skipped} check(s)</span>',
    ]
    if result.manifest_coverage is not None:
        chips.append(
            f'<span class="chip">Manifests {result.manifest_checked}/'
            f'{result.manifest_total} ({result.manifest_coverage:.0f}%)</span>'
        )
    for key, label in (
        ("classes", "class(es)"),
        ("defined_types", "defined type(s)"),
        ("plans", "plan(s)"),
        ("tasks", "task(s)"),
        ("functions", "function(s)"),
        ("facts", "fact(s)"),
    ):
        count = len(result.inventory.get(key, []))
        if count:
            chips.append(f'<span class="chip">{count} {label}</span>')
    if result.rspec_ran:
        rspec_class = "error" if result.rspec_failures else "good"
        if result.rspec_tests:
            chips.append(
                f'<span class="chip {rspec_class}">RSpec {result.rspec_tests} example(s), '
                f'{result.rspec_failures} failure(s)</span>'
            )
        elif result.rspec_issues:
            chips.append('<span class="chip error">RSpec error(s)</span>')
        else:
            chips.append('<span class="chip">RSpec no examples</span>')
    elif result.rspec_issues:
        chips.append('<span class="chip error">RSpec error(s)</span>')
    elif result.rspec_skip_reason:
        chips.append('<span class="chip">RSpec skipped</span>')
    if result.puppet_version:
        chips.append(f'<span class="chip">Puppet {esc(result.puppet_version)}</span>')
    if result.ruby_version:
        chips.append(f'<span class="chip">Ruby {esc(result.ruby_version)}</span>')
    if target.pdk_compatible:
        chips.append('<span class="chip good">PDK compatible</span>')
    else:
        chips.append('<span class="chip">Not PDK compatible</span>')
    if result.initialized:
        chips.append('<span class="chip convention">Initialized for analysis</span>')
    if result.skipped_validation:
        chips.append('<span class="chip">Validation skipped</span>')

    note_html = ""
    if result.notes:
        note_html = '<div class="notes">' + "".join(
            f"<p>{esc(note)}</p>" for note in result.notes
        ) + "</div>"

    if result.skipped_validation:
        table = (
            '<p class="empty skipped">Validation skipped'
            + (f": {esc(result.skip_reason)}" if result.skip_reason else ".")
            + "</p>"
        )
    elif result.issues:
        table = f"""
        <div class="issue-table-wrap">
          <table class="issues">
            <thead><tr><th>Severity</th><th>Validator / rule</th><th>Location</th><th>Message</th></tr></thead>
            <tbody>
              {issue_rows(result.issues)}
            </tbody>
          </table>
        </div>
        """
    else:
        table = '<p class="empty">No validation issues found.</p>'

    inventory_html = render_target_inventory(result)
    rspec_html = render_target_rspec(result)

    raw = ""
    if result.stdout.strip() or result.stderr.strip():
        raw_text = ANSI_RE.sub(
            "", result.stdout + ("\n" + result.stderr if result.stderr else "")
        ).strip()
        truncated = len(raw_text) > 16000
        if truncated:
            raw_text = raw_text[:16000] + "\n\n[output truncated]"
        raw = (
            '<details class="raw"><summary>Raw PDK output</summary>'
            f'<pre>{esc(raw_text)}</pre></details>'
        )

    search_parts = [
        target.name,
        target.display_path,
        target.kind,
        result.status,
        " ".join(result.notes),
        " ".join(issue.search_text() for issue in result.issues),
        " ".join(
            " ".join(values) for values in result.inventory.values()
        ),
    ]
    search_text = " ".join(search_parts).lower().replace("\n", " ")

    return f"""
    <article class="module-card"
             data-status="{esc(status)}"
             data-errors="{result.errors}"
             data-warnings="{result.warnings}"
             data-conventions="{result.conventions}"
             data-search="{esc(search_text)}">
      <header class="module-head">
        <div>
          <h2>{esc(target.name)}</h2>
          <div class="module-path mono">{esc(target.display_path)}</div>
        </div>
        <div class="badges">
          <span class="badge {esc(status)}">{esc(status_label)}</span>
        </div>
      </header>
      <div class="chips">{''.join(chips)}</div>
      {note_html}
      {table}
      {inventory_html}
      {rspec_html}
      {raw}
    </article>
    """


def render_toolchain_section(status: dict) -> str:
    if not status:
        return ""
    state = status.get("status", "skipped")
    label = {
        "current": "Current", "missing": "Missing", "outdated": "Outdated",
        "skipped": "Skipped", "error": "Error",
    }.get(state, state)
    badge = {"current": "pass", "missing": "fail", "outdated": "warn",
             "skipped": "skipped", "error": "fail"}.get(state, "skipped")
    if state == "skipped" and not status.get("checked"):
        notes = "".join(f"<p>{esc(note)}</p>" for note in status.get("notes", []))
        return f"""
        <section class="top-rules">
          <div class="panel-head">
            <h2>Toolchain status</h2>
            <div class="badges"><span class="badge skipped">Skipped</span></div>
          </div>
          <div class="notes">{notes or '<p>Toolchain check was not run.</p>'}</div>
        </section>
        """

    rows = []
    for name, minimum in TOOLCHAIN_MINIMUMS.items():
        found = status.get("versions", {}).get(name)
        ok = bool(found) and version_tuple(found) >= version_tuple(minimum)
        row_badge = "pass" if ok else ("warn" if found else "fail")
        rows.append(
            "<tr>"
            f"<td><code>{esc(name)}</code></td>"
            f"<td>{esc(minimum)}</td>"
            f"<td>{esc(found or 'not installed')}</td>"
            f'<td><span class="badge {row_badge}">{"ok" if ok else "needs update" if found else "missing"}</span></td>'
            "</tr>"
        )
    notes = "".join(f"<p>{esc(note)}</p>" for note in status.get("notes", []))
    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>Toolchain status</h2>
        <div class="badges"><span class="badge {badge}">{esc(label)}</span></div>
      </div>
      <div class="context-table-wrap">
        <table class="context-table">
          <thead><tr><th>Tool</th><th>Minimum</th><th>Installed</th><th>Status</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table>
      </div>
      {f'<div class="notes">{notes}</div>' if notes else ''}
    </section>
    """


def render_p9_section(findings: list[P9Finding], summary: dict) -> str:
    counts = summary.get("counts", {})
    status = summary.get("status", "pass")
    actionable = [finding for finding in findings if finding.severity in {"error", "warning"}]
    informational = [finding for finding in findings if finding.severity == "info"]
    passed = [finding for finding in findings if finding.severity == "pass"]
    status_label = {"fail": "Action required", "warn": "Review", "pass": "Ready"}.get(status, status)

    chips = [
        f'<span class="chip error">{counts.get("error", 0)} error(s)</span>',
        f'<span class="chip warning">{counts.get("warning", 0)} warning(s)</span>',
        f'<span class="chip convention">{counts.get("info", 0)} info</span>',
        f'<span class="chip good">{counts.get("pass", 0)} passed check(s)</span>',
    ]

    if actionable:
        rows = []
        for finding in actionable:
            location = finding.file or ""
            if finding.line:
                location = f"{location}:{finding.line}"
            suggestion = (
                f'<br><span class="muted">{esc(finding.suggestion)}</span>'
                if finding.suggestion else ""
            )
            rows.append(
                f'<tr class="{esc(finding.severity)}">'
                f'<td><span class="sev {esc(finding.severity)}">{esc(finding.severity)}</span></td>'
                f'<td>{esc(finding.category)}</td>'
                f'<td><span class="rule">{esc(finding.check)}</span></td>'
                f'<td><span class="location mono">{esc(location)}</span></td>'
                f'<td><span class="message">{esc(finding.message)}{suggestion}</span></td>'
                f'</tr>'
            )
        table = (
            '<div class="context-table-wrap"><table class="issues">'
            '<thead><tr><th>Severity</th><th>Category</th><th>Check</th><th>Location</th><th>Finding</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
        )
    else:
        table = '<p class="empty">No Puppet 9 readiness errors or warnings.</p>'

    info_html = ""
    if informational:
        info_rows = []
        for finding in informational:
            location = finding.file or ""
            if finding.line:
                location = f"{location}:{finding.line}"
            suggestion = (
                f'<br><span class="muted">{esc(finding.suggestion)}</span>'
                if finding.suggestion else ""
            )
            info_rows.append(
                f'<tr class="info"><td><span class="sev info">info</span></td>'
                f'<td>{esc(finding.category)}</td>'
                f'<td><span class="rule">{esc(finding.check)}</span></td>'
                f'<td><span class="location mono">{esc(location)}</span></td>'
                f'<td><span class="message">{esc(finding.message)}{suggestion}</span></td></tr>'
            )
        info_html = (
            '<details class="p9-passed"><summary>Informational findings (' + str(len(informational)) + ')</summary>'
            '<div class="context-table-wrap"><table class="issues">'
            '<thead><tr><th>Severity</th><th>Category</th><th>Check</th><th>Location</th><th>Finding</th></tr></thead>'
            f'<tbody>{"".join(info_rows)}</tbody></table></div></details>'
        )

    passed_html = ""
    if passed:
        passed_rows = []
        for finding in passed:
            location = finding.file or ""
            if finding.line:
                location = f"{location}:{finding.line}"
            passed_rows.append(
                f'<tr><td>{esc(finding.category)}</td><td>{esc(finding.check)}</td>'
                f'<td><span class="location mono">{esc(location)}</span></td>'
                f'<td>{esc(finding.message)}</td></tr>'
            )
        passed_html = (
            '<details class="p9-passed"><summary>Passed checks (' + str(len(passed)) + ')</summary>'
            '<div class="context-table-wrap"><table class="issues">'
            '<thead><tr><th>Category</th><th>Check</th><th>Location</th><th>Result</th></tr></thead>'
            f'<tbody>{"".join(passed_rows)}</tbody></table></div></details>'
        )

    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>Puppet 9 readiness</h2>
        <div class="badges"><span class="badge {esc(status)}">{esc(status_label)}</span></div>
      </div>
      <div class="chips">{''.join(chips)}</div>
      {table}
      {info_html}
      {passed_html}
    </section>
    """


def render_linter_section(summary: dict) -> str:
    if not summary:
        return ""
    cards = []
    for validator, label in (("puppet-lint", "puppet-lint"), ("rubocop", "RuboCop")):
        data = summary.get(validator, {})
        total = data.get("total", 0)
        top_rules = data.get("top_rules", [])
        rule_items = "".join(
            f'<li><span class="sev {esc(item["severity"])}">{esc(item["severity"])}</span>'
            f'<span>{esc(item["rule"])}</span><span class="count">{item["count"]}</span></li>'
            for item in top_rules
        )
        rules_html = f'<ul class="rule-list">{rule_items}</ul>' if rule_items else '<p class="muted">No findings.</p>'
        cards.append(f"""
        <div class="context-card">
          <h3>{esc(label)}</h3>
          <div class="chips">
            <span class="chip">{total} finding(s)</span>
            <span class="chip error">{data.get('errors', 0)} errors</span>
            <span class="chip warning">{data.get('warnings', 0)} warnings</span>
            <span class="chip convention">{data.get('conventions', 0)} conventions</span>
          </div>
          {rules_html}
        </div>
        """)
    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>Linter results</h2>
        <div class="chips"><span class="chip">PDK validators</span></div>
      </div>
      <div class="context-grid">{''.join(cards)}</div>
    </section>
    """


def render_rspec_section(summary: dict) -> str:
    if not summary:
        return ""
    status = summary.get("status", "skipped")
    status_label = {
        "fail": "Failures", "pass": "Pass", "empty": "No examples", "skipped": "Not run"
    }.get(status, status)
    status_class = {
        "fail": "fail", "pass": "pass", "empty": "review", "skipped": "skipped"
    }.get(status, status)
    rows = []
    for target in summary.get("targets", []):
        target_status = target.get("status", "not-run")
        badge = {
            "fail": "fail", "pass": "pass", "skipped": "skipped", "empty": "review", "not-run": "skipped"
        }.get(target_status, "skipped")
        target_status_label = {
            "fail": "fail", "pass": "pass", "skipped": "skipped",
            "empty": "no examples", "not-run": "not run",
        }.get(target_status, target_status)
        reason = target.get("skip_reason") or ""
        rows.append(
            '<tr>'
            f'<td><code>{esc(target.get("path", ""))}</code></td>'
            f'<td><span class="badge {badge}">{esc(target_status_label)}</span></td>'
            f'<td>{target.get("tests", 0)}</td>'
            f'<td>{target.get("failures", 0)}</td>'
            f'<td>{target.get("skipped", 0)}</td>'
            f'<td>{target.get("duration_seconds", 0):.1f}s</td>'
            f'<td>{esc(reason)}</td>'
            '</tr>'
        )
    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>RSpec unit tests</h2>
        <div class="badges"><span class="badge {esc(status_class)}">{esc(status_label)}</span></div>
      </div>
      <div class="chips">
        <span class="chip">{summary.get('targets_with_tests', 0)} target(s) run</span>
        <span class="chip">{summary.get('tests', 0)} example(s)</span>
        <span class="chip error">{summary.get('failures', 0)} failure(s)</span>
        <span class="chip">{summary.get('skipped', 0)} skipped</span>
      </div>
      <div class="context-table-wrap">
        <table class="context-table">
          <thead><tr><th>Target</th><th>Status</th><th>Examples</th><th>Failures</th><th>Skipped</th><th>Time</th><th>Note</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table>
      </div>
    </section>
    """


def render_tooling_section(info: dict) -> str:
    directory = info.get("directory")
    if not directory:
        return ""
    versions = info.get("versions", {})
    version_chips = "".join(
        f'<span class="chip mono">{esc(name)} {esc(version)}</span>'
        for name, version in versions.items()
    )
    files = info.get("files", [])
    file_items = "".join(f"<li><code>{esc(name)}</code></li>" for name in files)
    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>P9 tooling bundle</h2>
        <div class="chips"><span class="chip">{len(files)} file(s)</span></div>
      </div>
      <p class="muted">Generated at <code>{esc(directory)}</code></p>
      <div class="chips">{version_chips}</div>
      <details class="p9-passed"><summary>Bundle files</summary>
        <ul class="bundle-files">{file_items}</ul>
      </details>
    </section>
    """


def render_repo_context(context: RepoContext) -> str:
    if (
        not context.is_control_repo
        and not context.puppetfile_modules
        and not context.hiera_path
        and not context.modulepath
    ):
        return ""

    unpinned = sum(1 for module in context.puppetfile_modules if module.unpinned)
    context_chips = [
        '<span class="chip good">Control repo</span>' if context.is_control_repo
        else '<span class="chip">Module repository</span>',
        f'<span class="chip">{context.discovered_modules} module(s)</span>',
    ]
    if unpinned:
        context_chips.append(f'<span class="chip warning">{unpinned} unpinned Puppetfile module(s)</span>')

    modulepath = "".join(
        f'<span class="chip mono">{esc(item)}</span>' for item in context.modulepath
    ) or '<span class="muted">not configured</span>'

    env_bits = []
    if context.manifest:
        env_bits.append(f'<p>Manifest: <code>{esc(context.manifest)}</code></p>')
    else:
        env_bits.append('<p>Manifest: <code>manifests/</code> <span class="muted">(default)</span></p>')
    if context.config_version:
        env_bits.append(f'<p>config_version: <code>{esc(context.config_version)}</code></p>')
    if context.data_dir:
        env_bits.append(f'<p>Hiera data: <code>{esc(context.data_dir)}</code></p>')

    if context.hiera_path:
        hierarchy = []
        for item in context.hiera_hierarchy:
            hierarchy.append(
                '<li><span>{}</span><code>{}</code></li>'.format(
                    esc(item.get("name") or "—"), esc(item.get("path") or "")
                )
            )
        hierarchy_html = (
            '<ul class="hierarchy">' + "".join(hierarchy) + "</ul>"
            if hierarchy else '<p class="muted">No hierarchy entries found.</p>'
        )
        hiera_meta = [f'<code>{esc(context.hiera_path)}</code>']
        if context.hiera_version:
            hiera_meta.append(f"version {esc(context.hiera_version)}")
        if context.hiera_datadir:
            hiera_meta.append(f"datadir <code>{esc(context.hiera_datadir)}</code>")
        hiera_html = (
            f'<p>{" · ".join(hiera_meta)}</p>{hierarchy_html}'
        )
    else:
        hiera_html = '<p class="muted">No hiera.yaml found.</p>'

    if context.puppetfile_modules:
        rows = []
        for module in context.puppetfile_modules:
            state = (
                '<span class="badge unpinned">unpinned</span>'
                if module.unpinned else '<span class="badge pass">pinned</span>'
            )
            rows.append(
                '<tr>'
                f'<td><code>{esc(module.name)}</code></td>'
                f'<td>{esc(module.version or "—")}</td>'
                f'<td>{esc(module.source)}</td>'
                f'<td>{state}</td>'
                f'<td>{esc(module.line or "")}</td>'
                '</tr>'
            )
        puppetfile_html = (
            '<div class="context-table-wrap"><table class="context-table">'
            '<thead><tr><th>Module</th><th>Version</th><th>Source</th><th>State</th><th>Line</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
        )
    else:
        puppetfile_html = '<p class="muted">No Puppetfile modules declared.</p>'

    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>Repository context</h2>
        <div class="chips">{''.join(context_chips)}</div>
      </div>
      <div class="context-grid">
        <div class="context-card">
          <h3>Modulepath</h3>
          <div class="chips">{modulepath}</div>
          {''.join(env_bits)}
        </div>
        <div class="context-card">
          <h3>Hiera</h3>
          {hiera_html}
        </div>
        <div class="context-card wide">
          <h3>Puppetfile</h3>
          <p class="muted">{len(context.puppetfile_modules)} module(s) declared · {unpinned} unpinned</p>
          {puppetfile_html}
        </div>
      </div>
    </section>
    """


def render_inventory_section(summary: dict, results: list[ValidationResult]) -> str:
    totals = summary.get("totals", {}) if isinstance(summary, dict) else {}
    roles = summary.get("roles", []) if isinstance(summary, dict) else []
    profiles = summary.get("profiles", []) if isinstance(summary, dict) else []
    if not any(totals.get(key, 0) for key in totals) and not roles and not profiles:
        return ""

    labels = (
        ("classes", "classes"),
        ("defined_types", "defined types"),
        ("plans", "plans"),
        ("tasks", "tasks"),
        ("functions", "functions"),
        ("facts", "facts"),
    )
    chips = []
    for key, label in labels:
        count = int(totals.get(key, 0))
        if count:
            chips.append(f'<span class="chip">{count} {label}</span>')
    if roles:
        chips.append(f'<span class="chip good">{len(roles)} role(s)</span>')
    if profiles:
        chips.append(f'<span class="chip convention">{len(profiles)} profile(s)</span>')

    rows = []
    for result in results:
        inventory = result.inventory
        coverage = (
            f"{result.manifest_checked}/{result.manifest_total} "
            f"({result.manifest_coverage:.0f}%)"
            if result.manifest_coverage is not None else "—"
        )
        rows.append(
            '<tr>'
            f'<td><code>{esc(result.target.display_path)}</code></td>'
            f'<td>{len(inventory.get("classes", []))}</td>'
            f'<td>{len(inventory.get("defined_types", []))}</td>'
            f'<td>{len(inventory.get("plans", []))}</td>'
            f'<td>{len(inventory.get("tasks", []))}</td>'
            f'<td>{len(inventory.get("functions", []))}</td>'
            f'<td>{esc(coverage)}</td>'
            '</tr>'
        )

    role_html = ""
    if roles or profiles:
        blocks = []
        if roles:
            blocks.append(
                '<details><summary>Roles (' + str(len(roles)) + ')</summary>'
                '<div class="chips">'
                + "".join(f'<span class="chip good mono">{esc(role)}</span>' for role in roles)
                + '</div></details>'
            )
        if profiles:
            blocks.append(
                '<details><summary>Profiles (' + str(len(profiles)) + ')</summary>'
                '<div class="chips">'
                + "".join(f'<span class="chip convention mono">{esc(profile)}</span>' for profile in profiles)
                + '</div></details>'
            )
        role_html = '<div class="role-lists">' + "".join(blocks) + '</div>'

    return f"""
    <section class="top-rules">
      <div class="panel-head">
        <h2>Puppet inventory</h2>
        <div class="chips">{''.join(chips)}</div>
      </div>
      <div class="context-table-wrap">
        <table class="context-table">
          <thead><tr><th>Target</th><th>Classes</th><th>Defined types</th><th>Plans</th><th>Tasks</th><th>Functions</th><th>Manifest coverage</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table>
      </div>
      {role_html}
    </section>
    """


def render_target_inventory(result: ValidationResult) -> str:
    inventory = result.inventory
    labels = (
        ("classes", "Classes"),
        ("defined_types", "Defined types"),
        ("plans", "Plans"),
        ("tasks", "Tasks"),
        ("functions", "Functions"),
        ("facts", "Facts"),
    )
    groups = []
    for key, label in labels:
        values = inventory.get(key, [])
        if not values:
            continue
        items = "".join(f'<li><code>{esc(value)}</code></li>' for value in values)
        groups.append(f'<div><h4>{label} ({len(values)})</h4><ul>{items}</ul></div>')
    if not groups:
        return ""
    return (
        '<details class="raw inventory-details"><summary>Puppet inventory</summary>'
        f'<div class="inventory-lists">{"".join(groups)}</div></details>'
    )


def md_cell(value: object) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(md_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_markdown_summary(
    repo: Path,
    results: list[ValidationResult],
    pdk_version: str,
    context: RepoContext,
    inventory_summary: dict,
    p9_findings: list[P9Finding],
    p9_summary: dict,
    toolchain_status: dict,
    lint_summary: dict,
    rspec_summary: dict,
    tooling_info: dict,
    args: argparse.Namespace,
    elapsed: float,
    detailed: bool = True,
) -> str:
    generated = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    total_errors = sum(result.errors for result in results)
    total_warnings = sum(result.warnings for result in results)
    total_conventions = sum(result.conventions for result in results)
    total_manifests = sum(result.manifest_total for result in results)
    checked_manifests = sum(result.manifest_checked for result in results)
    coverage = (
        f"{checked_manifests}/{total_manifests} ({checked_manifests / total_manifests * 100:.0f}%)"
        if total_manifests else "n/a"
    )
    p9_counts = p9_summary.get("counts", {})
    p9_status = p9_summary.get("status", "pass")
    lint_puppet = lint_summary.get("puppet-lint", {})
    lint_rubocop = lint_summary.get("rubocop", {})
    rspec_status = rspec_summary.get("status", "skipped")
    rspec_label = {
        "pass": "PASS", "fail": "FAIL", "empty": "NO EXAMPLES", "skipped": "SKIPPED"
    }.get(rspec_status, rspec_status.upper())

    lines: list[str] = []
    lines.append("# PDK Looper — Puppet 8 to Puppet 9 report")
    lines.append("")
    lines.append(f"- **Repository:** `{repo}`")
    lines.append(f"- **Generated:** {generated}")
    lines.append(f"- **PDK:** {pdk_version}")
    lines.append(f"- **Runtime:** {elapsed:.1f}s")
    lines.append(f"- **Targets:** {len(results)}")
    lines.append(f"- **Puppet 9 readiness:** **{p9_status.upper()}** "
                 f"({p9_counts.get('error', 0)} errors, {p9_counts.get('warning', 0)} warnings, "
                 f"{p9_counts.get('info', 0)} info, {p9_counts.get('pass', 0)} passed)")
    lines.append("")

    lines.append("## Executive summary")
    lines.append("")
    lines.append(md_table(
        ["Area", "Result"],
        [
            ["PDK validation", f"{total_errors} errors, {total_warnings} warnings, {total_conventions} conventions"],
            ["Files checked", sum(result.files_checked for result in results)],
            ["Manifest coverage", coverage],
            ["Puppet 9 readiness", p9_status.upper()],
            ["P9 toolchain", str(toolchain_status.get("status", "unknown")).upper()],
            ["puppet-lint", f"{lint_puppet.get('errors', 0)} errors, {lint_puppet.get('warnings', 0)} warnings"],
            ["RuboCop", f"{lint_rubocop.get('errors', 0)} errors, {lint_rubocop.get('conventions', 0)} conventions"],
            ["RSpec unit tests", rspec_label],
        ],
    ))
    lines.append("")

    rule_counter: Counter[tuple[str, str, str]] = Counter()
    for result in results:
        for issue in result.issues:
            if issue.severity in {"error", "warning", "convention"}:
                rule_counter[(issue.severity, issue.validator, issue.rule or "general")] += 1
    lines.append("## Most common issue types")
    lines.append("")
    if rule_counter:
        rows = []
        for (severity, validator, rule), count in rule_counter.most_common(15):
            label = f"{validator} / {rule}" if rule != "general" else validator
            rows.append([severity, label, count])
        lines.append(md_table(["Severity", "Validator / rule", "Count"], rows))
    else:
        lines.append("No PDK validation issues.")
    lines.append("")

    lines.append("## Puppet 9 readiness findings")
    lines.append("")
    actionable = [finding for finding in p9_findings if finding.severity in {"error", "warning"}]
    informational = [finding for finding in p9_findings if finding.severity == "info"]
    if actionable:
        rows = []
        for finding in actionable:
            location = finding.file or ""
            if finding.line:
                location = f"{location}:{finding.line}"
            rows.append([
                finding.severity, finding.category, finding.check,
                location, finding.message, finding.suggestion,
            ])
        lines.append(md_table(
            ["Severity", "Category", "Check", "Location", "Finding", "Suggested action"],
            rows,
        ))
    else:
        lines.append("No Puppet 9 readiness errors or warnings.")
    lines.append("")
    if informational:
        info_rows = []
        for finding in informational:
            location = finding.file or ""
            if finding.line:
                location = f"{location}:{finding.line}"
            info_rows.append([
                finding.category, finding.check, location, finding.message, finding.suggestion,
            ])
        lines.append("### Informational findings")
        lines.append("")
        lines.append(md_table(
            ["Category", "Check", "Location", "Finding", "Suggested action"],
            info_rows,
        ))
        lines.append("")
    if p9_counts.get("pass"):
        lines.append(f"Passed checks: {p9_counts.get('pass')}.")
        lines.append("")

    lines.append("## Target summary")
    lines.append("")
    target_rows = []
    for result in results:
        target_rows.append([
            result.target.display_path,
            result.target.kind,
            result.status,
            result.errors,
            result.warnings,
            result.conventions,
            f"{result.manifest_checked}/{result.manifest_total}" if result.manifest_total else "n/a",
            {
                "pass": "pass", "fail": "fail", "skipped": "skipped",
                "empty": "no examples", "not-run": "not run",
            }.get(result.rspec_status, result.rspec_status),
        ])
    lines.append(md_table(
        ["Target", "Kind", "PDK status", "Errors", "Warnings", "Conventions", "Manifests", "RSpec"],
        target_rows,
    ))
    lines.append("")

    if detailed:
        lines.append("## Detailed target findings")
        lines.append("")
        for result in results:
            target = result.target
            rspec_label = {
                "pass": "pass", "fail": "fail", "skipped": "skipped",
                "empty": "no examples", "not-run": "not run",
            }.get(result.rspec_status, result.rspec_status)
            lines.append(f"### {target.name} — `{target.display_path}` ({result.status})")
            lines.append("")
            lines.append(
                f"- **PDK:** {result.errors} error(s), {result.warnings} warning(s), "
                f"{result.conventions} convention(s)"
            )
            lines.append(
                f"- **Manifests checked:** {result.manifest_checked}/{result.manifest_total}"
            )
            lines.append(f"- **PDK compatible:** {'yes' if target.pdk_compatible else 'no'}")
            if result.initialized:
                lines.append(f"- **Initialized for analysis:** {result.init_reason or 'yes'}")
            if result.puppet_version or result.ruby_version:
                lines.append(
                    f"- **Runtime:** Puppet {result.puppet_version or 'unknown'}, "
                    f"Ruby {result.ruby_version or 'unknown'}"
                )
            lines.append(f"- **RSpec:** {rspec_label}")
            if result.rspec_skip_reason:
                lines.append(f"- **RSpec note:** {result.rspec_skip_reason}")
            if result.initialized:
                lines.append("- The source repository was not modified; initialization was temporary.")
            for note in result.notes:
                lines.append(f"- {note}")
            lines.append("")

            if result.issues:
                rows = []
                for issue in result.issues:
                    rule = f"{issue.validator} / {issue.rule}" if issue.rule else issue.validator
                    rows.append([
                        issue.severity,
                        rule,
                        issue.location(),
                        issue.message,
                    ])
                lines.append(md_table(
                    ["Severity", "Validator / rule", "Location", "Message"],
                    rows,
                ))
            else:
                lines.append("No PDK validation issues.")
            lines.append("")
            if result.rspec_issues:
                lines.append("**RSpec findings**")
                lines.append("")
                rows = []
                for issue in result.rspec_issues:
                    rows.append([
                        issue.severity,
                        issue.rule or "example",
                        issue.location(),
                        issue.message,
                    ])
                lines.append(md_table(
                    ["Severity", "Rule", "Location", "Message"],
                    rows,
                ))
                lines.append("")
            lines.append("---")
            lines.append("")

    lines.append("## Repository context")
    lines.append("")
    lines.append(f"- **Control repo:** {'yes' if context.is_control_repo else 'no'}")
    lines.append(f"- **Modulepath:** {', '.join(context.modulepath) if context.modulepath else 'not configured'}")
    lines.append(f"- **Manifest:** {context.manifest or 'manifests/ (default)'}")
    if context.config_version:
        lines.append(f"- **config_version:** `{context.config_version}`")
    if context.hiera_path:
        lines.append(f"- **Hiera:** `{context.hiera_path}` (version {context.hiera_version or 'unknown'}, "
                     f"datadir {context.hiera_datadir or 'unknown'})")
        for entry in context.hiera_hierarchy:
            lines.append(f"  - {entry.get('name') or '(unnamed)'}: `{entry.get('path', '')}`")
    else:
        lines.append("- **Hiera:** no hiera.yaml found")
    if context.data_dir:
        lines.append(f"- **Hiera data directory:** `{context.data_dir}`")
    if context.puppetfile_modules:
        unpinned = sum(1 for module in context.puppetfile_modules if module.unpinned)
        lines.append(f"- **Puppetfile:** {len(context.puppetfile_modules)} module(s), {unpinned} unpinned")
        pf_rows = [
            [module.name, module.version or "-", module.source, "unpinned" if module.unpinned else "pinned", module.line or ""]
            for module in context.puppetfile_modules
        ]
        lines.append("")
        lines.append(md_table(["Module", "Version", "Source", "State", "Line"], pf_rows))
    else:
        lines.append("- **Puppetfile:** no modules declared")
    lines.append("")

    lines.append("## Puppet inventory")
    lines.append("")
    totals = inventory_summary.get("totals", {})
    lines.append(md_table(
        ["Classes", "Defined types", "Plans", "Tasks", "Functions", "Facts"],
        [[totals.get("classes", 0), totals.get("defined_types", 0), totals.get("plans", 0),
          totals.get("tasks", 0), totals.get("functions", 0), totals.get("facts", 0)]],
    ))
    roles = inventory_summary.get("roles", [])
    profiles = inventory_summary.get("profiles", [])
    if roles:
        lines.append("")
        lines.append(f"- **Roles ({len(roles)}):** " + ", ".join(f"`{role}`" for role in roles))
    if profiles:
        lines.append(f"- **Profiles ({len(profiles)}):** " + ", ".join(f"`{profile}`" for profile in profiles))
    lines.append("")

    lines.append("## Linter results")
    lines.append("")
    lines.append(md_table(
        ["Linter", "Errors", "Warnings", "Conventions", "Top rules"],
        [
            ["puppet-lint", lint_puppet.get("errors", 0), lint_puppet.get("warnings", 0),
             lint_puppet.get("conventions", 0),
             ", ".join(f"{item['rule']} ({item['count']})" for item in lint_puppet.get("top_rules", []))],
            ["rubocop", lint_rubocop.get("errors", 0), lint_rubocop.get("warnings", 0),
             lint_rubocop.get("conventions", 0),
             ", ".join(f"{item['rule']} ({item['count']})" for item in lint_rubocop.get("top_rules", []))],
        ],
    ))
    lines.append("")

    lines.append("## RSpec unit tests")
    lines.append("")
    lines.append(f"- **Status:** {rspec_label}")
    lines.append(f"- **Examples:** {rspec_summary.get('tests', 0)}")
    lines.append(f"- **Failures:** {rspec_summary.get('failures', 0)}")
    lines.append(f"- **Targets run:** {rspec_summary.get('targets_with_tests', 0)}")
    lines.append("")
    rspec_target_labels = {
        "fail": "fail", "pass": "pass", "skipped": "skipped",
        "empty": "no examples", "not-run": "not run",
    }
    rspec_rows = [
        [target.get("path"), rspec_target_labels.get(target.get("status"), target.get("status")),
         target.get("tests", 0), target.get("failures", 0), target.get("skipped", 0),
         target.get("skip_reason") or ""]
        for target in rspec_summary.get("targets", [])
    ]
    if rspec_rows:
        lines.append(md_table(["Target", "Status", "Examples", "Failures", "Skipped", "Note"], rspec_rows))
    lines.append("")

    lines.append("## Toolchain status")
    lines.append("")
    if not toolchain_status.get("checked"):
        lines.append(f"Toolchain check: {toolchain_status.get('status', 'not run')}.")
        for note in toolchain_status.get("notes", []):
            lines.append(f"- {note}")
        lines.append("")
    else:
        toolchain_rows = []
        for name, minimum in TOOLCHAIN_MINIMUMS.items():
            found = toolchain_status.get("versions", {}).get(name)
            if found and version_tuple(found) >= version_tuple(minimum):
                state = "ok"
            elif found:
                state = "needs update"
            else:
                state = "missing"
            toolchain_rows.append([name, minimum, found or "not installed", state])
        lines.append(md_table(["Tool", "Minimum", "Installed", "Status"], toolchain_rows))
        for note in toolchain_status.get("notes", []):
            lines.append(f"- {note}")
        lines.append("")

    lines.append("## P9 tooling bundle")
    lines.append("")
    if tooling_info.get("directory"):
        lines.append(f"- **Directory:** `{tooling_info['directory']}`")
        versions = tooling_info.get("versions", {})
        lines.append("- **Versions:** " + ", ".join(f"{key} {value}" for key, value in versions.items()))
        lines.append("- **Files:** " + ", ".join(f"`{name}`" for name in tooling_info.get("files", [])))
    else:
        lines.append("No tooling bundle generated.")
    lines.append("")

    lines.append("## Recommended next steps")
    lines.append("")
    if p9_counts.get("error"):
        lines.append("- Resolve the Puppet 9 readiness **errors** above before upgrading production.")
    if p9_counts.get("warning"):
        lines.append("- Review the Puppet 9 readiness **warnings** and complete the code/tooling updates.")
    if rspec_status == "fail":
        lines.append("- Fix the failing RSpec unit tests before the upgrade.")
    elif args.unit_tests != "never" and rspec_status in {"skipped", "not-run", "empty"}:
        lines.append("- Add or run RSpec unit tests using the P9 tooling bundle.")
    if total_manifests and checked_manifests < total_manifests:
        lines.append("- Review the manifest coverage gap and PDK ignore/exclusion rules.")
    lines.append("- Run the full PE upgrade in a staging environment and take a verified backup before production.")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"Generated by {APP_NAME}.")
    return "\n".join(lines) + "\n"


def render_html(
    repo: Path,
    results: list[ValidationResult],
    pdk_version: str,
    context: RepoContext,
    inventory_summary: dict,
    p9_findings: list[P9Finding],
    p9_summary: dict,
    toolchain_status: dict,
    lint_summary: dict,
    rspec_summary: dict,
    tooling_info: dict,
    args: argparse.Namespace,
    elapsed: float,
) -> str:
    total_errors = sum(result.errors for result in results)
    total_warnings = sum(result.warnings for result in results)
    total_conventions = sum(result.conventions for result in results)
    total_files = sum(result.files_checked for result in results)
    total_manifests = sum(result.manifest_total for result in results)
    total_manifest_checked = sum(result.manifest_checked for result in results)
    coverage_pct = (
        (total_manifest_checked / total_manifests) * 100.0
        if total_manifests else None
    )
    coverage_display = f"{coverage_pct:.0f}%" if coverage_pct is not None else "n/a"
    fail_count = sum(1 for result in results if result.status == "fail")
    warn_count = sum(1 for result in results if result.status == "warn")
    review_count = sum(1 for result in results if result.status == "review")
    pass_count = sum(1 for result in results if result.status == "pass")
    skipped_count = sum(1 for result in results if result.status == "skipped")

    rule_counter: Counter[tuple[str, str, str]] = Counter()
    for result in results:
        for issue in result.issues:
            if issue.severity in {"error", "warning", "convention"}:
                rule_counter[(issue.severity, issue.validator, issue.rule or "general")] += 1

    top_rules_html = ""
    if rule_counter:
        items = []
        for (severity, validator, rule), count in rule_counter.most_common(12):
            label = f"{validator} / {rule}" if rule != "general" else validator
            items.append(
                f'<li><span class="sev {esc(severity)}">{esc(severity)}</span>'
                f'<span>{esc(label)}</span><span class="count">{count}</span></li>'
            )
        top_rules_html = f"""
        <section class="top-rules">
          <h2>Most common issue types</h2>
          <ul class="rule-list">{''.join(items)}</ul>
        </section>
        """

    module_cards = "\n".join(render_module_card(result) for result in results)
    context_html = render_repo_context(context)
    inventory_html = render_inventory_section(inventory_summary, results)
    p9_html = render_p9_section(p9_findings, p9_summary)
    toolchain_html = render_toolchain_section(toolchain_status)
    linter_html = render_linter_section(lint_summary)
    rspec_html = render_rspec_section(rspec_summary)
    tooling_html = render_tooling_section(tooling_info)
    p9_counts = p9_summary.get("counts", {})
    p9_label = {"fail": "Fail", "warn": "Review", "pass": "Ready"}.get(
        p9_summary.get("status", "pass"), p9_summary.get("status", "pass")
    )
    generated = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    repo_display = str(repo)
    init_label = {
        "synthesize": "synthesize metadata in temporary copy",
        "convert": "pdk convert in temporary copy",
        "none": "do not initialize",
    }.get(args.init_mode, args.init_mode)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PDK Looper Report — {esc(repo.name)}</title>
<style>{CSS}</style>
</head>
<body>
<header class="hero">
  <div class="hero-inner">
    <div>
      <h1>PDK Looper Report</h1>
      <p class="subtitle">Static analysis of Puppet modules and control-repo code.</p>
      <div class="repo mono">{esc(repo_display)}</div>
    </div>
    <div class="generated">
      Generated {esc(generated)}<br>
      PDK {esc(pdk_version)} · init mode: {esc(init_label)}<br>
      Runtime {elapsed:.1f}s · jobs {args.jobs}
    </div>
  </div>
</header>
<main>
  <section class="summary-grid">
    <div class="stat modules"><div class="label">Targets</div><div class="value">{len(results)}</div><div class="hint">{fail_count} failing · {warn_count} warnings · {review_count} review · {pass_count} clean · {skipped_count} skipped</div></div>
    <div class="stat errors"><div class="label">Errors</div><div class="value">{total_errors}</div><div class="hint">must-fix validation failures</div></div>
    <div class="stat warnings"><div class="label">Warnings</div><div class="value">{total_warnings}</div><div class="hint">likely issues to review</div></div>
    <div class="stat conventions"><div class="label">Conventions</div><div class="value">{total_conventions}</div><div class="hint">style / convention findings</div></div>
    <div class="stat files"><div class="label">Files checked</div><div class="value">{total_files}</div><div class="hint">files reported by PDK across targets</div></div>
    <div class="stat coverage"><div class="label">Manifest coverage</div><div class="value">{coverage_display}</div><div class="hint">{total_manifest_checked}/{total_manifests} .pp manifest(s) checked</div></div>
    <div class="stat p9"><div class="label">P9 readiness</div><div class="value">{p9_label}</div><div class="hint">{p9_counts.get("error", 0)} errors · {p9_counts.get("warning", 0)} warnings</div></div>
  </section>

  <section class="toolbar">
    <div class="search-wrap">
      <input id="search" type="search" aria-label="Search modules" placeholder="Search module, path, file, rule or message…" autocomplete="off">
    </div>
    <div class="filters">
      <button type="button" data-filter="all" class="active">All</button>
      <button type="button" data-filter="errors">Errors</button>
      <button type="button" data-filter="warnings">Warnings</button>
      <button type="button" data-filter="conventions">Conventions</button>
      <button type="button" data-filter="passing">Passing</button>
      <button type="button" data-filter="skipped">Skipped</button>
      <span class="visible-count"><span id="visible-count">{len(results)}</span> shown</span>
    </div>
  </section>

  {top_rules_html}
  {p9_html}
  {toolchain_html}
  {linter_html}
  {rspec_html}
  {context_html}
  {inventory_html}

  <section id="modules">
    {module_cards}
  </section>
  {tooling_html}
  <div id="no-results" class="no-results" hidden>No targets match the current search/filter.</div>
</main>
<footer>
  Generated by {APP_NAME} · {esc(str(len(results)))} target(s) · {total_errors} error(s), {total_warnings} warning(s), {total_conventions} convention(s) · source repository was not modified.
</footer>
<script>{JS}</script>
</body>
</html>
"""
