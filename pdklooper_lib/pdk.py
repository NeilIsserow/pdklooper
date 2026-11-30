"""PDK execution, process helpers and result parsing."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .base import (
    ANSI_RE,
    APP_NAME,
    Issue,
    LOCATION_RE_2,
    LOCATION_RE_3,
    ModuleTarget,
    VERSION_LINE_RE,
    ValidationResult,
)

def resolve_pdk_binary(requested: str | None) -> str:
    candidates = []
    if requested:
        candidates.append(requested)
    env_bin = os.environ.get("PDK_BIN")
    if env_bin:
        candidates.append(env_bin)
    candidates.extend([
        "/opt/puppetlabs/pdk/bin/pdk",
        shutil.which("pdk") or "",
    ])
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise SystemExit(
        "PDK was not found. Run ensure_pdk.sh or pass --pdk-bin /path/to/pdk."
    )


def get_pdk_default_versions(pdk_bin: str) -> tuple[str | None, str | None]:
    """Ask PDK for its default Puppet/Ruby versions outside a module context."""
    with tempfile.TemporaryDirectory(prefix=f"{APP_NAME}-env-") as tmp:
        code, stdout, stderr, error = run_process(
            [pdk_bin, "env"], cwd=Path(tmp), env=pdk_environment(), timeout=30
        )
    if error or code != 0:
        return None, None
    combined = stdout + "\n" + stderr
    puppet = re.search(r'PDK_RESOLVED_PUPPET_VERSION="([^"]+)"', combined)
    ruby = re.search(r'PDK_RESOLVED_RUBY_VERSION="([^"]+)"', combined)
    return (
        puppet.group(1) if puppet else None,
        ruby.group(1) if ruby else None,
    )


def run_process(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: int,
) -> tuple[int | None, str, str, str | None]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", None
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        return None, stdout, stderr, f"timed out after {timeout}s"
    except FileNotFoundError:
        return None, "", "", f"command not found: {cmd[0]}"
    except OSError as exc:
        return None, "", "", str(exc)


def pdk_environment() -> dict[str, str]:
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    # We deliberately do not enable the experimental controlrepo context. The
    # temporary root copy is a module context, which is what validates root
    # manifests/, data/, Puppetfile, etc.
    env.pop("PDK_FEATURE_FLAGS", None)
    return env


def parse_location(name: str) -> tuple[str | None, int | None, int | None]:
    name = name.strip()
    if not name or name in {".", "./"}:
        return None, None, None
    # Some PDK validators use a human-readable location:
    #   "parameter in ... (file: /path/to/file.pp, line: 2, column: 10)"
    match = re.search(
        r"\(file:\s*(.*?),\s*line:\s*(\d+)(?:,\s*column:\s*(\d+))?\)",
        name,
    )
    if match:
        return match.group(1), int(match.group(2)), int(match.group(3)) if match.group(3) else None
    match = LOCATION_RE_3.match(name)
    if match:
        return match.group(1), int(match.group(2)), int(match.group(3))
    match = LOCATION_RE_2.match(name)
    if match:
        return match.group(1), int(match.group(2)), None
    return name, None, None


def normalise_severity(value: str) -> str:
    value = (value or "").strip().lower()
    if value in {"error", "failure"}:
        return "error"
    if value in {"warning", "warn"}:
        return "warning"
    if value in {"convention"}:
        return "convention"
    return "info"


def split_rule(suite: str, classname: str) -> str:
    classname = (classname or "").strip()
    if not classname or classname == suite:
        return ""
    prefix = f"{suite}."
    if classname.startswith(prefix):
        return classname[len(prefix):]
    return classname


def parse_junit(xml_path: Path) -> tuple[list[Issue], set[str], int, int]:
    issues: list[Issue] = []
    files: set[str] = set()
    tests = 0
    skipped = 0

    tree = ET.parse(xml_path)
    root = tree.getroot()

    for suite in root.iter("testsuite"):
        suite_name = suite.get("name", "") or "pdk"
        for testcase in suite.findall("testcase"):
            tests += 1
            name = testcase.get("name", "")
            classname = testcase.get("classname", "")
            file_path, line, column = parse_location(name)
            if file_path and file_path not in {".", "./", "pdk.yaml"}:
                files.add(file_path)

            if testcase.find("skipped") is not None:
                skipped += 1

            failures = list(testcase.findall("failure")) + list(testcase.findall("error"))
            for failure in failures:
                raw_type = failure.get("type")
                if not raw_type:
                    raw_type = "error" if failure.tag == "error" else "warning"
                severity = normalise_severity(raw_type)
                message = (failure.get("message") or "").strip()
                detail = ANSI_RE.sub("", failure.text or "").strip()
                if not message:
                    message = detail.splitlines()[0] if detail else "Validation issue"
                issues.append(Issue(
                    severity=severity,
                    validator=suite_name,
                    rule=split_rule(suite_name, classname),
                    file=file_path,
                    line=line,
                    column=column,
                    message=message,
                    detail=detail,
                ))

    return issues, files, tests, skipped


def parse_text_output(stdout: str, stderr: str) -> list[Issue]:
    issues: list[Issue] = []
    combined = "\n".join(part for part in (stdout, stderr) if part)
    for raw_line in combined.splitlines():
        line = ANSI_RE.sub("", raw_line).strip()
        match = re.match(r"^pdk \((ERROR|WARN|WARNING|CONVENTION|INFO)\):\s*(.*)$", line)
        if not match:
            continue
        level = match.group(1)
        if level == "INFO":
            continue
        severity = normalise_severity(level)
        message = match.group(2).strip()
        file_path, line_no, column = parse_location_from_text(message)
        issues.append(Issue(
            severity=severity,
            validator="pdk",
            rule="output",
            file=file_path,
            line=line_no,
            column=column,
            message=message,
            detail=line,
        ))
    return issues


def parse_location_from_text(message: str) -> tuple[str | None, int | None, int | None]:
    match = re.search(r"\(([^()]+):(\d+):(\d+)\)\s*$", message)
    if match:
        return match.group(1), int(match.group(2)), int(match.group(3))
    match = re.search(r"\(([^()]+):(\d+)\)\s*$", message)
    if match:
        return match.group(1), int(match.group(2)), None
    return None, None, None


def pdk_warning_notes(stdout: str, stderr: str) -> list[str]:
    notes: list[str] = []
    combined = "\n".join(part for part in (stdout, stderr) if part)
    for raw_line in combined.splitlines():
        line = ANSI_RE.sub("", raw_line).strip()
        match = re.match(r"^pdk \(WARN(?:ING)?\):\s*(.*)$", line)
        if not match:
            continue
        message = match.group(1).strip()
        if not message or "credentials" in message.lower():
            continue
        if message not in notes:
            notes.append(message)
    return notes


def version_from_output(stdout: str, stderr: str = "") -> tuple[str | None, str | None]:
    ruby = None
    puppet = None
    combined = "\n".join(part for part in (stdout, stderr) if part)
    for name, version in VERSION_LINE_RE.findall(ANSI_RE.sub("", combined)):
        if name == "Ruby":
            ruby = version
        elif name == "Puppet":
            puppet = version
    return ruby, puppet


def scrub_temp_paths(text: str, work_root: Path, workdir: Path) -> str:
    if not text:
        return text
    return text.replace(str(workdir), "<target>").replace(str(work_root), "<tmp>")


def internal_error_result(target: ModuleTarget, exc: Exception) -> ValidationResult:
    message = f"Internal error while validating {target.name}: {exc}"
    return ValidationResult(
        target=target,
        status="fail",
        issues=[Issue(
            severity="error",
            validator=APP_NAME,
            rule="internal",
            file=None,
            line=None,
            column=None,
            message=message,
            detail=str(exc),
        )],
        notes=[],
        initialized=False,
        init_reason=None,
        stdout="",
        stderr="",
        exit_code=None,
        duration=0.0,
        files_checked=0,
        tests_run=0,
        skipped=0,
    )


def result_status(errors: int, warnings: int, conventions: int) -> str:
    if errors:
        return "fail"
    if warnings:
        return "warn"
    if conventions:
        return "review"
    return "pass"


def parse_rspec_junit(xml_path: Path) -> tuple[list[Issue], int, int, int]:
    issues: list[Issue] = []
    tests = 0
    failures = 0
    skipped = 0

    tree = ET.parse(xml_path)
    for suite in tree.getroot().iter("testsuite"):
        for testcase in suite.findall("testcase"):
            classname_lower = (testcase.get("classname", "") or "").lower()
            is_coverage = (
                "rspec::puppet::coverage" in classname_lower
                or "code coverage" in classname_lower
            )
            if not is_coverage:
                tests += 1
            name = testcase.get("name", "")
            classname = testcase.get("classname", "")
            if testcase.find("skipped") is not None:
                skipped += 1
            file_path, line, column = parse_location(name)
            for failure in list(testcase.findall("failure")) + list(testcase.findall("error")):
                message = (failure.get("message") or "").strip()
                detail = ANSI_RE.sub("", failure.text or "").strip()
                if not message:
                    message = detail.splitlines()[0] if detail else "RSpec example failed"
                if is_coverage:
                    severity = "warning"
                    rule = "coverage"
                else:
                    failures += 1
                    severity = "error"
                    rule = classname or "example"
                issues.append(Issue(
                    severity=severity,
                    validator="rspec",
                    rule=rule,
                    file=file_path,
                    line=line,
                    column=column,
                    message=message,
                    detail=detail,
                ))
    return issues, tests, failures, skipped
