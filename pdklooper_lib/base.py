"""Shared constants, data models and small helpers used by pdklooper."""

from __future__ import annotations

import dataclasses
import fnmatch
import html
import json
import os
import re
import sys
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parent.parent

APP_NAME = "pdklooper"


DEFAULT_REPORT = "pdklooper-report.md"


DEFAULT_TIMEOUT = 300


DEFAULT_INIT_MODE = "synthesize"


ALWAYS_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".bundle",
    ".cache",
    ".idea",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".terraform",
    ".tox",
    ".venv",
    ".vscode",
    "__pycache__",
    "coverage",
    "node_modules",
    "pkg",
    "vendor",
    "venv",
}


ROOT_CODE_DIRS = {
    "bolt",
    "data",
    "facts.d",
    "files",
    "functions",
    "lib",
    "manifests",
    "plans",
    "providers",
    "scripts",
    "tasks",
    "templates",
    "types",
}


ROOT_CODE_FILES = {
    "Puppetfile",
    "environment.conf",
    "hiera.yaml",
    "hiera.yml",
    "hiera.eyaml",
    "metadata.json",
}


ROOT_CODE_EXTS = {".pp", ".rb", ".yaml", ".yml", ".eyaml", ".eyml", ".epp"}


MODULE_SUBDIR_NAMES = {
    "data",
    "examples",
    "facts.d",
    "files",
    "functions",
    "lib",
    "manifests",
    "plans",
    "providers",
    "spec",
    "tasks",
    "templates",
    "test",
    "tests",
    "types",
}


DISCOVERY_SKIP_DIRS = {"spec", "test", "tests"}


MODULE_MARKERS = (
    ("manifests", "*.pp"),
    ("plans", "*.pp"),
    ("functions", "*.pp"),
    ("types", "*.pp"),
    ("tasks", "*"),
    ("facts.d", "*"),
    ("lib", "*.rb"),
    ("providers", "*.rb"),
)


METADATA_NAME_RE = re.compile(r"^[A-Za-z0-9_]+-[a-z][a-z0-9_]*$")


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


VERSION_LINE_RE = re.compile(r"Using (Ruby|Puppet) ([^\s]+)")


LOCATION_RE_3 = re.compile(r"^(.*):(\d+):(\d+)$")


LOCATION_RE_2 = re.compile(r"^(.*):(\d+)$")


@dataclasses.dataclass
class Issue:
    severity: str           # error | warning | convention | info
    validator: str
    rule: str
    file: str | None
    line: int | None
    column: int | None
    message: str
    detail: str = ""

    def location(self) -> str:
        if not self.file:
            return ""
        if self.line and self.column:
            return f"{self.file}:{self.line}:{self.column}"
        if self.line:
            return f"{self.file}:{self.line}"
        return self.file

    def search_text(self) -> str:
        return " ".join(
            part for part in (
                self.severity,
                self.validator,
                self.rule,
                self.file or "",
                self.message,
            ) if part
        )


@dataclasses.dataclass
class P9Finding:
    severity: str          # error | warning | info | pass
    category: str
    check: str
    file: str | None
    line: int | None
    message: str
    suggestion: str = ""


@dataclasses.dataclass
class ModuleTarget:
    name: str
    rel_path: str
    abs_path: Path
    kind: str                 # module | control_repo | root_module
    source: str
    has_metadata: bool
    metadata: dict | None
    metadata_error: str | None
    pdk_compatible: bool
    is_root: bool = False

    @property
    def display_path(self) -> str:
        return "." if self.rel_path in ("", ".") else self.rel_path


@dataclasses.dataclass
class PuppetfileModule:
    name: str
    version: str | None
    source: str
    unpinned: bool
    line: int | None
    raw: str


@dataclasses.dataclass
class RepoContext:
    is_control_repo: bool
    environment_conf: dict[str, str]
    modulepath: list[str]
    manifest: str | None
    config_version: str | None
    hiera_path: str | None
    hiera_version: str | None
    hiera_datadir: str | None
    hiera_hierarchy: list[dict[str, str]]
    puppetfile_path: str | None
    puppetfile_modules: list[PuppetfileModule]
    data_dir: str | None
    discovered_modules: int


