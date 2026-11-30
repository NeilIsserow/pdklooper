"""Temporary working copies and metadata preparation."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from .base import (
    ALWAYS_SKIP_DIRS,
    ModuleTarget,
    read_metadata,
    sanitize_module_name,
    valid_module_name,
)

DEFAULT_OS_SUPPORT = (
    ("Rocky", ("8", "9")),
    ("AlmaLinux", ("8", "9")),
    ("RedHat", ("8", "9")),
    ("Debian", ("11", "12")),
    ("Ubuntu", ("22.04", "24.04")),
    ("windows", ("2019", "2022")),
)


def default_os_support() -> list[dict]:
    """Return a fresh, P9-safe operatingsystem_support list."""
    return [
        {
            "operatingsystem": name,
            "operatingsystemrelease": list(releases),
        }
        for name, releases in DEFAULT_OS_SUPPORT
    ]


def default_metadata(module_basename: str, pdk_version: str) -> dict:
    return {
        "name": sanitize_module_name(module_basename),
        "version": "0.1.0",
        "author": "pdklooper",
        "summary": "Synthesized for PDK validation by pdklooper",
        "license": "Apache-2.0",
        "source": "",
        "dependencies": [],
        "operatingsystem_support": default_os_support(),
        "requirements": [
            {"name": "puppet", "version_requirement": ">= 7.0.0 < 10.0.0"}
        ],
        "pdk-version": pdk_version,
        "template-url": f"pdk-default#{pdk_version}",
    }


def ensure_metadata(
    workdir: Path,
    target: ModuleTarget,
    pdk_version: str,
    add_pdk_keys: bool = True,
) -> tuple[bool, str | None, list[str], dict]:
    """Make metadata.json acceptable to PDK in the temporary copy.

    Returns (changed, reason, notes, metadata).
    """
    notes: list[str] = []
    changed = False
    reasons: list[str] = []
    meta_path = workdir / "metadata.json"

    current_meta, current_error = read_metadata(workdir)
    if target.metadata_error:
        notes.append(target.metadata_error)
        changed = True
        reasons.append("invalid metadata.json")
    if current_error and current_error != target.metadata_error:
        notes.append(current_error)
        changed = True
        reasons.append("invalid metadata.json")

    if current_meta is None:
        metadata = default_metadata(target.abs_path.name, pdk_version)
        changed = True
        reasons.append("metadata.json was missing")
    else:
        metadata = dict(current_meta)

    original_name = metadata.get("name")
    if not valid_module_name(original_name):
        new_name = sanitize_module_name(target.abs_path.name)
        if original_name:
            notes.append(
                f"metadata.json name {original_name!r} is not a valid Puppet module "
                f"name; {new_name!r} was used in the temporary copy."
            )
        metadata["name"] = new_name
        changed = True
        reasons.append("module name was missing or invalid")

    if not metadata.get("version"):
        metadata["version"] = "0.1.0"
        changed = True
        reasons.append("version was missing")

    if add_pdk_keys:
        missing_keys = [key for key in ("pdk-version", "template-url") if key not in metadata]
        if missing_keys:
            metadata["pdk-version"] = pdk_version
            metadata["template-url"] = f"pdk-default#{pdk_version}"
            changed = True
            reasons.append("PDK metadata keys were missing")

    if changed or not meta_path.is_file():
        meta_path.write_text(
            json.dumps(metadata, indent=2) + "\n",
            encoding="utf-8",
        )

    reason = ", ".join(dict.fromkeys(reasons)) or None
    return changed, reason, notes, metadata


def make_ignore(source_root: Path, extra_skip_dirs: set[str] | None = None):
    extra_skip_dirs = extra_skip_dirs or set()

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        dir_path = Path(directory)
        for name in names:
            child = dir_path / name
            if child.is_symlink():
                try:
                    child.resolve().relative_to(source_root.resolve())
                except (ValueError, OSError):
                    ignored.add(name)
                continue
            if child.is_dir():
                if name in ALWAYS_SKIP_DIRS or name in extra_skip_dirs or name.startswith("."):
                    ignored.add(name)
                    continue
                try:
                    parts = child.relative_to(source_root).parts
                except ValueError:
                    parts = (name,)
                if len(parts) >= 2 and parts[0] in {"spec", "test"} and parts[1] == "fixtures":
                    ignored.add(name)
            # Hidden files such as .puppet-lint.rc and .rubocop.yml are kept.
        return ignored

    return ignore


def copy_tree(source: Path, destination: Path, extra_skip_dirs: set[str] | None = None) -> None:
    shutil.copytree(
        source,
        destination,
        symlinks=True,
        ignore=make_ignore(source, extra_skip_dirs),
    )


def prepare_module_copy(target: ModuleTarget, workdir: Path) -> None:
    copy_tree(
        target.abs_path,
        workdir,
        extra_skip_dirs={"modules", "site-modules", ".modules"},
    )


def prepare_root_copy(repo: Path, workdir: Path,
                      module_paths: set[Path], container_paths: set[Path]) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    skip_top = {path.relative_to(repo).parts[0] for path in module_paths if path != repo}
    skip_top |= {path.relative_to(repo).parts[0] for path in container_paths if path != repo}

    for entry in repo.iterdir():
        if entry.name in ALWAYS_SKIP_DIRS:
            continue
        if entry.name.startswith(".") and entry.is_dir():
            continue
        if entry.name in skip_top:
            continue

        destination = workdir / entry.name
        if entry.is_dir():
            copy_tree(entry, destination, extra_skip_dirs={"modules", "site-modules", ".modules"})
        elif entry.is_file():
            shutil.copy2(entry, destination, follow_symlinks=False)
