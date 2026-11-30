"""Puppet 8 to Puppet 9 readiness checks and summaries."""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from pathlib import Path

from .base import (
    ModuleTarget,
    P9Finding,
    ValidationResult,
    active_lines,
    constraint_allows_major,
    dependency_constraint,
    has_dependency,
    required_ruby_constraint,
    ruby_directive_constraint,
    walk_files,
)

P9_REMOVED_OS = {
    "Ubuntu": {"18.04", "20.04"},
    "Debian": {"10"},
    "RedHat": {"7"},
    "CentOS": {"7"},
    "OracleLinux": {"7"},
    "Scientific": {"7"},
    "Windows": {"10"},
    "Fedora": {"36", "40"},
    "Darwin": {"13"},
    "macOS": {"13"},
    "Amazon": {"2"},
    "SLES": {"11"},
    "AIX": {"6.1"},
    "Solaris": {"10"},
}


P9_REMOVED_OS_CASEFOLD = {
    name.casefold(): releases for name, releases in P9_REMOVED_OS.items()
}


KERNEL_OPEN_RE = re.compile(r"(?:(?<!\.)\bopen|Kernel\.open)\s*(?:\(\s*)?['\"]\|")


PSON_RE = re.compile(
    r"\bPSON\b|\bto_pson\b|Puppet::Util::Pson|"
    r"require\s+['\"](?:pson|multi_json)['\"]|\bMultiJson\b|\bmulti_json\b"
)


SHA1_RE = re.compile(
    r"\bSHA-?1\b|OpenSSL::Digest::SHA1|Digest::SHA1|\bsha1\b|:sha1\b|--?sha1\b"
)


OPENSSL_RE = re.compile(r"\bOpenSSL::|require\s+['\"]openssl['\"]")


REMOVED_RUBY_RE = re.compile(
    r"\bFile\.exists\?|\bDir\.exists\?|\bURI\.escape\b|\bURI\.encode\b|"
    r"\.taint\b|\.untaint\b|\bFixnum\b|\bBignum\b"
)


DEFERRED_RE = re.compile(r"\bdeferred\s*\(|\bpreprocess_deferred\b")


ENCODING_RE = re.compile(
    r"Windows-1252|ISO-8859-1|Encoding\.default_external"
)


CI_RUBY_RE = re.compile(r"(?:ruby-version|ruby)\s*:\s*[^\n]*?\b3\.\d")


CI_JDK_RE = re.compile(r"(?:java-version|jdk)\s*:\s*[^\n]*?\b11\b")


CI_PUPPET_RE = re.compile(r"puppet-version\s*:\s*[^\n]*?\b8\b")


RUBY_SUFFIXES = {".rb"}


CODE_SUFFIXES = {".rb", ".pp", ".epp", ".sh", ".ps1", ".bat", ".cmd", ".wxs", ".conf"}


ENCODING_SUFFIXES = CODE_SUFFIXES | {".yaml", ".yml", ".json"}


DEFERRED_SUFFIXES = {".pp", ".epp", ".rb", ".conf"}


def add_p9_finding(
    findings: list[P9Finding],
    seen: set[tuple],
    severity: str,
    category: str,
    check: str,
    file: str | None,
    line: int | None,
    message: str,
    suggestion: str = "",
) -> None:
    key = (severity, category, check, file, line, message)
    if key in seen:
        return
    seen.add(key)
    findings.append(P9Finding(
        severity=severity,
        category=category,
        check=check,
        file=file,
        line=line,
        message=message,
        suggestion=suggestion,
    ))


def target_rel_file(target: ModuleTarget, name: str) -> str:
    return name if target.display_path == "." else f"{target.display_path}/{name}"


