"""Per-target validation and RSpec orchestration."""

from __future__ import annotations

import argparse
import re
import shutil
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .base import (
    APP_NAME,
    Issue,
    ModuleTarget,
    ValidationResult,
    collect_manifest_files,
    log,
    safe_filename,
    valid_module_name,
)
from .repo import scan_inventory
from .pdk import (
    parse_junit,
    parse_rspec_junit,
    parse_text_output,
    pdk_environment,
    pdk_warning_notes,
    result_status,
    run_process,
    scrub_temp_paths,
    version_from_output,
)
from .prepare import ensure_metadata, prepare_module_copy, prepare_root_copy
from .tooling import (
    ensure_p9_metadata,
    ensure_p9_tooling,
    has_rspec_specs,
    tooling_source_dir,
)

def validate_environment_conf(
    workdir: Path,
    work_root: Path,
    pdk_bin: str,
    args: argparse.Namespace,
) -> tuple[list[Issue], list[str], bool]:
    """Run PDK's control-repo validator for environment.conf only."""
    if not (workdir / "environment.conf").is_file():
        return [], [], False

    xml_path = work_root / "pdk-validate-environment.xml"
    env = pdk_environment()
    env["PDK_FEATURE_FLAGS"] = "controlrepo"
    cmd = [pdk_bin, "validate", "environment.conf", f"--format=junit:{xml_path}"]
    _code, _stdout, _stderr, run_error = run_process(
        cmd,
        cwd=workdir,
        env=env,
        timeout=args.timeout,
    )
    if run_error:
        return [], [f"environment.conf validation did not run: {run_error}"], False
    if not xml_path.is_file() or xml_path.stat().st_size == 0:
        return [], ["environment.conf validation produced no JUnit output."], False

    try:
        issues, _files, _tests, _skipped = parse_junit(xml_path)
    except (ET.ParseError, OSError) as exc:
        return [], [f"Could not parse environment.conf JUnit output: {exc}"], False

    env_issues = [issue for issue in issues if issue.validator == "environment-conf"]
    return env_issues, [], True


def run_rspec(
    workdir: Path,
    work_root: Path,
    pdk_bin: str,
    args: argparse.Namespace,
) -> dict:
    """Run PDK unit tests with the P9-ready toolchain."""
    data = {
        "ran": False,
        "tests": 0,
        "failures": 0,
        "skipped": 0,
        "issues": [],
        "stdout": "",
        "stderr": "",
        "exit_code": None,
        "duration": 0.0,
        "skip_reason": None,
        "notes": [],
    }
    if args.unit_tests == "never":
        data["skip_reason"] = "RSpec disabled by --unit-tests never."
        return data
    if not has_rspec_specs(workdir) and args.unit_tests != "always":
        data["skip_reason"] = "No spec/**/*_spec.rb files found."
        return data

    data["notes"].extend(ensure_p9_tooling(workdir))
    data["notes"].extend(ensure_p9_metadata(workdir))
    xml_path = work_root / "rspec.xml"
    cmd = [pdk_bin, "test", "unit", f"--format=junit:{xml_path}"]
    env = pdk_environment()
    start = time.monotonic()
    timeout = args.timeout
    exit_code, stdout, stderr, run_error = run_process(cmd, cwd=workdir, env=env, timeout=timeout)

    combined = stdout + "\n" + stderr
    if exit_code not in (0, None) and any(
        marker in combined for marker in (
            "Could not find compatible versions",
            "version solving has failed",
            "Unable to resolve Gemfile dependencies",
        )
    ):
        tooling_gemfile = tooling_source_dir() / "Gemfile"
        if tooling_gemfile.is_file():
            shutil.copy2(tooling_gemfile, workdir / "Gemfile")
            try:
                (workdir / "Gemfile.lock").unlink()
            except FileNotFoundError:
                pass
            data["notes"].append("replaced incompatible Gemfile with the P9 tooling Gemfile")
            ensure_p9_tooling(workdir)
            exit_code, stdout, stderr, run_error = run_process(
                cmd, cwd=workdir, env=env, timeout=timeout
            )
            combined = stdout + "\n" + stderr

    data["duration"] = time.monotonic() - start
    data["exit_code"] = exit_code
    data["stdout"] = stdout
    data["stderr"] = stderr
    data["ran"] = True

    if xml_path.is_file() and xml_path.stat().st_size > 0:
        try:
            issues, tests, failures, skipped = parse_rspec_junit(xml_path)
            data.update({
                "issues": issues,
                "tests": tests,
                "failures": failures,
                "skipped": skipped,
            })
        except (ET.ParseError, OSError) as exc:
            data["notes"].append(f"Could not parse RSpec JUnit output: {exc}")
    else:
        match = re.search(
            r"Evaluated\s+(\d+)\s+tests?.*?(\d+)\s+failures.*?(\d+)\s+pending",
            combined,
            re.IGNORECASE,
        )
        if match:
            data["tests"] = int(match.group(1))
            data["failures"] = int(match.group(2))
            data["skipped"] = int(match.group(3))

    if run_error:
        data["issues"].append(Issue(
            severity="error",
            validator="rspec",
            rule="run",
            file=None,
            line=None,
            column=None,
            message=run_error,
            detail=run_error,
        ))
    elif exit_code not in (0, None) and not data["issues"] and not data["failures"]:
        excerpt = combined.strip()
        data["issues"].append(Issue(
            severity="error",
            validator="rspec",
            rule="run",
            file=None,
            line=None,
            column=None,
            message=f"pdk test unit exited with code {exit_code}",
            detail=excerpt[:4000],
        ))

    if "All examples were filtered out" in combined:
        data["notes"].append("All examples were filtered out.")
        if not data["failures"]:
            data["tests"] = 0
            data["skipped"] = 0
            data["skip_reason"] = "All RSpec examples were filtered out."
    if "No unit test files with examples were found" in combined:
        data["notes"].append("No unit test files with examples were found.")
        if not data["failures"]:
            data["tests"] = 0
            data["skipped"] = 0
            data["skip_reason"] = "No RSpec examples were found."
    if not data["tests"] and not data["issues"]:
        data["notes"].append("No examples were evaluated.")

    return data


