"""P9 toolchain and RSpec tooling preparation."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from .base import (
    APP_NAME,
    APP_ROOT,
    active_lines,
    version_tuple,
)
from .pdk import pdk_environment, run_process
from .prepare import default_os_support

TOOLCHAIN_MINIMUMS = {
    "puppet": "9.0.0",
    "puppet-lint": "5.1.0",
    "rubocop": "1.73.0",
    "rspec": "3.13.0",
    "rspec-puppet": "5.0.0",
    "puppetlabs_spec_helper": "9.0.0",
    "puppetlabs-syntax": "7.2.0",
    "metadata-json-lint": "4.3.0",
    "puppet-strings": "5.1.0",
    "puppet-blacksmith": "9.1.0",
    "voxpupuli-puppet-lint-plugins": "7.0.0",
    "rspec-puppet-facts": "5.4.0",
    "facter": "4.22.0",
    "bolt": "5.2.0",
}


P9_TOOLCHAIN_VERSIONS = {
    "ruby": "4.0.7",
    "puppet": "9.1.0",
    "facter": "4.22.0",
    "bolt": "5.2.0",
    "pdk": "4.0.1",
    "puppetlabs_spec_helper": "9.0.x",
    "puppetlabs-syntax": "7.2.x",
    "rspec-puppet": "5.0.x",
    "puppet-lint": "5.1.x",
    "rubocop": "1.73.x",
}


def ensure_p9_metadata(workdir: Path) -> list[str]:
    """Align metadata in the temporary copy for Puppet 9 RSpec runs."""
    notes: list[str] = []
    meta_path = workdir / "metadata.json"
    if not meta_path.is_file():
        return ["No metadata.json was available for the RSpec run."]
    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - leave invalid metadata for the report
        return ["metadata.json could not be parsed for the RSpec run."]

    requirements = metadata.get("requirements")
    if not isinstance(requirements, list):
        requirements = []
        metadata["requirements"] = requirements
    found = False
    for requirement in requirements:
        if isinstance(requirement, dict) and requirement.get("name") == "puppet":
            requirement["version_requirement"] = ">= 9.0.0 < 10.0.0"
            found = True
            break
    if not found:
        requirements.append({
            "name": "puppet",
            "version_requirement": ">= 9.0.0 < 10.0.0",
        })

    os_support = metadata.get("operatingsystem_support")
    if not isinstance(os_support, list) or not os_support:
        metadata["operatingsystem_support"] = default_os_support()
        notes.append(
            "metadata.json has no supported operating systems; the temporary "
            "RSpec copy uses a P9-safe default list so on_supported_os can run."
        )

    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return notes


def tooling_source_dir() -> Path:
    return APP_ROOT / "tooling"


def ensure_p9_tooling(workdir: Path) -> list[str]:
    """Make a temp copy use the P9-ready gem/Rake/spec toolchain."""
    notes: list[str] = []
    source = tooling_source_dir()
    if not source.is_dir():
        return ["P9 tooling bundle is missing from the app."]

    for name in (
        "Gemfile", "Rakefile", ".rubocop.yml", ".puppet-lint.rc",
        ".fixtures.yml", ".ruby-version",
    ):
        destination = workdir / name
        if not destination.exists() and (source / name).is_file():
            shutil.copy2(source / name, destination)
            notes.append(f"added P9 {name}")
    spec_helper = workdir / "spec" / "spec_helper.rb"
    if not spec_helper.exists() and (source / "spec" / "spec_helper.rb").is_file():
        spec_helper.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / "spec" / "spec_helper.rb", spec_helper)
        notes.append("added P9 spec/spec_helper.rb")
    default_facts = workdir / "spec" / "default_facts.yml"
    if not default_facts.exists() and (source / "spec" / "default_facts.yml").is_file():
        default_facts.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / "spec" / "default_facts.yml", default_facts)
        notes.append("added P9 spec/default_facts.yml")

    gemfile = workdir / "Gemfile"
    if gemfile.is_file():
        original = gemfile.read_text(encoding="utf-8", errors="replace")
        text = original
        # The Puppet 8 gem was renamed for Puppet 9.
        text = re.sub(
            r"gem\s+(['\"])puppet-syntax\1",
            r"gem \1puppetlabs-syntax\1",
            text,
        )
        for gem_name, new_version in (
            ("puppet", "~> 9.0"),
            ("facter", "~> 4.22"),
            ("bolt", "~> 5.2"),
            ("puppetlabs_spec_helper", "~> 9.0"),
            ("puppet-strings", "~> 5.1"),
            ("puppet-blacksmith", "~> 9.1"),
            ("voxpupuli-puppet-lint-plugins", "~> 7.0"),
            ("rspec-puppet-facts", "~> 5.4"),
            ("metadata-json-lint", "~> 4.3"),
            ("puppet_litmus", "~> 2.8"),
            ("serverspec", "~> 2.43"),
            ("rspec-puppet", "~> 5.0"),
            ("puppetlabs-syntax", "~> 7.2"),
        ):
            text = re.sub(
                r"(gem\s+['\"]" + re.escape(gem_name) + r"['\"]\s*,\s*)['\"][^'\"]+['\"]",
                r"\g<1>'" + new_version + r"'",
                text,
            )
        text = re.sub(
            r"^(\s*ruby\s+)['\"][^'\"]+['\"]",
            r"\g<1>'>= 4.0.0'",
            text,
            flags=re.MULTILINE,
        )
        active = active_lines(text)
        # puppetlabs_spec_helper 9.x depends on puppetlabs-syntax, so adding
        # the spec helper also gives the Rakefile its syntax tasks. The
        # generated spec_helper.rb also loads rspec-puppet-facts directly.
        for gem_name, new_version in (
            ("puppetlabs_spec_helper", "~> 9.0"),
            ("rspec-puppet-facts", "~> 5.4"),
        ):
            active = active_lines(text)
            if not re.search(
                r"gem\s+['\"]" + re.escape(gem_name) + r"['\"]", active
            ):
                text = (
                    text.rstrip()
                    + f"\ngem '{gem_name}', '{new_version}', require: false\n"
                )
        if text != original:
            gemfile.write_text(text, encoding="utf-8")
            lockfile = workdir / "Gemfile.lock"
            if lockfile.is_file():
                lockfile.unlink()
                notes.append("removed Gemfile.lock so P9 versions can resolve")
            notes.append("patched Gemfile for Puppet 9")

    rakefile = workdir / "Rakefile"
    if rakefile.is_file():
        text = rakefile.read_text(encoding="utf-8", errors="replace")
        patched = re.sub(
            r"^(\s*require\s+['\"])puppet-syntax/tasks/puppet-syntax(['\"])",
            r"\g<1>puppetlabs-syntax/tasks/puppetlabs-syntax\2",
            text,
            flags=re.MULTILINE,
        )
        active = active_lines(patched)
        missing_requires = []
        if "puppetlabs_spec_helper/rake_tasks" not in active:
            missing_requires.append("require 'puppetlabs_spec_helper/rake_tasks'")
        if "puppetlabs-syntax/tasks/puppetlabs-syntax" not in active:
            missing_requires.append("require 'puppetlabs-syntax/tasks/puppetlabs-syntax'")
        if missing_requires:
            patched = "\n".join(missing_requires) + "\n" + patched
        if patched != text:
            rakefile.write_text(patched, encoding="utf-8")
            notes.append("patched Rakefile for Puppet 9 spec/lint tasks")

    ruby_version_file = workdir / ".ruby-version"
    if ruby_version_file.is_file():
        current = ruby_version_file.read_text(
            encoding="utf-8", errors="replace"
        ).strip()
        if current != "4.0.7":
            ruby_version_file.write_text("4.0.7\n", encoding="utf-8")
            notes.append("updated .ruby-version to 4.0.7")

    rubocop = workdir / ".rubocop.yml"
    if rubocop.is_file():
        text = rubocop.read_text(encoding="utf-8", errors="replace")
        patched = re.sub(r"^(\s*TargetRubyVersion:\s*).*$", r"\g<1>3.4", text, flags=re.MULTILINE)
        if patched != text:
            rubocop.write_text(patched, encoding="utf-8")
            notes.append("patched .rubocop.yml to TargetRubyVersion 3.4")

    return notes


def ensure_toolchain(mode: str, pdk_bin: str, timeout: int) -> dict:
    """Check, and optionally download, the P9 lint/RSpec toolchain."""
    status = {
        "mode": mode,
        "status": "skipped",
        "checked": False,
        "install_attempted": False,
        "install_success": False,
        "versions": {},
        "missing": [],
        "outdated": [],
        "notes": [],
        "output": "",
    }
    if mode == "never":
        status["notes"].append("Toolchain ensure disabled by --tooling-ensure never.")
        return status

    source = tooling_source_dir()
    if not source.is_dir():
        status["status"] = "error"
        status["notes"].append("tooling/ directory is missing from the app.")
        return status

    work = Path(tempfile.mkdtemp(prefix=f"{APP_NAME}-toolchain-"))
    try:
        for item in source.iterdir():
            destination = work / item.name
            if item.is_dir():
                shutil.copytree(item, destination)
            else:
                shutil.copy2(item, destination)

        metadata = work / "metadata.json"
        if not metadata.is_file():
            metadata.write_text(json.dumps({
                "name": "pdklooper-tooling",
                "version": "0.1.0",
                "author": "pdklooper",
                "summary": "Puppet 9 ready lint and RSpec tooling",
                "license": "Apache-2.0",
                "source": "",
                "dependencies": [],
                "requirements": [
                    {"name": "puppet", "version_requirement": ">= 9.0.0 < 10.0.0"}
                ],
                "pdk-version": "4.0.1",
                "template-url": "pdk-default#4.0.1",
            }, indent=2) + "\n", encoding="utf-8")

        env = pdk_environment()
        env["BUNDLE_WITHOUT"] = "system_tests"
        env["BUNDLE_JOBS"] = "4"

        check_code, check_out, check_err, check_error = run_process(
            [pdk_bin, "bundle", "check"],
            cwd=work,
            env=env,
            timeout=120,
        )
        status["checked"] = True
        status["output"] = (check_out + "\n" + check_err).strip()[:4000]
        installed = check_code == 0 and not check_error

        if not installed and mode in {"auto", "install"}:
            status["install_attempted"] = True
            install_code, install_out, install_err, install_error = run_process(
                [pdk_bin, "bundle", "install"],
                cwd=work,
                env=env,
                timeout=max(timeout, 600),
            )
            status["install_success"] = install_code == 0 and not install_error
            status["output"] = (install_out + "\n" + install_err).strip()[:4000]
            if install_error:
                status["notes"].append(f"Toolchain install did not complete: {install_error}")
            elif status["install_success"]:
                status["notes"].append("Downloaded/installed the P9 lint/RSpec toolchain.")
            else:
                status["notes"].append(
                    "Toolchain install exited with code "
                    f"{install_code}; see the captured output."
                )
            if status["install_success"]:
                check_code, check_out, check_err, check_error = run_process(
                    [pdk_bin, "bundle", "check"],
                    cwd=work,
                    env=env,
                    timeout=120,
                )
                installed = check_code == 0 and not check_error
        elif not installed and mode == "check":
            status["notes"].append("Toolchain is incomplete; run with --tooling-ensure auto/install to download it.")

        version_script = (
            "require 'bundler'; "
            "specs = Bundler.load.specs.each_with_object({}) { |s, h| h[s.name] = s.version.to_s }; "
            "names = %w[puppet puppet-lint rubocop rspec rspec-puppet "
            "puppetlabs_spec_helper puppetlabs-syntax metadata-json-lint "
            "puppet-strings puppet-blacksmith voxpupuli-puppet-lint-plugins "
            "rspec-puppet-facts facter bolt]; "
            "names.each { |n| puts \"#{n}=#{specs[n]}\" if specs[n] }"
        )
        version_code, version_out, version_err, version_error = run_process(
            [pdk_bin, "bundle", "exec", "ruby", "-e", version_script],
            cwd=work,
            env=env,
            timeout=120,
        )
        if version_code == 0 and not version_error:
            for line in version_out.splitlines():
                if "=" in line:
                    name, version = line.split("=", 1)
                    status["versions"][name.strip()] = version.strip()
        else:
            status["notes"].append(
                "Could not read installed tool versions: "
                + (version_error or version_err.strip()[:500])
            )

        for name, minimum in TOOLCHAIN_MINIMUMS.items():
            found = status["versions"].get(name)
            if not found:
                status["missing"].append(name)
            elif version_tuple(found) < version_tuple(minimum):
                status["outdated"].append(name)

        if status["missing"] or status["outdated"] or not installed:
            status["status"] = "missing" if status["missing"] else "outdated"
        else:
            status["status"] = "current"
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return status


def has_rspec_specs(workdir: Path) -> bool:
    spec_dir = workdir / "spec"
    if not spec_dir.is_dir():
        return False
    return next(spec_dir.rglob("*_spec.rb"), None) is not None


def write_tooling_bundle(output_dir: Path) -> dict:
    source = tooling_source_dir()
    files: list[str] = []
    if source.is_dir():
        output_dir.mkdir(parents=True, exist_ok=True)
        for path in source.rglob("*"):
            if path.is_file():
                destination = output_dir / path.relative_to(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
                files.append(destination.relative_to(output_dir).as_posix())
    return {
        "directory": str(output_dir),
        "files": sorted(files),
        "versions": dict(P9_TOOLCHAIN_VERSIONS),
    }