def check_p9_metadata(target: ModuleTarget, findings: list[P9Finding], seen: set[tuple]) -> None:
    rel = target_rel_file(target, "metadata.json")
    metadata = target.metadata

    if metadata is None:
        if target.metadata_error:
            add_p9_finding(
                findings, seen, "warning", "Module metadata", "metadata-json",
                rel, None,
                f"metadata.json could not be parsed: {target.metadata_error}",
                "Fix the JSON so Puppet 9 support can be assessed.",
            )
        elif target.kind in {"module", "root_module"}:
            add_p9_finding(
                findings, seen, "warning", "Module metadata", "metadata-json",
                rel, None,
                "No metadata.json found; Puppet 9 support cannot be confirmed.",
                "Add metadata.json with a Puppet 9-compatible requirements entry.",
            )
        return

    requirements = metadata.get("requirements") or []
    puppet_req = None
    if isinstance(requirements, list):
        for requirement in requirements:
            if isinstance(requirement, dict) and requirement.get("name") == "puppet":
                puppet_req = requirement.get("version_requirement")
                break

    if puppet_req is None:
        add_p9_finding(
            findings, seen, "warning", "Module metadata", "puppet-requirement",
            rel, None,
            "metadata.json has no Puppet version requirement.",
            "Add a requirement such as '>= 9.0.0 < 10.0.0'.",
        )
    else:
        allowed = constraint_allows_major(puppet_req, 9)
        if allowed is False:
            add_p9_finding(
                findings, seen, "error", "Module metadata", "puppet-requirement",
                rel, None,
                f"Puppet requirement {puppet_req!r} does not allow Puppet 9.",
                "Raise the upper bound, for example '>= 9.0.0 < 10.0.0'.",
            )
        elif allowed:
            add_p9_finding(
                findings, seen, "pass", "Module metadata", "puppet-requirement",
                rel, None,
                f"Puppet requirement {puppet_req!r} allows Puppet 9.",
            )

    pdk_version = metadata.get("pdk-version")
    if not pdk_version:
        add_p9_finding(
            findings, seen, "warning", "Module metadata", "pdk-version",
            rel, None,
            "metadata.json has no PDK version; module has not been updated to PDK 4.",
            "Run 'pdk update' to refresh PDK metadata and CI templates.",
        )
    else:
        major_match = re.match(r"(\d+)", str(pdk_version))
        if major_match and int(major_match.group(1)) < 4:
            add_p9_finding(
                findings, seen, "warning", "Module metadata", "pdk-version",
                rel, None,
                f"metadata.json declares PDK {pdk_version}; PDK 4 is recommended for Ruby 4 validation.",
                "Run 'pdk update' (PDK 4.0 or 3.8+).",
            )
        else:
            add_p9_finding(
                findings, seen, "pass", "Module metadata", "pdk-version",
                rel, None,
                f"metadata.json declares PDK {pdk_version}.",
            )

    os_support = metadata.get("operatingsystem_support") or []
    removed_found = False
    if isinstance(os_support, list):
        for item in os_support:
            if not isinstance(item, dict):
                continue
            os_name = str(item.get("operatingsystem", ""))
            releases = item.get("operatingsystemrelease") or []
            if not isinstance(releases, list):
                releases = [releases]
            removed_releases = P9_REMOVED_OS_CASEFOLD.get(os_name.casefold())
            if not removed_releases:
                continue
            for release in releases:
                release_text = str(release)
                for removed in removed_releases:
                    if release_text == removed or release_text.startswith(removed + "."):
                        removed_found = True
                        add_p9_finding(
                            findings, seen, "warning", "Platform support", "removed-os",
                            rel, None,
                            f"metadata.json declares {os_name} {release_text}, which is removed in PE 2026.0.",
                            "Remove the platform from metadata and migrate affected nodes.",
                        )
    if isinstance(os_support, list) and os_support:
        if not removed_found:
            add_p9_finding(
                findings, seen, "pass", "Platform support", "removed-os",
                rel, None,
                "No operating systems removed in PE 2026.0 are declared in metadata.json.",
            )
    else:
        if isinstance(os_support, list):
            message = "metadata.json does not declare any supported operating systems."
        else:
            message = "metadata.json does not declare a valid operatingsystem_support list."
        add_p9_finding(
            findings, seen, "info", "Platform support", "os-support",
            rel, None,
            message,
            "Declare supported platforms so RSpec on_supported_os can run.",
        )

    dependencies = metadata.get("dependencies") or []
    if isinstance(dependencies, list):
        for dependency in dependencies:
            if isinstance(dependency, dict) and "bolt" in str(dependency.get("name", "")).lower():
                add_p9_finding(
                    findings, seen, "info", "Bolt", "bolt-dependency",
                    rel, None,
                    f"Module declares Bolt dependency {dependency.get('name')!r}; verify Bolt supports Ruby 4.",
                    "Use a Bolt release compatible with Ruby 4 and Puppet 9.",
                )