@dataclasses.dataclass
class ValidationResult:
    target: ModuleTarget
    status: str
    issues: list[Issue]
    notes: list[str]
    initialized: bool
    init_reason: str | None
    stdout: str
    stderr: str
    exit_code: int | None
    duration: float
    files_checked: int
    tests_run: int
    skipped: int
    puppet_version: str | None = None
    ruby_version: str | None = None
    skipped_validation: bool = False
    skip_reason: str | None = None
    inventory: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    manifest_total: int = 0
    manifest_checked: int = 0
    rspec_ran: bool = False
    rspec_tests: int = 0
    rspec_failures: int = 0
    rspec_skipped: int = 0
    rspec_issues: list[Issue] = dataclasses.field(default_factory=list)
    rspec_stdout: str = ""
    rspec_stderr: str = ""
    rspec_exit_code: int | None = None
    rspec_duration: float = 0.0
    rspec_skip_reason: str | None = None

    @property
    def errors(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "warning")

    @property
    def conventions(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "convention")

    @property
    def infos(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "info")

    @property
    def total_issues(self) -> int:
        return self.errors + self.warnings + self.conventions + self.infos

    @property
    def manifest_coverage(self) -> float | None:
        if self.manifest_total <= 0:
            return None
        return (self.manifest_checked / self.manifest_total) * 100.0

    @property
    def rspec_status(self) -> str:
        if self.rspec_failures or any(
            issue.severity == "error" for issue in self.rspec_issues
        ):
            return "fail"
        if not self.rspec_ran:
            return "skipped" if self.rspec_skip_reason else "not-run"
        if self.rspec_tests:
            return "pass"
        return "empty"


def log(msg: str, quiet: bool = False) -> None:
    if not quiet:
        print(f"[{APP_NAME}] {msg}", file=sys.stderr)


def esc(value: object) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def read_metadata(path: Path) -> tuple[dict | None, str | None]:
    meta_path = path / "metadata.json"
    if not meta_path.is_file():
        return None, None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report the exact parse problem
        return None, f"metadata.json could not be parsed: {exc}"
    if not isinstance(data, dict):
        return None, "metadata.json is not a JSON object"
    return data, None


def valid_module_name(name: object) -> bool:
    return isinstance(name, str) and bool(METADATA_NAME_RE.match(name))


def sanitize_module_name(raw: str) -> str:
    base = (raw or "module").lower()
    base = re.sub(r"[^a-z0-9_]+", "_", base)
    base = re.sub(r"_+", "_", base).strip("_")
    if not base or not base[0].isalpha():
        base = "m_" + base
    base = base[:48].rstrip("_") or "module"
    return f"pdklooper-{base}"


def safe_filename(raw: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)
    return (value or "module")[:80]


def has_files(path: Path, pattern: str) -> bool:
    if not path.is_dir():
        return False
    try:
        return next((item for item in path.rglob(pattern) if item.is_file()), None) is not None
    except OSError:
        return False


def has_strong_module_content(path: Path) -> bool:
    return any(has_files(path / directory, pattern) for directory, pattern in MODULE_MARKERS)


def looks_like_module(path: Path) -> bool:
    strong = has_strong_module_content(path)
    if path.name in MODULE_SUBDIR_NAMES and not strong:
        return False
    if (path / "metadata.json").is_file():
        return True
    return strong


def should_skip_dir(path: Path, repo: Path, excludes: tuple[str, ...]) -> bool:
    name = path.name
    if name in ALWAYS_SKIP_DIRS:
        return True
    if name.startswith("."):
        return True
    if name in DISCOVERY_SKIP_DIRS:
        return True

    try:
        rel = path.relative_to(repo).as_posix()
    except ValueError:
        rel = name
    parts = Path(rel).parts

    if len(parts) >= 2 and parts[0] in {"spec", "test"} and parts[1] == "fixtures":
        return True

    for pattern in excludes:
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


def root_has_code(repo: Path) -> bool:
    for entry in repo.iterdir():
        if entry.name.startswith(".") or entry.name in ALWAYS_SKIP_DIRS:
            continue
        if entry.name in {"site-modules", "modules"}:
            continue
        if entry.is_dir() and entry.name in ROOT_CODE_DIRS:
            return True
        if entry.is_file():
            if entry.name in ROOT_CODE_FILES or entry.suffix in ROOT_CODE_EXTS:
                return True
    return False


def rel_to(path: Path | None, base: Path) -> str | None:
    if path is None:
        return None
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return str(path)


def walk_files(
    root: Path,
    suffixes: set[str] | None = None,
    skip_spec: bool = False,
    include_hidden: bool = False,
):
    """Yield files under root, pruning the same directories discovery ignores."""
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        allowed: list[str] = []
        for name in dirnames:
            child = current / name
            if name in ALWAYS_SKIP_DIRS:
                continue
            if name.startswith(".") and not include_hidden:
                continue
            if skip_spec and name in {"spec", "test", "tests"}:
                continue
            try:
                parts = child.relative_to(root).parts
            except ValueError:
                parts = (name,)
            if len(parts) >= 2 and parts[0] in {"spec", "test"} and parts[1] == "fixtures":
                continue
            allowed.append(name)
        dirnames[:] = allowed

        for name in filenames:
            path = current / name
            if suffixes is not None and path.suffix not in suffixes:
                continue
            yield path


