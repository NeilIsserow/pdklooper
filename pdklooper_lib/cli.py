"""Command-line interface for pdklooper."""

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import datetime as dt
import fnmatch
import json
import threading
import time
from pathlib import Path

from .base import (
    APP_NAME,
    DEFAULT_INIT_MODE,
    DEFAULT_REPORT,
    DEFAULT_TIMEOUT,
    ValidationResult,
    log,
)
from .repo import aggregate_inventory, collect_repo_context, discover_targets
from .pdk import (
    get_pdk_default_versions,
    internal_error_result,
    pdk_environment,
    resolve_pdk_binary,
    run_process,
)
from .tooling import P9_TOOLCHAIN_VERSIONS, ensure_toolchain, write_tooling_bundle
from .validation import validate_target
from .p9 import build_rspec_summary, collect_p9_findings, linter_summary
from .report import render_html, render_markdown_summary

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description="Validate Puppet code with PDK and generate a Markdown/HTML report.",
    )
    parser.add_argument("repo", nargs="?", help="Root of the code repository to analyse.")
    parser.add_argument("--repo", dest="repo_option", help="Root of the code repository to analyse.")
    parser.add_argument("--output", default=DEFAULT_REPORT, help=f"Report path; .md is Markdown, .html is HTML (default: {DEFAULT_REPORT}).")
    parser.add_argument("--json", default=None, help="Optional JSON results sidecar path.")
    parser.add_argument("--jobs", type=int, default=1, help="Number of modules to validate concurrently (default: 1).")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help=f"Per-target PDK/RSpec timeout in seconds (default: {DEFAULT_TIMEOUT}).")
    parser.add_argument("--init-mode", choices=("synthesize", "convert", "none"), default=DEFAULT_INIT_MODE,
                        help="How to make non-PDK directories valid in the temporary copy (default: synthesize).")
    parser.add_argument("--puppet-version", default=None, help="Force a Puppet version for pdk validate.")
    parser.add_argument("--pdk-bin", default=None, help="Path to the pdk executable.")
    parser.add_argument("--exclude", action="append", default=[], help="Additional directory name/glob to exclude (repeatable or comma-separated).")
    parser.add_argument("--only", action="append", default=[], help="Only validate targets whose name/path matches this glob (repeatable or comma-separated).")
    parser.add_argument("--fail-on", choices=("never", "error", "warning", "convention"), default="never",
                        help="Exit non-zero when this severity threshold is met in PDK validation or P9 readiness (default: never).")
    parser.add_argument("--unit-tests", choices=("auto", "always", "never"), default="auto",
                        help="Run PDK/RSpec unit tests when spec files exist (default: auto).")
    parser.add_argument("--tooling-dir", default="pdklooper-tooling",
                        help="Write the P9-ready Gemfile/Rakefile/lint/RSpec bundle here (empty to disable).")
    parser.add_argument("--tooling-ensure", choices=("auto", "check", "install", "never"), default="auto",
                        help="Check/download the P9 lint/RSpec toolchain (default: auto).")
    parser.add_argument("--summary", default=None,
                        help="Optional additional Markdown summary path (default: disabled).")
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary working copies for debugging.")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    repo_arg = args.repo_option or args.repo
    if not repo_arg:
        parser.error("a code-repo path is required (positional or --repo)")
    repo = Path(repo_arg).expanduser().resolve()
    if not repo.is_dir():
        parser.error(f"code-repo path is not a directory: {repo}")
    if repo == Path(repo.anchor):
        parser.error("refusing to scan the filesystem root; point at a code repository")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.timeout < 1:
        parser.error("--timeout must be at least 1")
    if Path(args.output).suffix.lower() not in {".md", ".markdown", ".html", ".htm"}:
        parser.error("--output must end with .md, .markdown, .html or .htm")

    pdk_bin = resolve_pdk_binary(args.pdk_bin)
    pdk_code, pdk_out, pdk_err, pdk_error = run_process(
        [pdk_bin, "--version"],
        cwd=repo,
        env=pdk_environment(),
        timeout=30,
    )
    if pdk_error or pdk_code != 0:
        raise SystemExit(f"Could not determine PDK version: {pdk_error or (pdk_out + pdk_err).strip()}")
    pdk_version = pdk_out.strip().splitlines()[-1].strip() or "unknown"
    default_puppet_version, _default_ruby_version = get_pdk_default_versions(pdk_bin)
    args.default_puppet_version = default_puppet_version or "9.1.0"
    args.default_ruby_version = _default_ruby_version

    toolchain_status = ensure_toolchain(args.tooling_ensure, pdk_bin, args.timeout)
    if toolchain_status.get("status") not in {"skipped", "current"}:
        log(
            f"P9 toolchain status: {toolchain_status.get('status')} "
            f"(missing: {', '.join(toolchain_status.get('missing', [])) or 'none'}; "
            f"outdated: {', '.join(toolchain_status.get('outdated', [])) or 'none'})",
            args.quiet,
        )
    else:
        log(f"P9 toolchain status: {toolchain_status.get('status')}", args.quiet)

    excludes = tuple(
        item.strip()
        for chunk in args.exclude
        for item in chunk.split(",")
        if item.strip()
    )
    only_patterns = tuple(
        item.strip()
        for chunk in args.only
        for item in chunk.split(",")
        if item.strip()
    )

    start = time.monotonic()
    targets, module_paths, container_paths = discover_targets(repo, excludes)
    discovered_targets = list(targets)
    if only_patterns:
        targets = [
            target for target in targets
            if any(
                fnmatch.fnmatch(target.name, pattern)
                or fnmatch.fnmatch(target.display_path, pattern)
                for pattern in only_patterns
            )
        ]
        if not targets:
            raise SystemExit(f"No targets matched --only {', '.join(only_patterns)}")
    if not targets:
        raise SystemExit(f"No Puppet modules or control-repo code found under {repo}")

    log(f"PDK {pdk_version}: {len(targets)} target(s) under {repo}", args.quiet)
    for target in targets:
        log(f"  - {target.name} ({target.display_path})", args.quiet)

    results: list[ValidationResult] = []
    progress_lock = threading.Lock()

    if args.jobs == 1:
        for target in targets:
            try:
                result = validate_target(
                    target, args, repo, pdk_bin, pdk_version,
                    module_paths, container_paths,
                )
            except Exception as exc:  # noqa: BLE001 - keep the report going
                result = internal_error_result(target, exc)
            results.append(result)
            log(
                f"{target.name}: {result.errors} error(s), "
                f"{result.warnings} warning(s), {result.conventions} convention(s)",
                args.quiet,
            )
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
            futures = {
                executor.submit(
                    validate_target,
                    target, args, repo, pdk_bin, pdk_version,
                    module_paths, container_paths, progress_lock,
                ): target
                for target in targets
            }
            for future in concurrent.futures.as_completed(futures):
                target = futures[future]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001 - surface per-module failures
                    result = internal_error_result(target, exc)
                results.append(result)
                log(
                    f"{target.name}: {result.errors} error(s), "
                    f"{result.warnings} warning(s), {result.conventions} convention(s)",
                    args.quiet,
                )

    results.sort(key=lambda result: (
        {"fail": 0, "warn": 1, "review": 2, "skipped": 3, "pass": 4}.get(result.status, 9),
        -result.errors,
        -result.warnings,
        -result.conventions,
        result.target.display_path,
    ))

    elapsed = time.monotonic() - start
    context = collect_repo_context(repo, discovered_targets)
    inventory_summary = aggregate_inventory(results)
    p9_findings, p9_summary = collect_p9_findings(repo, targets, results)
    lint_summary = linter_summary(results)
    rspec_summary = build_rspec_summary(results)

    tooling_info = {
        "directory": None,
        "files": [],
        "versions": dict(P9_TOOLCHAIN_VERSIONS),
    }
    if args.tooling_dir:
        tooling_dir = Path(args.tooling_dir).expanduser()
        if not tooling_dir.is_absolute():
            tooling_dir = Path.cwd() / tooling_dir
        tooling_info = write_tooling_bundle(tooling_dir)
        log(f"P9 tooling bundle: {tooling_dir}", args.quiet)

    # Prefer versions actually installed in the PDK bundle over the static
    # table, so the report reflects the machine that produced it.
    tooling_info["versions"].update(toolchain_status.get("versions", {}))
    tooling_info["versions"]["pdk"] = pdk_version
    if args.default_ruby_version:
        tooling_info["versions"]["ruby"] = args.default_ruby_version

    summary_path: Path | None = None
    if args.summary:
        summary_path = Path(args.summary).expanduser()
        if not summary_path.is_absolute():
            summary_path = Path.cwd() / summary_path
        if summary_path.suffix.lower() not in {".md", ".markdown"}:
            summary_path = summary_path.with_suffix(".md")
        summary_path.parent.mkdir(parents=True, exist_ok=True)

    output_path = Path(args.output).expanduser()
    if not output_path.is_absolute():
        output_path = Path.cwd() / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = output_path.suffix.lower()
    if suffix in {".md", ".markdown"}:
        output_content = render_markdown_summary(
            repo, results, pdk_version, context, inventory_summary,
            p9_findings, p9_summary, toolchain_status, lint_summary, rspec_summary,
            tooling_info, args, elapsed, detailed=True,
        )
    elif suffix in {".html", ".htm"}:
        output_content = render_html(
            repo, results, pdk_version, context, inventory_summary,
            p9_findings, p9_summary, toolchain_status, lint_summary, rspec_summary,
            tooling_info, args, elapsed,
        )
    else:
        raise SystemExit("--output must end with .md, .html or .htm")
    output_path.write_text(output_content, encoding="utf-8")

    if summary_path is not None and summary_path.resolve() == output_path.resolve():
        log("Markdown summary path is the same as the report; skipping duplicate summary.", args.quiet)
        summary_path = None

    if args.json:
        json_path = Path(args.json).expanduser()
        if not json_path.is_absolute():
            json_path = Path.cwd() / json_path
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps({
                "repo": str(repo),
                "generated_at": dt.datetime.now().astimezone().isoformat(),
                "pdk_version": pdk_version,
                "pdk_bin": pdk_bin,
                "init_mode": args.init_mode,
                "jobs": args.jobs,
                "timeout_seconds": args.timeout,
                "puppet_version": args.puppet_version,
                "excludes": list(excludes),
                "only": list(only_patterns),
                "fail_on": args.fail_on,
                "context": dataclasses.asdict(context),
                "inventory": inventory_summary,
                "p9_readiness": {
                    "summary": p9_summary,
                    "findings": [dataclasses.asdict(finding) for finding in p9_findings],
                },
                "toolchain_status": toolchain_status,
                "linter": lint_summary,
                "rspec": rspec_summary,
                "tooling": tooling_info,
                "elapsed_seconds": round(elapsed, 3),
                "summary": {
                    "targets": len(results),
                    "errors": sum(result.errors for result in results),
                    "warnings": sum(result.warnings for result in results),
                    "conventions": sum(result.conventions for result in results),
                    "files_checked": sum(result.files_checked for result in results),
                    "manifest_total": sum(result.manifest_total for result in results),
                    "manifest_checked": sum(result.manifest_checked for result in results),
                    "manifest_coverage_percent": (
                        round(
                            (sum(result.manifest_checked for result in results)
                             / sum(result.manifest_total for result in results)) * 100.0,
                            1,
                        )
                        if sum(result.manifest_total for result in results) else None
                    ),
                    "p9_status": p9_summary.get("status"),
                    "rspec_status": rspec_summary.get("status"),
                    "failing": sum(1 for result in results if result.status == "fail"),
                    "warning": sum(1 for result in results if result.status == "warn"),
                    "review": sum(1 for result in results if result.status == "review"),
                    "passing": sum(1 for result in results if result.status == "pass"),
                    "skipped": sum(1 for result in results if result.status == "skipped"),
                },
                "targets": [
                    {
                        "name": result.target.name,
                        "path": result.target.display_path,
                        "kind": result.target.kind,
                        "status": result.status,
                        "pdk_compatible": result.target.pdk_compatible,
                        "initialized": result.initialized,
                        "init_reason": result.init_reason,
                        "notes": result.notes,
                        "errors": result.errors,
                        "warnings": result.warnings,
                        "conventions": result.conventions,
                        "files_checked": result.files_checked,
                        "manifest_total": result.manifest_total,
                        "manifest_checked": result.manifest_checked,
                        "manifest_coverage_percent": (
                            round(result.manifest_coverage, 1)
                            if result.manifest_coverage is not None else None
                        ),
                        "inventory": result.inventory,
                        "rspec": {
                            "status": result.rspec_status,
                            "ran": result.rspec_ran,
                            "tests": result.rspec_tests,
                            "failures": result.rspec_failures,
                            "skipped": result.rspec_skipped,
                            "exit_code": result.rspec_exit_code,
                            "duration_seconds": round(result.rspec_duration, 3),
                            "skip_reason": result.rspec_skip_reason,
                            "issues": [dataclasses.asdict(issue) for issue in result.rspec_issues],
                        },
                        "tests_run": result.tests_run,
                        "checks_skipped": result.skipped,
                        "puppet_version": result.puppet_version,
                        "ruby_version": result.ruby_version,
                        "exit_code": result.exit_code,
                        "duration_seconds": round(result.duration, 3),
                        "skipped": result.skipped_validation,
                        "skip_reason": result.skip_reason,
                        "issues": [dataclasses.asdict(issue) for issue in result.issues],
                    }
                    for result in results
                ],
            }, indent=2) + "\n",
            encoding="utf-8",
        )
        log(f"JSON written to {json_path}", args.quiet)

    if summary_path is not None:
        summary_path.write_text(
            render_markdown_summary(
                repo, results, pdk_version, context, inventory_summary,
                p9_findings, p9_summary, toolchain_status, lint_summary, rspec_summary,
                tooling_info, args, elapsed, detailed=False,
            ),
            encoding="utf-8",
        )
        log(f"Markdown summary written to {summary_path}", args.quiet)

    total_errors = sum(result.errors for result in results)
    total_warnings = sum(result.warnings for result in results)
    total_conventions = sum(result.conventions for result in results)
    p9_counts = p9_summary.get("counts", {})
    # Readiness findings and RSpec failures are part of the "can this code
    # move to Puppet 9?" answer, so they participate in --fail-on as well.
    fail_errors = total_errors + int(p9_counts.get("error", 0))
    fail_warnings = total_warnings + int(p9_counts.get("warning", 0))
    log(
        f"done in {elapsed:.1f}s: {len(results)} target(s), "
        f"{total_errors} error(s), {total_warnings} warning(s), "
        f"{total_conventions} convention(s)",
        args.quiet,
    )

    exit_code = 0
    if args.fail_on == "error" and fail_errors:
        exit_code = 1
    elif args.fail_on == "warning" and (fail_errors or fail_warnings):
        exit_code = 1
    elif args.fail_on == "convention" and (
        fail_errors or fail_warnings or total_conventions
    ):
        exit_code = 1
    if exit_code:
        log(f"--fail-on {args.fail_on}: threshold met", args.quiet)

    print(output_path)
    return exit_code