def check_p9_gemfile(target: ModuleTarget, findings: list[P9Finding], seen: set[tuple]) -> None:
    rel = target_rel_file(target, "Gemfile")
    gemfile = target.abs_path / "Gemfile"
    gemspecs = sorted(target.abs_path.glob("*.gemspec"))
    checked = False

    if gemfile.is_file():
        checked = True
        try:
            text = gemfile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        text = active_lines(text)

        ruby_constraint = ruby_directive_constraint(text)
        if ruby_constraint:
            allowed = constraint_allows_major(ruby_constraint, 4)
            if allowed is False:
                add_p9_finding(
                    findings, seen, "error", "Toolchain", "ruby-version",
                    rel, None,
                    f"Gemfile pins Ruby {ruby_constraint!r}, which excludes Ruby 4.",
                    "Update the Ruby constraint to 4.0 or a range that includes 4.x.",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", "Toolchain", "ruby-version",
                    rel, None,
                    f"Gemfile Ruby constraint {ruby_constraint!r} allows Ruby 4.",
                )

        puppet_constraint = dependency_constraint(text, "puppet")
        if puppet_constraint:
            allowed = constraint_allows_major(puppet_constraint, 9)
            if allowed is False:
                add_p9_finding(
                    findings, seen, "error", "Toolchain", "puppet-gem-version",
                    rel, None,
                    f"Gemfile pins puppet {puppet_constraint!r}, which excludes Puppet 9.",
                    "Use Puppet 9.x or a constraint that includes 9.x.",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", "Toolchain", "puppet-gem-version",
                    rel, None,
                    f"Gemfile puppet constraint {puppet_constraint!r} allows Puppet 9.",
                )

        for gem_name, minimum, severity, category in (
            ("puppetlabs_spec_helper", 9, "error", "Toolchain"),
            ("puppet-strings", 5, "warning", "Toolchain"),
            ("puppet-blacksmith", 9, "warning", "Toolchain"),
            ("voxpupuli-puppet-lint-plugins", 7, "warning", "Linter"),
            ("rspec-puppet-facts", 5, "warning", "RSpec"),
            ("rspec-puppet", 5, "warning", "RSpec"),
            ("metadata-json-lint", 4, "info", "Toolchain"),
            ("puppetlabs-syntax", 7, "warning", "Toolchain"),
            ("facter", 4, "warning", "Toolchain"),
            ("bolt", 5, "warning", "Bolt"),
        ):
            constraint = dependency_constraint(text, gem_name)
            if not constraint:
                continue
            allowed = constraint_allows_major(constraint, minimum)
            if allowed is False:
                add_p9_finding(
                    findings, seen, severity, category, f"{gem_name}-version",
                    rel, None,
                    f"Gemfile pins {gem_name} {constraint!r}; P9 tooling expects >= {minimum}.x.",
                    f"Update {gem_name} to a {minimum}.x-compatible constraint.",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", category, f"{gem_name}-version",
                    rel, None,
                    f"Gemfile {gem_name} constraint {constraint!r} is P9-compatible.",
                )

        if has_dependency(text, "puppet-syntax"):
            add_p9_finding(
                findings, seen, "error", "Toolchain", "puppet-syntax-gem",
                rel, None,
                "Gemfile depends on the Puppet 8 gem 'puppet-syntax'.",
                "Replace it with 'puppetlabs-syntax' and update the Rakefile require.",
            )
        if re.search(r"gem\s+['\"](?:multi_json|pson)['\"]", text):
            add_p9_finding(
                findings, seen, "error", "PSON", "multi-json-gem",
                rel, None,
                "Gemfile depends on multi_json/pson; PSON support is removed in Puppet 9.",
                "Remove the dependency and use JSON.",
            )
        if re.search(r"gem\s+['\"]bolt['\"]", text):
            add_p9_finding(
                findings, seen, "info", "Bolt", "bolt-gem",
                rel, None,
                "Gemfile depends on Bolt; verify the Bolt release supports Ruby 4.",
            )

    for gemspec in gemspecs:
        checked = True
        gemspec_rel = target_rel_file(target, gemspec.name)
        try:
            text = gemspec.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = active_lines(text)

        ruby_constraint = required_ruby_constraint(text)
        if ruby_constraint:
            allowed = constraint_allows_major(ruby_constraint, 4)
            if allowed is False:
                add_p9_finding(
                    findings, seen, "error", "Toolchain", "ruby-version",
                    gemspec_rel, None,
                    f"gemspec requires Ruby {ruby_constraint!r}, which excludes Ruby 4.",
                    "Raise required_ruby_version to include 4.x.",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", "Toolchain", "ruby-version",
                    gemspec_rel, None,
                    f"gemspec Ruby constraint {ruby_constraint!r} allows Ruby 4.",
                )

        puppet_constraint = dependency_constraint(text, "puppet")
        if puppet_constraint:
            allowed = constraint_allows_major(puppet_constraint, 9)
            if allowed is False:
                add_p9_finding(
                    findings, seen, "error", "Toolchain", "puppet-gem-version",
                    gemspec_rel, None,
                    f"gemspec pins puppet {puppet_constraint!r}, which excludes Puppet 9.",
                    "Raise the Puppet dependency to include 9.x.",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", "Toolchain", "puppet-gem-version",
                    gemspec_rel, None,
                    f"gemspec puppet constraint {puppet_constraint!r} allows Puppet 9.",
                )

        if has_dependency(text, "multi_json") or has_dependency(text, "pson"):
            add_p9_finding(
                findings, seen, "error", "PSON", "multi-json-gemspec",
                gemspec_rel, None,
                "gemspec depends on multi_json/pson; PSON support is removed in Puppet 9.",
                "Remove the dependency and use JSON.",
            )
        if has_dependency(text, "puppet-syntax"):
            add_p9_finding(
                findings, seen, "error", "Toolchain", "puppet-syntax-gem",
                gemspec_rel, None,
                "gemspec depends on the Puppet 8 gem 'puppet-syntax'.",
                "Replace it with 'puppetlabs-syntax'.",
            )

    ruby_version_file = target.abs_path / ".ruby-version"
    if ruby_version_file.is_file():
        checked = True
        try:
            ruby_version = ruby_version_file.read_text(
                encoding="utf-8", errors="replace"
            ).strip().splitlines()[0]
        except (OSError, IndexError):
            ruby_version = ""
        if ruby_version:
            allowed = constraint_allows_major(ruby_version, 4)
            rel_version = target_rel_file(target, ".ruby-version")
            if allowed is False:
                add_p9_finding(
                    findings, seen, "error", "Toolchain", "ruby-version",
                    rel_version, None,
                    f".ruby-version selects Ruby {ruby_version!r}, which excludes Ruby 4.",
                    "Update .ruby-version to 4.0.x (or remove the pin).",
                )
            elif allowed:
                add_p9_finding(
                    findings, seen, "pass", "Toolchain", "ruby-version",
                    rel_version, None,
                    f".ruby-version selects Ruby {ruby_version!r}, which is compatible with Ruby 4.",
                )

    if not checked:
        add_p9_finding(
            findings, seen, "info", "Toolchain", "tooling-missing",
            rel, None,
            "No Gemfile, gemspec or .ruby-version found; use the generated P9 tooling bundle for lint/RSpec.",
        )


