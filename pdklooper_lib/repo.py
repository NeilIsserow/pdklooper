"""Repository parsing, inventory and target discovery."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .base import (
    ModuleTarget,
    PuppetfileModule,
    RepoContext,
    ValidationResult,
    has_strong_module_content,
    looks_like_module,
    read_metadata,
    rel_to,
    root_has_code,
    should_skip_dir,
    valid_module_name,
    walk_files,
)

CLASS_RE = re.compile(r"^[ \t]*class[ \t]+([A-Za-z0-9_:]+)", re.MULTILINE)


DEFINE_RE = re.compile(r"^[ \t]*define[ \t]+([A-Za-z0-9_:]+)", re.MULTILINE)


PLAN_RE = re.compile(r"^[ \t]*plan[ \t]+([A-Za-z0-9_:]+)", re.MULTILINE)


FUNCTION_RE = re.compile(r"^[ \t]*function[ \t]+([A-Za-z0-9_:]+)", re.MULTILINE)


def scan_inventory(root: Path) -> dict[str, list[str]]:
    """Onceover-style inventory of Puppet classes, types, plans and tasks."""
    inventory: dict[str, set[str]] = {
        "classes": set(),
        "defined_types": set(),
        "plans": set(),
        "tasks": set(),
        "functions": set(),
        "facts": set(),
    }

    for path in walk_files(root, skip_spec=True):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if path.suffix == ".pp":
            inventory["classes"].update(CLASS_RE.findall(text))
            inventory["defined_types"].update(DEFINE_RE.findall(text))
            inventory["plans"].update(PLAN_RE.findall(text))
            inventory["functions"].update(FUNCTION_RE.findall(text))

        try:
            parts = path.relative_to(root).parts
        except ValueError:
            parts = (path.name,)

        if "tasks" in parts:
            index = parts.index("tasks")
            task_parts = parts[index + 1:]
            if task_parts and task_parts[-1].endswith(".json"):
                name = "::".join(task_parts)[:-5]
                if name:
                    inventory["tasks"].add(name)

        if "facts.d" in parts:
            index = parts.index("facts.d")
            fact_parts = parts[index + 1:]
            if fact_parts:
                inventory["facts"].add("/".join(fact_parts))

    return {key: sorted(values) for key, values in inventory.items()}


def parse_environment_conf(repo: Path) -> dict[str, str]:
    path = repo / "environment.conf"
    if not path.is_file():
        return {}
    config: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return config
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([A-Za-z0-9_]+)\s*=\s*(.*)$", line)
        if match:
            value = match.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            config[match.group(1)] = value
    return config


def parse_puppetfile(path: Path) -> list[PuppetfileModule]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    matches = list(re.finditer(r"(?m)^[ \t]*mod[ \t]+", text))
    modules: list[PuppetfileModule] = []

    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = text[start:end]
        lines = block.splitlines()
        if not lines:
            continue
        first = re.match(r"^[ \t]*mod[ \t]+['\"]([^'\"]+)['\"](.*)$", lines[0])
        if not first:
            continue
        name = first.group(1)
        rest = "\n".join([first.group(2)] + lines[1:])
        rest_clean = "\n".join(line.split("#", 1)[0] for line in rest.splitlines())
        rest_lower = rest_clean.lower()

        version_match = re.search(r"['\"]([0-9][^'\"]*)['\"]", rest_clean)
        version = version_match.group(1) if version_match else None

        if re.search(r"(^|[\s,{])(:?git)\s*(=>|:)", rest_lower):
            source = "git"
        elif re.search(r"(^|[\s,{])(:?path)\s*(=>|:)", rest_lower):
            source = "path"
        elif re.search(r"(^|[\s,{])(:?svn)\s*(=>|:)", rest_lower):
            source = "svn"
        elif re.search(r"(^|[\s,{])(:?hg)\s*(=>|:)", rest_lower):
            source = "hg"
        else:
            source = "forge"

        if source == "forge":
            unpinned = version is None or version.lower() in {"latest", ":latest"}
        elif source == "git":
            unpinned = not bool(re.search(r"(branch|tag|commit|ref)\s*(=>|:)", rest_lower))
        else:
            unpinned = False

        modules.append(PuppetfileModule(
            name=name,
            version=version,
            source=source,
            unpinned=unpinned,
            line=text[:start].count("\n") + 1,
            raw=" ".join(block.strip().split())[:400],
        ))

    return modules


def find_hiera_config(repo: Path) -> Path | None:
    for candidate in (
        repo / "hiera.yaml",
        repo / "hiera.yml",
        repo / "spec" / "hiera.yaml",
        repo / "spec" / "hiera.yml",
    ):
        if candidate.is_file():
            return candidate
    return None


def parse_hiera_config(path: Path) -> tuple[str | None, str | None, list[dict[str, str]]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None, []
    version: str | None = None
    datadir: str | None = None
    hierarchy: list[dict[str, str]] = []

    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - fall back to the small parser below
        data = None

    if isinstance(data, dict):
        if data.get("version") is not None:
            version = str(data["version"])
        defaults = data.get("defaults")
        if isinstance(defaults, dict) and defaults.get("datadir"):
            datadir = str(defaults["datadir"])
        elif data.get("datadir"):
            datadir = str(data["datadir"])
        for item in data.get("hierarchy") or []:
            if isinstance(item, dict):
                hierarchy.append({
                    "name": str(item.get("name", "")),
                    "path": str(item.get("path", "")),
                })
            elif isinstance(item, str):
                hierarchy.append({"name": item, "path": item})
        return version, datadir, hierarchy

    # Minimal fallback for systems without PyYAML.
    current: dict[str, str] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("version:"):
            version = line.split(":", 1)[1].strip().strip("'\"") or None
        elif line.startswith("datadir:"):
            datadir = line.split(":", 1)[1].strip().strip("'\"") or None
        elif line.startswith("- name:"):
            current = {"name": line.split(":", 1)[1].strip().strip("'\""), "path": ""}
            hierarchy.append(current)
        elif line.startswith("path:") and isinstance(current, dict):
            current.update({"path": line.split(":", 1)[1].strip().strip("'\"")})
        elif line.startswith("- path:"):
            path_value = line.split(":", 1)[1].strip().strip("'\"")
            hierarchy.append({"name": "", "path": path_value})
            current = None
    return version, datadir, hierarchy


def find_data_dir(repo: Path, datadir: str | None) -> str | None:
    if datadir and "%{" not in datadir:
        candidate = (repo / datadir).resolve()
        if candidate.is_dir():
            return rel_to(candidate, repo)
    for name in ("data", "hieradata", "hiera", "hiera/data", "spec/fixtures/hieradata"):
        candidate = repo / name
        if candidate.is_dir():
            return name
    return None


def collect_repo_context(repo: Path, targets: list[ModuleTarget]) -> RepoContext:
    env_conf = parse_environment_conf(repo)
    modulepath = [
        item.strip()
        for item in env_conf.get("modulepath", "").split(":")
        if item.strip()
    ]
    puppetfile = repo / "Puppetfile"
    puppetfile_modules = parse_puppetfile(puppetfile) if puppetfile.is_file() else []
    hiera_path = find_hiera_config(repo)
    if hiera_path:
        hiera_version, hiera_datadir, hiera_hierarchy = parse_hiera_config(hiera_path)
    else:
        hiera_version, hiera_datadir, hiera_hierarchy = None, None, []

    return RepoContext(
        is_control_repo=((repo / "environment.conf").is_file() or puppetfile.is_file()),
        environment_conf=env_conf,
        modulepath=modulepath,
        manifest=env_conf.get("manifest") or None,
        config_version=env_conf.get("config_version") or None,
        hiera_path=rel_to(hiera_path, repo),
        hiera_version=hiera_version,
        hiera_datadir=hiera_datadir,
        hiera_hierarchy=hiera_hierarchy,
        puppetfile_path=rel_to(puppetfile, repo) if puppetfile.is_file() else None,
        puppetfile_modules=puppetfile_modules,
        data_dir=find_data_dir(repo, hiera_datadir),
        discovered_modules=sum(1 for target in targets if not target.is_root),
    )


def aggregate_inventory(results: list[ValidationResult]) -> dict[str, object]:
    keys = ("classes", "defined_types", "plans", "tasks", "functions", "facts")
    totals = {key: 0 for key in keys}
    roles: set[str] = set()
    profiles: set[str] = set()

    for result in results:
        for key in keys:
            totals[key] += len(result.inventory.get(key, []))
        for class_name in result.inventory.get("classes", []):
            if re.search(r"(^|::)roles?::", class_name):
                roles.add(class_name)
            if re.search(r"(^|::)profiles?::", class_name):
                profiles.add(class_name)

    return {
        "totals": totals,
        "roles": sorted(roles),
        "profiles": sorted(profiles),
    }


def discover_targets(repo: Path, excludes: tuple[str, ...]) -> tuple[list[ModuleTarget], set[Path], set[Path]]:
    candidates: list[Path] = []
    for dirpath, dirnames, _filenames in os.walk(repo, topdown=True, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if not should_skip_dir(current / name, repo, excludes)
        ]
        if looks_like_module(current):
            candidates.append(current)

    candidate_set = set(candidates)
    containers: set[Path] = set()
    for candidate in candidates:
        try:
            child_modules = [
                child for child in candidate.iterdir()
                if child.is_dir()
                and child in candidate_set
                and not should_skip_dir(child, repo, excludes)
            ]
        except OSError:
            child_modules = []
        if child_modules and not has_strong_module_content(candidate):
            containers.add(candidate)

    module_paths = [path for path in candidates if path not in containers]
    module_paths.sort(key=lambda p: p.relative_to(repo).as_posix())

    root_is_control_repo = (
        (repo / "environment.conf").is_file() or (repo / "Puppetfile").is_file()
    )
    root_is_module = repo in module_paths

    targets: list[ModuleTarget] = []
    for path in module_paths:
        metadata, metadata_error = read_metadata(path)
        is_root = path == repo
        pdk_compatible = bool(
            metadata
            and valid_module_name(metadata.get("name"))
            and ("pdk-version" in metadata or "template-url" in metadata)
        )
        if metadata and valid_module_name(metadata.get("name")):
            name = str(metadata["name"])
        else:
            name = path.name if not is_root else repo.name

        if is_root and root_is_control_repo:
            kind = "control_repo"
        elif is_root:
            kind = "root_module"
        else:
            kind = "module"

        targets.append(ModuleTarget(
            name=name,
            rel_path=path.relative_to(repo).as_posix(),
            abs_path=path,
            kind=kind,
            source="metadata.json" if metadata else "module layout",
            has_metadata=metadata is not None,
            metadata=metadata,
            metadata_error=metadata_error,
            pdk_compatible=pdk_compatible,
            is_root=is_root,
        ))

    # A control repo root is not usually a module, but its manifests/, data/,
    # Puppetfile, etc. still need validating. Add a synthetic root target.
    if not root_is_module and (root_is_control_repo or root_has_code(repo)):
        metadata, metadata_error = read_metadata(repo)
        pdk_compatible = bool(
            metadata
            and valid_module_name(metadata.get("name"))
            and ("pdk-version" in metadata or "template-url" in metadata)
        )
        if metadata and valid_module_name(metadata.get("name")):
            name = str(metadata["name"])
        else:
            name = repo.name
        targets.insert(0, ModuleTarget(
            name=name,
            rel_path=".",
            abs_path=repo,
            kind="control_repo" if root_is_control_repo else "root_module",
            source="environment.conf / Puppetfile" if root_is_control_repo else "repository root",
            has_metadata=metadata is not None,
            metadata=metadata,
            metadata_error=metadata_error,
            pdk_compatible=pdk_compatible,
            is_root=True,
        ))

    return targets, set(module_paths), containers