def collect_manifest_files(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in walk_files(root, suffixes={".pp"}, skip_spec=True)
    }


VERSION_CLAUSE_RE = re.compile(r"(~>|>=|<=|==|!=|=|>|<)\s*([0-9]+(?:\.[0-9xX*]+)*)")


PLAIN_VERSION_RE = re.compile(r"(?<![\w.])v?([0-9]+(?:\.[0-9xX*]+)*)")


def _version_parts(value: str) -> list[int]:
    cleaned = value.replace("x", "0").replace("X", "0").replace("*", "0")
    return [int(part) for part in cleaned.split(".") if part.isdigit()]


def _clause_allows_major(operator: str, version: str, major: int) -> bool | None:
    """Evaluate one version clause against a major version."""
    parts = _version_parts(version)
    if not parts:
        return None
    version_major = parts[0]

    if operator in {"=", "=="}:
        return version_major == major
    if operator == "!=":
        # Excluding a single version never excludes a whole major line.
        return True
    if operator == "~>":
        # Pessimistic constraints stay within one major line.
        return version_major == major
    if operator in {">=", ">"}:
        # >= 10 / > 10 exclude Puppet 9; >= 8 / > 8 include it.
        return version_major <= major
    if operator == "<=":
        # <= 8 excludes 9.x; <= 9 and <= 10 include at least 9.0.0.
        return version_major >= major
    if operator == "<":
        if version_major != major:
            return version_major > major
        # < 9 excludes every 9.x. < 9.0.1 still allows 9.0.0.
        return any(part > 0 for part in parts[1:])
    return None


def constraint_allows_major(value: object, major: int) -> bool | None:
    """Return True when a version constraint permits the given major version.

    Handles compound constraints such as ``>= 7.0.0 < 10.0.0``,
    comma-separated constraints and ``||`` alternatives. Lower and upper
    bounds are both considered, so constraints like ``>= 10.0.0`` or
    ``< 9.0.0`` correctly exclude the requested major.
    """
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    saw_clause = False

    for branch in re.split(r"\|\|", text):
        clauses = VERSION_CLAUSE_RE.findall(branch)
        if not clauses:
            plain = PLAIN_VERSION_RE.search(branch)
            if plain:
                clauses = [("=", plain.group(1))]
        if not clauses:
            continue
        saw_clause = True
        results = [
            _clause_allows_major(operator, version, major)
            for operator, version in clauses
        ]
        if all(result is True for result in results):
            return True

    return False if saw_clause else None


def active_lines(text: str) -> str:
    """Drop whole-line comments so commented-out gems/requires are ignored."""
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def _quoted_constraints(rest: str) -> str | None:
    values = re.findall(r"\s*,\s*['\"]([^'\"]+)['\"]", rest)
    cleaned = [value.strip() for value in values if value.strip()]
    return ", ".join(cleaned) or None


def dependency_constraint(text: str, name: str) -> str | None:
    """Return all positional quoted constraints for a gem/dependency."""
    pattern = (
        r"(?:add_(?:runtime|development)_dependency|add_dependency|gem)"
        r"\s*\(?\s*['\"]" + re.escape(name) + r"['\"]([^\n]*)"
    )
    match = re.search(pattern, text)
    if not match:
        return None
    return _quoted_constraints(match.group(1))


def has_dependency(text: str, name: str) -> bool:
    """Return True when a gem/dependency is declared, even unpinned."""
    pattern = (
        r"(?:add_(?:runtime|development)_dependency|add_dependency|gem)"
        r"\s*\(?\s*['\"]" + re.escape(name) + r"['\"]"
    )
    return re.search(pattern, text) is not None


def ruby_directive_constraint(text: str) -> str | None:
    match = re.search(
        r"^\s*ruby\s+((?:['\"][^'\"]+['\"]\s*,?\s*)+)",
        text,
        re.MULTILINE,
    )
    if not match:
        return None
    values = re.findall(r"['\"]([^'\"]+)['\"]", match.group(1))
    cleaned = [value.strip() for value in values if value.strip()]
    return ", ".join(cleaned) or None


def required_ruby_constraint(text: str) -> str | None:
    match = re.search(r"required_ruby_version\s*=\s*([^\n]+)", text)
    if not match:
        return None
    values = re.findall(r"['\"]([^'\"]+)['\"]", match.group(1))
    cleaned = [value.strip() for value in values if value.strip()]
    return ", ".join(cleaned) or None


def version_tuple(value: str) -> tuple[int, int, int]:
    parts = [int(part) for part in re.findall(r"\d+", str(value))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])