def check_p9_rakefile(target: ModuleTarget, findings: list[P9Finding], seen: set[tuple]) -> None:
    rel = target_rel_file(target, "Rakefile")
    rakefile = target.abs_path / "Rakefile"
    if not rakefile.is_file():
        add_p9_finding(
            findings, seen, "info", "Toolchain", "rakefile-missing",
            rel, None,
            "No Rakefile found; use the generated P9 tooling bundle for RSpec.",
        )
        return
    try:
        text = rakefile.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    text = active_lines(text)
    if "puppet-syntax/tasks/puppet-syntax" in text:
        add_p9_finding(
            findings, seen, "error", "Toolchain", "rakefile-puppet-syntax",
            rel, None,
            "Rakefile requires the Puppet 8 gem 'puppet-syntax'; Puppet 9 uses 'puppetlabs-syntax'.",
            "Replace with require 'puppetlabs-syntax/tasks/puppetlabs-syntax'.",
        )
    elif "puppetlabs-syntax/tasks/puppetlabs-syntax" in text:
        add_p9_finding(
            findings, seen, "pass", "Toolchain", "rakefile-puppet-syntax",
            rel, None,
            "Rakefile uses the Puppet 9 'puppetlabs-syntax' tasks.",
        )


def check_p9_rubocop(target: ModuleTarget, findings: list[P9Finding], seen: set[tuple]) -> None:
    rel = target_rel_file(target, ".rubocop.yml")
    config = target.abs_path / ".rubocop.yml"
    if not config.is_file():
        add_p9_finding(
            findings, seen, "info", "Linter", "rubocop-config",
            rel, None,
            "No .rubocop.yml found; use the generated P9 tooling bundle for P9-compatible linting.",
        )
        return
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    match = re.search(r"^\s*TargetRubyVersion:\s*['\"]?([0-9.]+)", text, re.MULTILINE)
    if not match:
        add_p9_finding(
            findings, seen, "warning", "Linter", "rubocop-ruby-version",
            rel, None,
            ".rubocop.yml does not set TargetRubyVersion; linting may be inconsistent.",
            "Set TargetRubyVersion: 3.4 (the highest target supported by RuboCop 1.73.x).",
        )
    else:
        version_text = match.group(1)
        try:
            version_parts = tuple(int(part) for part in version_text.split(".")[:2])
        except ValueError:
            version_parts = (0, 0)
        if version_parts < (3, 4):
            add_p9_finding(
                findings, seen, "warning", "Linter", "rubocop-ruby-version",
                rel, None,
                f".rubocop.yml TargetRubyVersion is {version_text}; use 3.4, the highest target supported by RuboCop 1.73.x.",
                "Set TargetRubyVersion: 3.4; Ruby 4-specific checks are covered by PDK/pdklooper.",
            )
        elif version_parts > (3, 4):
            add_p9_finding(
                findings, seen, "warning", "Linter", "rubocop-ruby-version",
                rel, None,
                f".rubocop.yml TargetRubyVersion is {version_text}, which RuboCop 1.73.x does not support.",
                "Set TargetRubyVersion: 3.4 until RuboCop adds Ruby 4 parser support.",
            )
        else:
            add_p9_finding(
                findings, seen, "pass", "Linter", "rubocop-ruby-version",
                rel, None,
                f".rubocop.yml TargetRubyVersion {version_text} matches the supported RuboCop parser target.",
            )


