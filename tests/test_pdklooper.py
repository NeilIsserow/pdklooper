"""Unit tests for pdklooper's pure analysis helpers.

Run with:

    python3 -m unittest discover -s tests -v

The tests deliberately do not invoke PDK, network access, or the analysed
repository. Everything runs against temporary trees and fixture strings.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("pdklooper_under_test", ROOT / "pdklooper.py")
pl = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = pl
assert _SPEC.loader is not None
_SPEC.loader.exec_module(pl)



def make_target(
    path: Path,
    *,
    name: str = "me-test",
    kind: str = "module",
    metadata: dict | None = None,
    metadata_error: str | None = None,
    pdk_compatible: bool = False,
    is_root: bool = False,
) -> "pl.ModuleTarget":
    return pl.ModuleTarget(
        name=name,
        rel_path="." if is_root else path.name,
        abs_path=path,
        kind=kind,
        source="test",
        has_metadata=metadata is not None,
        metadata=metadata,
        metadata_error=metadata_error,
        pdk_compatible=pdk_compatible,
        is_root=is_root,
    )


def make_result(
    target: "pl.ModuleTarget",
    *,
    rspec_ran: bool = False,
    rspec_tests: int = 0,
    rspec_failures: int = 0,
    rspec_issues: list | None = None,
    rspec_skip_reason: str | None = None,
) -> "pl.ValidationResult":
    return pl.ValidationResult(
        target=target,
        status="pass",
        issues=[],
        notes=[],
        initialized=False,
        init_reason=None,
        stdout="",
        stderr="",
        exit_code=0,
        duration=0.0,
        files_checked=0,
        tests_run=0,
        skipped=0,
        rspec_ran=rspec_ran,
        rspec_tests=rspec_tests,
        rspec_failures=rspec_failures,
        rspec_issues=rspec_issues or [],
        rspec_skip_reason=rspec_skip_reason,
    )


class ConstraintTests(unittest.TestCase):
    def test_puppet9_constraints(self) -> None:
        cases = {
            ">= 7.0.0 < 10.0.0": True,
            ">= 8.0.0": True,
            ">= 10.0.0": False,
            "< 9.0.0": False,
            "< 9.1": True,
            "< 9.0.1": True,
            "<= 9.0.0": True,
            "<= 8.0.0": False,
            "~> 8.0": False,
            "~> 9.0": True,
            "8.x": False,
            ">= 4.0.0 < 5.0.0": False,
            "9.0.0": True,
            "~> 8.0 || ~> 9.0": True,
            "!= 9.0.0": True,
            ">= 7.24 < 9.0.0": False,
        }
        for constraint, expected in cases.items():
            with self.subTest(constraint=constraint):
                self.assertIs(pl.constraint_allows_major(constraint, 9), expected)

    def test_ruby4_constraints(self) -> None:
        cases = {
            "3.2.2": False,
            "4.0.7": True,
            "~> 3.4": False,
            "~> 4.0": True,
            ">= 4.0.0": True,
            ">= 5.0.0": False,
            "< 4.0.0": False,
            "< 4.1": True,
            ">= 3.2, < 4.0": False,
        }
        for constraint, expected in cases.items():
            with self.subTest(constraint=constraint):
                self.assertIs(pl.constraint_allows_major(constraint, 4), expected)

    def test_unknown_constructions_return_none(self) -> None:
        self.assertIsNone(pl.constraint_allows_major("", 9))
        self.assertIsNone(pl.constraint_allows_major(None, 9))
        self.assertIsNone(pl.constraint_allows_major("latest", 9))


class MetadataAndDiscoveryTests(unittest.TestCase):
    def test_module_names_are_safe(self) -> None:
        self.assertTrue(pl.valid_module_name("puppetlabs-stdlib"))
        self.assertFalse(pl.valid_module_name("stdlib"))
        self.assertFalse(pl.valid_module_name("puppetlabs-std-lib"))
        self.assertRegex(pl.sanitize_module_name("My Module!"), r"^pdklooper-my_module$")

    def test_default_metadata_is_p9_safe(self) -> None:
        metadata = pl.default_metadata("my_module", "4.0.1")
        self.assertEqual(metadata["name"], "pdklooper-my_module")
        self.assertEqual(metadata["pdk-version"], "4.0.1")
        self.assertIn("operatingsystem_support", metadata)

        removed = pl.P9_REMOVED_OS_CASEFOLD
        for item in metadata["operatingsystem_support"]:
            name = item["operatingsystem"].casefold()
            blocked = removed.get(name, set())
            for release in item["operatingsystemrelease"]:
                self.assertNotIn(str(release), blocked)

    def test_default_os_support_returns_fresh_objects(self) -> None:
        first = pl.default_os_support()
        first[0]["operatingsystemrelease"].append("99")
        second = pl.default_os_support()
        self.assertNotIn("99", second[0]["operatingsystemrelease"])

    def test_discovery_skips_spec_fixture_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "control-repo"
            (repo / "manifests").mkdir(parents=True)
            (repo / "manifests" / "site.pp").write_text("node default {}\n")
            (repo / "environment.conf").write_text("modulepath = site-modules\n")

            module = repo / "site-modules" / "profile"
            (module / "manifests").mkdir(parents=True)
            (module / "manifests" / "init.pp").write_text("class profile {}\n")
            (module / "metadata.json").write_text(json.dumps({"name": "me-profile"}))
            (repo / "site-modules" / "metadata.json").write_text(
                json.dumps({"name": "me-site"})
            )

            fixture = module / "spec" / "fixtures" / "modules" / "stdlib"
            (fixture / "manifests").mkdir(parents=True)
            (fixture / "manifests" / "init.pp").write_text("class stdlib {}\n")
            (fixture / "metadata.json").write_text(json.dumps({"name": "me-stdlib"}))

            test_module = repo / "test" / "fixtures" / "modules" / "apt"
            (test_module / "manifests").mkdir(parents=True)
            (test_module / "metadata.json").write_text(json.dumps({"name": "me-apt"}))

            targets, module_paths, containers = pl.discover_targets(repo, ())
            paths = {target.rel_path for target in targets}
            self.assertIn(".", paths)
            self.assertIn("site-modules/profile", paths)
            self.assertNotIn("site-modules/profile/spec/fixtures/modules/stdlib", paths)
            self.assertNotIn("test/fixtures/modules/apt", paths)
            self.assertEqual(
                {path.relative_to(repo).as_posix() for path in module_paths},
                {".", "site-modules/profile"},
            )
            self.assertIn(repo / "site-modules", containers)

    def test_walk_files_handles_hidden_and_spec_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")
            (repo / "spec" / "fixtures").mkdir(parents=True)
            (repo / "spec" / "fixtures" / "x.pp").write_text("class x {}\n")
            (repo / "spec" / "unit").mkdir(parents=True)
            (repo / "spec" / "unit" / "y.pp").write_text("class y {}\n")
            (repo / "manifests").mkdir()
            (repo / "manifests" / "init.pp").write_text("class x {}\n")

            normal = {path.relative_to(repo).as_posix() for path in pl.walk_files(repo)}
            hidden = {
                path.relative_to(repo).as_posix()
                for path in pl.walk_files(repo, include_hidden=True)
            }
            hidden_spec = {
                path.relative_to(repo).as_posix()
                for path in pl.walk_files(
                    repo, skip_spec=True, include_hidden=True
                )
            }
            self.assertNotIn(".github/workflows/ci.yml", normal)
            self.assertIn(".github/workflows/ci.yml", hidden)
            self.assertNotIn("spec/fixtures/x.pp", hidden)
            self.assertIn("spec/unit/y.pp", hidden)
            self.assertNotIn("spec/unit/y.pp", hidden_spec)


class MetadataJsonTests(unittest.TestCase):
    def test_parse_environment_conf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "environment.conf").write_text(
                "# comment\n"
                "modulepath = 'site-modules:modules'\n"
                "manifest = site.pp\n"
                "config_version = scripts/version.sh $environment\n"
            )
            parsed = pl.parse_environment_conf(repo)
            self.assertEqual(parsed["modulepath"], "site-modules:modules")
            self.assertEqual(parsed["manifest"], "site.pp")
            self.assertEqual(parsed["config_version"], "scripts/version.sh $environment")

    def test_parse_puppetfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Puppetfile"
            path.write_text(
                textwrap.dedent(
                    """\
                    forge 'https://forge.puppet.com'

                    mod 'puppetlabs-stdlib', '9.0.0'
                    mod 'puppetlabs-apt', :latest
                    mod 'apache',
                      :git => 'https://github.com/puppetlabs/puppetlabs-apache',
                      :branch => 'main'
                    mod 'local', :path => '../local'
                    mod 'unpinned-git',
                      :git => 'https://example.invalid/repo.git'
                    """
                )
            )
            modules = {item.name: item for item in pl.parse_puppetfile(path)}
            self.assertEqual(modules["puppetlabs-stdlib"].version, "9.0.0")
            self.assertEqual(modules["puppetlabs-stdlib"].source, "forge")
            self.assertFalse(modules["puppetlabs-stdlib"].unpinned)

            self.assertEqual(modules["puppetlabs-apt"].source, "forge")
            self.assertTrue(modules["puppetlabs-apt"].unpinned)

            self.assertEqual(modules["apache"].source, "git")
            self.assertFalse(modules["apache"].unpinned)
            self.assertEqual(modules["local"].source, "path")
            self.assertFalse(modules["local"].unpinned)
            self.assertTrue(modules["unpinned-git"].unpinned)
            self.assertGreater(modules["puppetlabs-stdlib"].line or 0, 0)

    def test_parse_hiera_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hiera.yaml"
            path.write_text(
                textwrap.dedent(
                    """\
                    version: 5
                    defaults:
                      datadir: data
                    hierarchy:
                      - name: Role
                        path: "roles/%{facts.role}.yaml"
                      - name: Common
                        path: common.yaml
                    """
                )
            )
            version, datadir, hierarchy = pl.parse_hiera_config(path)
            self.assertEqual(version, "5")
            self.assertEqual(datadir, "data")
            self.assertEqual(
                hierarchy,
                [
                    {"name": "Role", "path": "roles/%{facts.role}.yaml"},
                    {"name": "Common", "path": "common.yaml"},
                ],
            )

    def test_parse_hiera_config_fallback_without_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hiera.yaml"
            path.write_text(
                "version: 5\n"
                "datadir: data\n"
                "hierarchy:\n"
                "  - name: Role\n"
                "    path: roles/%{facts.role}.yaml\n"
            )
            with mock.patch.dict(sys.modules, {"yaml": None}):
                version, datadir, hierarchy = pl.parse_hiera_config(path)
            self.assertEqual(version, "5")
            self.assertEqual(datadir, "data")
            self.assertEqual(hierarchy, [{"name": "Role", "path": "roles/%{facts.role}.yaml"}])


class ToolingPreparationTests(unittest.TestCase):
    def test_ensure_p9_metadata_adds_requirement_and_os_support(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "metadata.json").write_text(
                json.dumps(
                    {
                        "name": "me-test",
                        "version": "0.1.0",
                        "dependencies": [],
                        "operatingsystem_support": [],
                        "requirements": [
                            {"name": "puppet", "version_requirement": "~> 8.0"}
                        ],
                    }
                )
            )
            notes = pl.ensure_p9_metadata(path)
            metadata = json.loads((path / "metadata.json").read_text())
            self.assertEqual(
                metadata["requirements"][0]["version_requirement"],
                ">= 9.0.0 < 10.0.0",
            )
            self.assertTrue(metadata["operatingsystem_support"])
            self.assertTrue(any("supported operating systems" in note for note in notes))

    def test_ensure_p9_tooling_patches_old_gemfile_and_drops_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "Gemfile").write_text(
                "source 'https://rubygems.org'\n"
                "ruby '3.2'\n"
                "gem 'puppet', '~> 8.0'\n"
                "gem 'puppet-syntax', '~> 3.0'\n"
            )
            (path / "Gemfile.lock").write_text("stale\n")
            (path / ".ruby-version").write_text("3.2.2\n")
            (path / "Rakefile").write_text(
                "require 'puppet-syntax/tasks/puppet-syntax'\n"
            )

            notes = pl.ensure_p9_tooling(path)
            gemfile = (path / "Gemfile").read_text()
            rakefile = (path / "Rakefile").read_text()
            self.assertIn("ruby '>= 4.0.0'", gemfile)
            self.assertIn("'~> 9.0'", gemfile)
            self.assertIn("puppetlabs-syntax", gemfile)
            self.assertIn("rspec-puppet-facts", gemfile)
            self.assertIn("puppetlabs-syntax/tasks/puppetlabs-syntax", rakefile)
            self.assertEqual((path / ".ruby-version").read_text().strip(), "4.0.7")
            self.assertFalse((path / "Gemfile.lock").exists())
            self.assertTrue(any("Gemfile.lock" in note for note in notes))


class ParsingTests(unittest.TestCase):
    def test_locations(self) -> None:
        self.assertEqual(
            pl.parse_location("manifests/init.pp:3:4"),
            ("manifests/init.pp", 3, 4),
        )
        self.assertEqual(
            pl.parse_location("manifests/init.pp:3"),
            ("manifests/init.pp", 3, None),
        )
        self.assertEqual(
            pl.parse_location("parameter in x (file: /tmp/x.pp, line: 2, column: 10)"),
            ("/tmp/x.pp", 2, 10),
        )
        self.assertEqual(pl.parse_location(""), (None, None, None))
        self.assertEqual(
            pl.parse_location_from_text("oops (manifests/init.pp:7:9)"),
            ("manifests/init.pp", 7, 9),
        )

    def test_text_output_and_versions(self) -> None:
        stdout = ""
        stderr = (
            "pdk (INFO): Using Ruby 4.0.7\n"
            "pdk (INFO): Using Puppet 9.1.0\n"
            "pdk (ERROR): puppet-lint: trailing whitespace (manifests/init.pp:4:1)\n"
            "pdk (WARNING): something (manifests/init.pp:5:2)\n"
        )
        self.assertEqual(pl.version_from_output(stdout, stderr), ("4.0.7", "9.1.0"))
        issues = pl.parse_text_output(stdout, stderr)
        self.assertEqual([issue.severity for issue in issues], ["error", "warning"])
        self.assertEqual(issues[0].file, "manifests/init.pp")
        self.assertEqual(issues[0].line, 4)

    def test_comment_and_constraint_helpers(self) -> None:
        text = textwrap.dedent(
            """\
            source "https://rubygems.org"
            ruby ">= 3.2", "< 4.0"
            # gem "puppet", "~> 7.0"
            gem "puppet", ">= 7.0", "< 9.0", require: false
            gem "puppetlabs_spec_helper"
            gem "puppet-syntax"
            """
        )
        active = pl.active_lines(text)
        self.assertNotIn("# gem", active)
        self.assertEqual(pl.ruby_directive_constraint(active), ">= 3.2, < 4.0")
        self.assertEqual(pl.dependency_constraint(active, "puppet"), ">= 7.0, < 9.0")
        self.assertIsNone(pl.dependency_constraint(active, "puppetlabs_spec_helper"))
        self.assertTrue(pl.has_dependency(active, "puppetlabs_spec_helper"))
        self.assertTrue(pl.has_dependency(active, "puppet-syntax"))

    def test_gemspec_helpers(self) -> None:
        text = textwrap.dedent(
            """\
            Gem::Specification.new do |spec|
              spec.required_ruby_version = ">= 3.2", "< 4.0"
              spec.add_runtime_dependency "puppet", ">= 7", "< 9"
              spec.add_development_dependency("metadata-json-lint", "~> 4.0")
            end
            """
        )
        self.assertEqual(pl.required_ruby_constraint(text), ">= 3.2, < 4.0")
        self.assertEqual(pl.dependency_constraint(text, "puppet"), ">= 7, < 9")
        self.assertEqual(
            pl.dependency_constraint(text, "metadata-json-lint"), "~> 4.0"
        )


class JUnitTests(unittest.TestCase):
    def test_pdk_junit(self) -> None:
        xml = textwrap.dedent(
            """\
            <?xml version="1.0"?>
            <testsuites>
              <testsuite name="puppet-lint">
                <testcase classname="puppet-lint.trailing_whitespace" name="manifests/init.pp:3:1">
                  <failure type="error" message="trailing whitespace">detail</failure>
                </testcase>
                <testcase classname="puppet-lint.style" name="Puppetfile:1:1">
                  <failure type="convention" message="style issue"/>
                </testcase>
                <testcase classname="puppet-lint" name="clean.pp">
                  <skipped/>
                </testcase>
              </testsuite>
            </testsuites>
            """
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pdk.xml"
            path.write_text(xml)
            issues, files, tests, skipped = pl.parse_junit(path)
        self.assertEqual(tests, 3)
        self.assertEqual(skipped, 1)
        self.assertEqual(len(issues), 2)
        self.assertEqual(issues[0].severity, "error")
        self.assertEqual(issues[0].rule, "trailing_whitespace")
        self.assertEqual(issues[0].file, "manifests/init.pp")
        self.assertEqual(issues[1].severity, "convention")
        self.assertIn("manifests/init.pp", files)
        self.assertIn("Puppetfile", files)

    def test_rspec_junit_separates_coverage(self) -> None:
        xml = textwrap.dedent(
            """\
            <?xml version="1.0"?>
            <testsuites>
              <testsuite name="rspec">
                <testcase classname="RSpec::Puppet::Coverage" name="coverage">
                  <failure type="error" message="0% coverage"/>
                </testcase>
                <testcase classname="rspec.Code coverage must cover at least 0% of resources" name="coverage.rb:218">
                  <failure type="error" message="coverage threshold"/>
                </testcase>
                <testcase classname="spec example" name="./spec/classes/init_spec.rb:10">
                  <failure type="error" message="failed to compile"/>
                </testcase>
              </testsuite>
            </testsuites>
            """
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rspec.xml"
            path.write_text(xml)
            issues, tests, failures, skipped = pl.parse_rspec_junit(path)
        self.assertEqual(tests, 1)
        self.assertEqual(failures, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(issues), 3)
        self.assertEqual([issue.rule for issue in issues], ["coverage", "coverage", "spec example"])
        self.assertEqual(issues[0].severity, "warning")
        self.assertEqual(issues[1].severity, "warning")
        self.assertEqual(issues[2].severity, "error")


class P9CheckTests(unittest.TestCase):
    def test_metadata_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            metadata = {
                "name": "me-test",
                "version": "0.1.0",
                "dependencies": [],
                "operatingsystem_support": [
                    {"operatingsystem": "windows", "operatingsystemrelease": ["10"]},
                    {"operatingsystem": "Ubuntu", "operatingsystemrelease": ["22.04"]},
                ],
                "requirements": [
                    {"name": "puppet", "version_requirement": ">= 10.0.0"}
                ],
                "pdk-version": "4.0.1",
            }
            target = make_target(path, metadata=metadata, pdk_compatible=True)
            findings: list = []
            seen: set = set()
            pl.check_p9_metadata(target, findings, seen)
            checks = {finding.check: finding for finding in findings}
            self.assertEqual(checks["puppet-requirement"].severity, "error")
            self.assertEqual(checks["removed-os"].severity, "warning")
            self.assertIn("windows 10", checks["removed-os"].message)

    def test_metadata_missing_os_is_informational(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            metadata = {
                "name": "me-test",
                "version": "0.1.0",
                "dependencies": [],
                "operatingsystem_support": [],
                "requirements": [
                    {"name": "puppet", "version_requirement": ">= 9.0.0 < 10.0.0"}
                ],
                "pdk-version": "4.0.1",
            }
            target = make_target(Path(tmp), metadata=metadata, pdk_compatible=True)
            findings: list = []
            pl.check_p9_metadata(target, findings, set())
            os_support = [f for f in findings if f.check == "os-support"]
            self.assertEqual(len(os_support), 1)
            self.assertEqual(os_support[0].severity, "info")

    def test_gemfile_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "Gemfile").write_text(
                textwrap.dedent(
                    """\
                    source "https://rubygems.org"
                    # gem "puppet", "~> 7.0"
                    gem "puppet", ">= 7.0", "< 9.0"
                    gem "puppetlabs_spec_helper", "~> 9.0"
                    gem "puppet-syntax"
                    """
                )
            )
            (path / ".ruby-version").write_text("3.2.2\n")
            target = make_target(path, is_root=True)
            findings: list = []
            pl.check_p9_gemfile(target, findings, set())
            by_check = {}
            for finding in findings:
                by_check.setdefault(finding.check, []).append(finding)

            self.assertFalse(
                any(f.message.startswith("Gemfile pins puppet '~> 7.0'") for f in findings)
            )
            self.assertEqual(by_check["puppet-gem-version"][0].severity, "error")
            self.assertEqual(by_check["puppet-syntax-gem"][0].severity, "error")
            self.assertEqual(by_check["ruby-version"][0].file, ".ruby-version")

    def test_rakefile_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "Rakefile").write_text(
                "# require 'puppet-syntax/tasks/puppet-syntax'\n"
                "require 'puppetlabs-syntax/tasks/puppetlabs-syntax'\n"
            )
            target = make_target(path)
            findings: list = []
            pl.check_p9_rakefile(target, findings, set())
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0].check, "rakefile-puppet-syntax")
            self.assertEqual(findings[0].severity, "pass")

    def test_rubocop_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / ".rubocop.yml").write_text("AllCops:\n  TargetRubyVersion: 4.0\n")
            target = make_target(path)
            findings: list = []
            pl.check_p9_rubocop(target, findings, set())
            self.assertEqual(findings[0].check, "rubocop-ruby-version")
            self.assertEqual(findings[0].severity, "warning")

    def test_source_scan_limits_data_file_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "manifests").mkdir()
            (repo / "manifests" / "init.pp").write_text(
                "class test {\n"
                "  $x = deferred('foo')\n"
                "}\n"
            )
            (repo / "lib").mkdir()
            (repo / "lib" / "test.rb").write_text(
                "open('|ls')\n"
                "OpenSSL::Digest::SHA1.new\n"
                "File.exists?('x')\n"
            )
            (repo / "data").mkdir()
            (repo / "data" / "common.yaml").write_text(
                "sha1: not-code\n"
                "encoding_note: Encoding.default_external\n"
            )
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "ci.yml").write_text(
                "jobs:\n  test:\n    strategy:\n      matrix:\n        ruby-version: ['3.2']\n"
            )

            target = make_target(repo, is_root=True)
            findings: list = []
            pl.scan_p9_source(repo, [target], findings, set())
            checks = [finding.check for finding in findings]
            self.assertIn("deferred-usage", checks)
            self.assertIn("kernel-open-pipe", checks)
            self.assertIn("sha1-usage", checks)
            self.assertIn("removed-ruby-api", checks)
            self.assertIn("ci-ruby-version", checks)
            self.assertIn("legacy-encoding", checks)
            # A Hiera key named sha1 must not be treated as Ruby SHA-1 usage.
            self.assertEqual(
                sum(1 for finding in findings if finding.check == "sha1-usage"), 1
            )
            self.assertTrue(
                all(
                    finding.file != "data/common.yaml"
                    for finding in findings
                    if finding.check == "sha1-usage"
                )
            )


class ReportAndStatusTests(unittest.TestCase):
    def test_markdown_helpers(self) -> None:
        self.assertEqual(pl.md_cell("a|b\nc"), "a\\|b c")
        table = pl.md_table(["A", "B"], [["x|y", 1]])
        self.assertIn("| A | B |", table)
        self.assertIn("| --- | --- |", table)
        self.assertIn("x\\|y", table)

    def test_result_status(self) -> None:
        self.assertEqual(pl.result_status(0, 0, 0), "pass")
        self.assertEqual(pl.result_status(0, 0, 1), "review")
        self.assertEqual(pl.result_status(0, 1, 0), "warn")
        self.assertEqual(pl.result_status(1, 0, 0), "fail")

    def test_p9_summary(self) -> None:
        findings = [
            pl.P9Finding("error", "Toolchain", "x", None, None, "bad"),
            pl.P9Finding("warning", "Toolchain", "y", None, None, "warn"),
            pl.P9Finding("pass", "Toolchain", "z", None, None, "ok"),
        ]
        summary = pl.summarise_p9(findings)
        self.assertEqual(summary["status"], "fail")
        self.assertEqual(summary["counts"], {"error": 1, "warning": 1, "info": 0, "pass": 1})

    def test_rspec_status_includes_run_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = make_target(Path(tmp))
            error = pl.Issue("error", "rspec", "run", None, None, None, "failed")
            result = make_result(
                target, rspec_ran=False, rspec_issues=[error]
            )
            self.assertEqual(result.rspec_status, "fail")
            summary = pl.build_rspec_summary([result])
            self.assertEqual(summary["status"], "fail")

    def test_rspec_status_without_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = make_target(Path(tmp))
            result = make_result(
                target,
                rspec_ran=True,
                rspec_tests=0,
                rspec_skip_reason="All RSpec examples were filtered out.",
            )
            self.assertEqual(result.rspec_status, "empty")


if __name__ == "__main__":
    unittest.main()