def validate_target(
    target: ModuleTarget,
    args: argparse.Namespace,
    repo: Path,
    pdk_bin: str,
    pdk_version: str,
    module_paths: set[Path],
    container_paths: set[Path],
    progress_lock: threading.Lock | None = None,
) -> ValidationResult:
    start = time.monotonic()
    notes: list[str] = []
    initialized = False
    init_reason: str | None = None
    stdout = ""
    stderr = ""
    exit_code: int | None = None
    files_checked = 0
    checked_files: set[str] = set()
    tests_run = 0
    skipped = 0
    puppet_version: str | None = None
    ruby_version: str | None = None
    run_error: str | None = None

    work_root = Path(tempfile.mkdtemp(prefix=f"{APP_NAME}-"))
    workdir = work_root / safe_filename(target.name)

    try:
        if target.is_root:
            prepare_root_copy(repo, workdir, module_paths, container_paths)
        else:
            prepare_module_copy(target, workdir)

        manifest_files = collect_manifest_files(workdir)
        inventory = scan_inventory(workdir)

        if args.init_mode == "none" and not target.pdk_compatible:
            return ValidationResult(
                target=target,
                status="skipped",
                issues=[],
                notes=["Not PDK compatible and --init-mode=none was requested."],
                initialized=False,
                init_reason=None,
                stdout="",
                stderr="",
                exit_code=None,
                duration=time.monotonic() - start,
                files_checked=0,
                tests_run=0,
                skipped=0,
                skipped_validation=True,
                skip_reason="Not PDK compatible; validation skipped.",
                inventory=inventory,
                manifest_total=0,
                manifest_checked=0,
            )

        # Make the temporary copy PDK-compatible. In convert mode, run PDK's
        # own converter first, then fill any remaining keys. In "none" mode a
        # compatible target is validated exactly as it is.
        if args.init_mode == "none":
            changed, reason, prep_notes = False, None, []
        else:
            changed, reason, prep_notes, _metadata = ensure_metadata(
                workdir, target, pdk_version, add_pdk_keys=(args.init_mode != "convert")
            )
        initialized = initialized or changed
        init_reason = init_reason or reason
        notes.extend(prep_notes)

        pre_issues: list[Issue] = []
        if target.metadata_error:
            pre_issues.append(Issue(
                severity="error",
                validator=APP_NAME,
                rule="metadata-json",
                file="metadata.json",
                line=None,
                column=None,
                message=target.metadata_error,
                detail=target.metadata_error,
            ))
        elif target.metadata is not None and not valid_module_name(target.metadata.get("name")):
            original_name = target.metadata.get("name")
            pre_issues.append(Issue(
                severity="error",
                validator=APP_NAME,
                rule="metadata-name",
                file="metadata.json",
                line=None,
                column=None,
                message=(
                    f"metadata.json name {original_name!r} is not a valid Puppet "
                    "module name (expected <user>-<module>)"
                ),
                detail="PDK would refuse to validate this module without a valid name.",
            ))

        if args.init_mode == "convert":
            env = pdk_environment()
            convert_code, convert_out, convert_err, convert_error = run_process(
                [pdk_bin, "convert", "--force", "--skip-interview"],
                cwd=workdir,
                env=env,
                timeout=max(args.timeout, 300),
            )
            stdout += convert_out
            stderr += convert_err
            if convert_error or convert_code != 0:
                notes.append(
                    "pdk convert failed in the temporary copy; fell back to "
                    "metadata synthesis for validation."
                )
                if convert_error:
                    notes.append(convert_error)
                changed, reason, prep_notes, _metadata = ensure_metadata(
                    workdir, target, pdk_version, add_pdk_keys=True
                )
                initialized = initialized or changed
                init_reason = init_reason or reason
                notes.extend(prep_notes)
            else:
                initialized = True
                init_reason = "pdk convert completed"
                # Ensure any remaining required keys are present.
                _changed, _reason, post_notes, _metadata = ensure_metadata(
                    workdir, target, pdk_version, add_pdk_keys=True
                )
                notes.extend(post_notes)
                initialized = initialized or _changed
                init_reason = init_reason or _reason

        if target.is_root:
            child_modules = any(path != repo for path in module_paths)
            if target.kind == "control_repo" or child_modules:
                message = "Repository-root files were validated in a temporary module context."
                if child_modules:
                    message += " Child modules are reported separately."
                notes.append(message)
            else:
                notes.append("Module root validated in a temporary copy.")
        if initialized:
            notes.append(
                "The analysed source repository was not modified. PDK "
                "initialisation was performed only in the temporary copy."
            )

        xml_path = work_root / "pdk-validate.xml"
        cmd = [pdk_bin, "validate", "--parallel", f"--format=junit:{xml_path}"]
        target_puppet = args.puppet_version or getattr(args, "default_puppet_version", None)
        if target_puppet:
            cmd.append(f"--puppet-version={target_puppet}")

        if progress_lock:
            with progress_lock:
                log(f"validating {target.name} ({target.display_path})", args.quiet)
        else:
            log(f"validating {target.name} ({target.display_path})", args.quiet)

        exit_code, stdout, stderr, run_error = run_process(
            cmd,
            cwd=workdir,
            env=pdk_environment(),
            timeout=args.timeout,
        )
        ruby_version, puppet_version = version_from_output(stdout, stderr)
        for pdk_note in pdk_warning_notes(stdout, stderr):
            if pdk_note not in notes:
                notes.append(pdk_note)

        issues: list[Issue] = list(pre_issues)
        if xml_path.is_file() and xml_path.stat().st_size > 0:
            try:
                parsed_issues, checked_files, tests_run, skipped = parse_junit(xml_path)
                files_checked = len(checked_files)
                issues.extend(parsed_issues)
            except (ET.ParseError, OSError) as exc:
                notes.append(f"Could not parse PDK JUnit output: {exc}")
                issues.extend(parse_text_output(stdout, stderr))
        else:
            issues.extend(parse_text_output(stdout, stderr))

        if target.is_root:
            env_issues, env_notes, env_checked = validate_environment_conf(
                workdir, work_root, pdk_bin, args
            )
            issues.extend(env_issues)
            notes.extend(env_notes)
            if env_checked:
                files_checked += 1

        stdout = scrub_temp_paths(stdout, work_root, workdir)
        stderr = scrub_temp_paths(stderr, work_root, workdir)
        notes = [scrub_temp_paths(note, work_root, workdir) for note in notes]
        for issue in issues:
            issue.file = scrub_temp_paths(issue.file or "", work_root, workdir) or None
            issue.message = scrub_temp_paths(issue.message, work_root, workdir)
            issue.detail = scrub_temp_paths(issue.detail, work_root, workdir)

        if run_error:
            run_error = scrub_temp_paths(run_error, work_root, workdir)
            issues.append(Issue(
                severity="error",
                validator=APP_NAME,
                rule="run",
                file=None,
                line=None,
                column=None,
                message=run_error,
                detail=run_error,
            ))
        elif not xml_path.is_file() and exit_code not in (0, None) and not issues:
            # PDK refused to run (for example invalid metadata) and printed
            # only an error line that the fallback could not parse.
            excerpt = (stdout + "\n" + stderr).strip()
            issues.append(Issue(
                severity="error",
                validator=APP_NAME,
                rule="run",
                file=None,
                line=None,
                column=None,
                message=f"PDK validate exited with code {exit_code}",
                detail=excerpt[:4000],
            ))

        if exit_code not in (0, None) and not issues:
            notes.append(f"PDK validate exited with code {exit_code} but reported no issues.")

        manifest_checked = len(manifest_files & checked_files)
        if manifest_files and manifest_checked < len(manifest_files):
            notes.append(
                f"PDK checked {manifest_checked} of {len(manifest_files)} "
                "manifest file(s); check exclusions/ignore rules."
            )

        rspec_data = {
            "ran": False, "tests": 0, "failures": 0, "skipped": 0,
            "issues": [], "stdout": "", "stderr": "", "exit_code": None,
            "duration": 0.0, "skip_reason": None, "notes": [],
        }
        try:
            rspec_data = run_rspec(workdir, work_root, pdk_bin, args)
            rspec_notes = rspec_data.get("notes", [])
            significant_rspec_notes = [
                note for note in rspec_notes if not note.startswith("added P9 ")
            ]
            if significant_rspec_notes:
                notes.append("RSpec: " + "; ".join(significant_rspec_notes))
            elif rspec_notes:
                notes.append("RSpec: P9 tooling bundle applied in temporary copy.")
            rspec_data["stdout"] = scrub_temp_paths(rspec_data.get("stdout", ""), work_root, workdir)
            rspec_data["stderr"] = scrub_temp_paths(rspec_data.get("stderr", ""), work_root, workdir)
            for issue in rspec_data.get("issues", []):
                issue.file = scrub_temp_paths(issue.file or "", work_root, workdir) or None
                issue.message = scrub_temp_paths(issue.message, work_root, workdir)
                issue.detail = scrub_temp_paths(issue.detail, work_root, workdir)
        except Exception as exc:  # noqa: BLE001 - RSpec must not break the PDK report
            notes.append(f"RSpec could not run: {exc}")
            rspec_data["issues"] = [Issue(
                severity="error",
                validator="rspec",
                rule="run",
                file=None,
                line=None,
                column=None,
                message=f"RSpec could not run: {exc}",
                detail=str(exc),
            )]

        status = result_status(
            sum(1 for issue in issues if issue.severity == "error"),
            sum(1 for issue in issues if issue.severity == "warning"),
            sum(1 for issue in issues if issue.severity == "convention"),
        )

        return ValidationResult(
            target=target,
            status=status,
            issues=issues,
            notes=notes,
            initialized=initialized,
            init_reason=init_reason,
            stdout=stdout,
            stderr=stderr,
            exit_code=exit_code,
            duration=time.monotonic() - start,
            files_checked=files_checked,
            tests_run=tests_run,
            skipped=skipped,
            puppet_version=puppet_version,
            ruby_version=ruby_version,
            skipped_validation=False,
            skip_reason=None,
            inventory=inventory,
            manifest_total=len(manifest_files),
            manifest_checked=manifest_checked,
            rspec_ran=rspec_data.get("ran", False),
            rspec_tests=rspec_data.get("tests", 0),
            rspec_failures=rspec_data.get("failures", 0),
            rspec_skipped=rspec_data.get("skipped", 0),
            rspec_issues=rspec_data.get("issues", []),
            rspec_stdout=rspec_data.get("stdout", ""),
            rspec_stderr=rspec_data.get("stderr", ""),
            rspec_exit_code=rspec_data.get("exit_code"),
            rspec_duration=rspec_data.get("duration", 0.0),
            rspec_skip_reason=rspec_data.get("skip_reason"),
        )
    finally:
        if args.keep_temp:
            log(f"kept temporary copy: {work_root}", args.quiet)
        else:
            shutil.rmtree(work_root, ignore_errors=True)