def target_for_file(path: Path, targets: list[ModuleTarget]) -> ModuleTarget | None:
    best: ModuleTarget | None = None
    best_len = -1
    for target in targets:
        try:
            if path.is_relative_to(target.abs_path):
                length = len(str(target.abs_path))
                if length > best_len:
                    best = target
                    best_len = length
        except AttributeError:
            try:
                path.relative_to(target.abs_path)
            except ValueError:
                continue
            length = len(str(target.abs_path))
            if length > best_len:
                best = target
                best_len = length
    return best


def scan_p9_source(repo: Path, targets: list[ModuleTarget], findings: list[P9Finding], seen: set[tuple]) -> None:
    for path in walk_files(repo, skip_spec=True, include_hidden=True):
        if path.name in {"metadata.json", "Gemfile", "Rakefile", ".rubocop.yml"} or path.suffix == ".gemspec":
            continue
        if path.name.endswith(".lock"):
            continue
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                continue
        except OSError:
            continue
        target = target_for_file(path, targets)
        if target is None:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "\x00" in text[:2000]:
            continue
        rel = path.relative_to(repo).as_posix()
        suffix = path.suffix.lower()
        is_ci = (
            rel.startswith(".github/workflows/")
            or path.name in {
                ".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile",
                "bitbucket-pipelines.yml", ".travis.yml",
            }
            or rel == ".circleci/config.yml"
        )
        for line_number, line in enumerate(text.splitlines(), start=1):
            if line.strip().startswith("#"):
                continue
            if suffix in RUBY_SUFFIXES:
                if KERNEL_OPEN_RE.search(line):
                    add_p9_finding(
                        findings, seen, "error", "Ruby 4", "kernel-open-pipe",
                        rel, line_number,
                        "Ruby 4 no longer supports Kernel.open with a leading '|' pipe.",
                        "Use IO.popen or Facter::Core::Execution.execute.",
                    )
                if PSON_RE.search(line):
                    add_p9_finding(
                        findings, seen, "error", "PSON", "pson-usage",
                        rel, line_number,
                        "PSON/multi_json usage is removed in Puppet 9.",
                        "Use JSON.generate/JSON.parse.",
                    )
                if REMOVED_RUBY_RE.search(line):
                    add_p9_finding(
                        findings, seen, "warning", "Ruby 4", "removed-ruby-api",
                        rel, line_number,
                        "Removed/deprecated Ruby API found.",
                        "Replace with the modern Ruby 4 equivalent.",
                    )
            if suffix in CODE_SUFFIXES:
                if SHA1_RE.search(line):
                    add_p9_finding(
                        findings, seen, "warning", "SHA-1 / OpenSSL", "sha1-usage",
                        rel, line_number,
                        "SHA-1 usage found; SHA-1 is removed as a signing digest in PE 2026.0.",
                        "Move to SHA-256 or stronger.",
                    )
                if OPENSSL_RE.search(line):
                    add_p9_finding(
                        findings, seen, "info", "SHA-1 / OpenSSL", "openssl-usage",
                        rel, line_number,
                        "OpenSSL usage found; PE 2026.0 moves to OpenSSL 3.5 and TLS 1.3.",
                        "Verify ciphers, certificates and native extensions against OpenSSL 3.5.",
                    )
            if suffix in ENCODING_SUFFIXES and ENCODING_RE.search(line):
                add_p9_finding(
                    findings, seen, "warning", "Windows / encoding", "legacy-encoding",
                    rel, line_number,
                    "Legacy encoding usage found; Puppet 9 uses UTF-8 by default on Windows.",
                    "Convert data and output to UTF-8.",
                )
            if suffix in DEFERRED_SUFFIXES and DEFERRED_RE.search(line):
                severity = "warning" if suffix in {".rb", ".conf"} else "info"
                add_p9_finding(
                    findings, seen, severity, "Deferred functions", "deferred-usage",
                    rel, line_number,
                    "Deferred function/preprocess_deferred usage found; Puppet 9 preprocesses deferred functions by default.",
                    "Review timing-sensitive custom types, providers and deferred calls.",
                )
            if is_ci:
                if CI_RUBY_RE.search(line):
                    add_p9_finding(
                        findings, seen, "warning", "CI workflows", "ci-ruby-version",
                        rel, line_number,
                        "CI workflow references Ruby 3.x; Puppet 9 uses Ruby 4.0.",
                        "Update the workflow to Ruby 4.0 and current PDK templates.",
                    )
                if CI_JDK_RE.search(line):
                    add_p9_finding(
                        findings, seen, "warning", "CI workflows", "ci-jdk-version",
                        rel, line_number,
                        "CI workflow references JDK 11; Puppet Server/PuppetDB 9 require JDK 21.",
                        "Update the workflow to JDK 21.",
                    )
                if CI_PUPPET_RE.search(line):
                    add_p9_finding(
                        findings, seen, "info", "CI workflows", "ci-puppet-version",
                        rel, line_number,
                        "CI workflow references Puppet 8; add a Puppet 9 test target.",
                        "Test against Puppet 9 before upgrading production.",
                    )


def collect_p9_findings(repo: Path, targets: list[ModuleTarget], results: list[ValidationResult]) -> tuple[list[P9Finding], dict]:
    findings: list[P9Finding] = []
    seen: set[tuple] = set()

    for target in targets:
        check_p9_metadata(target, findings, seen)
        check_p9_gemfile(target, findings, seen)
        check_p9_rakefile(target, findings, seen)
        check_p9_rubocop(target, findings, seen)

    scan_p9_source(repo, targets, findings, seen)

    for result in results:
        rspec_errors = [
            issue for issue in result.rspec_issues if issue.severity == "error"
        ]
        if result.rspec_failures or rspec_errors:
            detail = (
                f"{result.rspec_failures} RSpec unit test failure(s)"
                if result.rspec_failures
                else f"{len(rspec_errors)} RSpec run error(s)"
            )
            add_p9_finding(
                findings, seen, "error", "RSpec", "unit-tests",
                result.target.display_path, None,
                f"{detail} in target {result.target.display_path!r}.",
                "Review the RSpec output and fix failing examples or tooling errors.",
            )
        elif result.rspec_ran and result.rspec_tests == 0:
            add_p9_finding(
                findings, seen, "info", "RSpec", "unit-tests",
                result.target.display_path, None,
                f"No RSpec examples were found in target {result.target.display_path!r}.",
                "Add unit tests or check the module's spec directory.",
            )
        elif result.rspec_ran and result.rspec_tests:
            add_p9_finding(
                findings, seen, "pass", "RSpec", "unit-tests",
                result.target.display_path, None,
                f"{result.rspec_tests} RSpec example(s) passed in target {result.target.display_path!r}.",
            )

    order = {"error": 0, "warning": 1, "info": 2, "pass": 3}
    findings.sort(key=lambda f: (
        order.get(f.severity, 9), f.category, f.file or "", f.line or 0, f.message
    ))
    return findings, summarise_p9(findings)


def summarise_p9(findings: list[P9Finding]) -> dict:
    counts = {"error": 0, "warning": 0, "info": 0, "pass": 0}
    categories: dict[str, dict[str, int]] = {}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
        category = categories.setdefault(
            finding.category, {"error": 0, "warning": 0, "info": 0, "pass": 0}
        )
        category[finding.severity] = category.get(finding.severity, 0) + 1
    status = "fail" if counts["error"] else "warn" if counts["warning"] else "pass"
    return {"status": status, "counts": counts, "categories": categories}


def linter_summary(results: list[ValidationResult]) -> dict:
    summary: dict[str, dict] = {}
    for validator in ("puppet-lint", "rubocop"):
        issues = [
            issue for result in results for issue in result.issues
            if issue.validator == validator
        ]
        severity_counts = Counter(issue.severity for issue in issues)
        rules = Counter(
            (issue.rule or validator, issue.severity) for issue in issues
        )
        summary[validator] = {
            "total": len(issues),
            "errors": severity_counts.get("error", 0),
            "warnings": severity_counts.get("warning", 0),
            "conventions": severity_counts.get("convention", 0),
            "top_rules": [
                {"rule": rule, "severity": severity, "count": count}
                for (rule, severity), count in rules.most_common(10)
            ],
        }
    return summary


def build_rspec_summary(results: list[ValidationResult]) -> dict:
    ran = [result for result in results if result.rspec_ran]
    failed = [
        result for result in results
        if result.rspec_failures
        or any(issue.severity == "error" for issue in result.rspec_issues)
    ]
    tests = sum(result.rspec_tests for result in ran)
    failures = sum(result.rspec_failures for result in ran)
    skipped = sum(result.rspec_skipped for result in ran)
    status = (
        "fail" if failed
        else "pass" if any(result.rspec_tests for result in ran)
        else "empty" if ran
        else "skipped"
    )
    return {
        "status": status,
        "targets_with_tests": len(ran),
        "tests": tests,
        "failures": failures,
        "skipped": skipped,
        "targets": [
            {
                "name": result.target.name,
                "path": result.target.display_path,
                "status": result.rspec_status,
                "ran": result.rspec_ran,
                "tests": result.rspec_tests,
                "failures": result.rspec_failures,
                "skipped": result.rspec_skipped,
                "exit_code": result.rspec_exit_code,
                "duration_seconds": round(result.rspec_duration, 3),
                "skip_reason": result.rspec_skip_reason,
                "issues": [dataclasses.asdict(issue) for issue in result.rspec_issues],
            }
            for result in results
        ],
    }
