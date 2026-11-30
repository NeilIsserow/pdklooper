#!/usr/bin/env bash
# =============================================================================
# pdklooper.sh — PDK analysis app
#
# Current flow:
#   1. Ensure the latest PDK is installed (ensure_pdk.sh).
#   2. Prompt for the root of the code repository to analyse.
#   3. Discover modules, run pdk validate, and write a Markdown report.
#
# Usage:
#   ./pdklooper.sh [options]
#
# Options:
#   --repo <path>         Code-repo root (skips the interactive prompt).
#   --output <path>       Report path: .md default, .html for HTML.
#   --json <path>         Optional JSON results sidecar.
#   --jobs <n>            Validate up to <n> modules concurrently (default: 1).
#   --timeout <seconds>   Per-target PDK/RSpec timeout (default: 300).
#   --init-mode <mode>    synthesize | convert | none (default: synthesize).
#   --puppet-version <v>  Force a Puppet version for pdk validate.
#   --pdk-bin <path>      Path to the pdk executable.
#   --exclude <glob>      Extra directory name/glob to exclude (repeatable).
#   --only <glob>         Only validate matching target names/paths (repeatable).
#   --fail-on <level>     never | error | warning | convention (default: never).
#   --unit-tests <mode>   auto | always | never (default: auto).
#   --tooling-dir <path>  Output P9-ready Gemfile/Rakefile/lint/RSpec files.
#   --tooling-ensure <m>  auto | check | install | never (default: auto).
#   --summary <path>      Optional extra Markdown summary path.
#   --config <path>       Run-local JSON config for the PDK License ID.
#                         (default: pdklooper-config.json).
#   --keep-temp           Keep temporary working copies for debugging.
#   --license-id <ID>     PE License ID passed to ensure_pdk.sh.
#   --skip-pdk            Do not run ensure_pdk.sh (useful for development).
#   --quiet               Reduce output.
#   -h, --help            Show this help.
#
# Environment:
#   PDKLOOPER_REPO      Default code-repo root when --repo is not supplied.
#   PDKLOOPER_CONFIG    Default run-local JSON config path.
#   PYTHON_BIN          Python interpreter (default: python3).
# =============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

CODE_REPO="${PDKLOOPER_REPO:-}"
CONFIG_FILE="${PDKLOOPER_CONFIG:-pdklooper-config.json}"
SKIP_PDK=false
QUIET=false
LICENSE_ARGS=()
PY_ARGS=()

log()  { [[ "$QUIET" == true ]] || printf '[pdklooper] %s\n' "$*"; }
warn() { printf '[pdklooper] WARNING: %s\n' "$*" >&2; }
die()  { printf '[pdklooper] ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: ./pdklooper.sh [options]

Options:
  --repo <path>         Code-repo root (skips the interactive prompt).
  --output <path>       Report path (default: ./pdklooper-report.md;
                        use .html for an HTML report).
  --json <path>         Optional JSON results sidecar.
  --jobs <n>            Validate up to <n> modules concurrently (default: 1).
  --timeout <seconds>   Per-target PDK/RSpec timeout (default: 300).
  --init-mode <mode>    synthesize | convert | none (default: synthesize).
  --puppet-version <v>  Force a Puppet version for pdk validate.
  --pdk-bin <path>      Path to the pdk executable.
  --exclude <glob>      Extra directory name/glob to exclude (repeatable).
  --only <glob>         Only validate matching target names/paths (repeatable).
  --fail-on <level>     never | error | warning | convention (default: never).
  --unit-tests <mode>   auto | always | never (default: auto).
  --tooling-dir <path>  Output P9-ready Gemfile/Rakefile/lint/RSpec files
                        (default: pdklooper-tooling; empty to disable).
  --tooling-ensure <m>  auto | check | install | never (default: auto).
  --summary <path>      Optional extra Markdown summary path.
  --config <path>       Run-local JSON config for the PDK License ID.
                        (default: pdklooper-config.json).
  --keep-temp           Keep temporary working copies for debugging.
  --license-id <ID>     PE License ID passed to ensure_pdk.sh.
  --skip-pdk            Do not run ensure_pdk.sh (useful for development).
  --quiet               Reduce output.
  -h, --help            Show this help.

Environment:
  PDKLOOPER_REPO      Default code-repo root when --repo is not supplied.
  PDKLOOPER_CONFIG    Default run-local JSON config path.
  PYTHON_BIN          Python interpreter (default: python3).
EOF
    exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo)
            [[ $# -ge 2 && -n "$2" ]] || die "--repo requires a path"
            CODE_REPO="$2"
            shift 2
            ;;
        --repo=*)
            CODE_REPO="${1#*=}"
            [[ -n "$CODE_REPO" ]] || die "--repo requires a path"
            shift
            ;;
        --license-id)
            [[ $# -ge 2 && -n "$2" ]] || die "--license-id requires a value"
            LICENSE_ARGS+=(--license-id "$2")
            shift 2
            ;;
        --license-id=*)
            [[ -n "${1#*=}" ]] || die "--license-id requires a value"
            LICENSE_ARGS+=(--license-id "${1#*=}")
            shift
            ;;
        --output)
            [[ $# -ge 2 && -n "$2" ]] || die "--output requires a path"
            PY_ARGS+=(--output "$2"); shift 2 ;;
        --output=*)
            [[ -n "${1#*=}" ]] || die "--output requires a path"
            PY_ARGS+=(--output "${1#*=}"); shift ;;
        --json)
            [[ $# -ge 2 && -n "$2" ]] || die "--json requires a path"
            PY_ARGS+=(--json "$2"); shift 2 ;;
        --json=*)
            [[ -n "${1#*=}" ]] || die "--json requires a path"
            PY_ARGS+=(--json "${1#*=}"); shift ;;
        --jobs)
            [[ $# -ge 2 && -n "$2" ]] || die "--jobs requires a number"
            PY_ARGS+=(--jobs "$2"); shift 2 ;;
        --jobs=*)
            PY_ARGS+=(--jobs "${1#*=}"); shift ;;
        --timeout)
            [[ $# -ge 2 && -n "$2" ]] || die "--timeout requires seconds"
            PY_ARGS+=(--timeout "$2"); shift 2 ;;
        --timeout=*)
            PY_ARGS+=(--timeout "${1#*=}"); shift ;;
        --init-mode)
            [[ $# -ge 2 && -n "$2" ]] || die "--init-mode requires a value"
            PY_ARGS+=(--init-mode "$2"); shift 2 ;;
        --init-mode=*)
            PY_ARGS+=(--init-mode "${1#*=}"); shift ;;
        --puppet-version)
            [[ $# -ge 2 && -n "$2" ]] || die "--puppet-version requires a value"
            PY_ARGS+=(--puppet-version "$2"); shift 2 ;;
        --puppet-version=*)
            PY_ARGS+=(--puppet-version "${1#*=}"); shift ;;
        --pdk-bin)
            [[ $# -ge 2 && -n "$2" ]] || die "--pdk-bin requires a path"
            PY_ARGS+=(--pdk-bin "$2"); shift 2 ;;
        --pdk-bin=*)
            [[ -n "${1#*=}" ]] || die "--pdk-bin requires a path"
            PY_ARGS+=(--pdk-bin "${1#*=}"); shift ;;
        --exclude)
            [[ $# -ge 2 && -n "$2" ]] || die "--exclude requires a glob"
            PY_ARGS+=(--exclude "$2"); shift 2 ;;
        --exclude=*)
            PY_ARGS+=(--exclude "${1#*=}"); shift ;;
        --only)
            [[ $# -ge 2 && -n "$2" ]] || die "--only requires a glob"
            PY_ARGS+=(--only "$2"); shift 2 ;;
        --only=*)
            PY_ARGS+=(--only "${1#*=}"); shift ;;
        --fail-on)
            [[ $# -ge 2 && -n "$2" ]] || die "--fail-on requires a level"
            PY_ARGS+=(--fail-on "$2"); shift 2 ;;
        --fail-on=*)
            PY_ARGS+=(--fail-on "${1#*=}"); shift ;;
        --unit-tests)
            [[ $# -ge 2 && -n "$2" ]] || die "--unit-tests requires a mode"
            PY_ARGS+=(--unit-tests "$2"); shift 2 ;;
        --unit-tests=*)
            PY_ARGS+=(--unit-tests "${1#*=}"); shift ;;
        --tooling-dir)
            [[ $# -ge 2 ]] || die "--tooling-dir requires a path"
            PY_ARGS+=(--tooling-dir "$2"); shift 2 ;;
        --tooling-dir=*)
            PY_ARGS+=(--tooling-dir "${1#*=}"); shift ;;
        --tooling-ensure)
            [[ $# -ge 2 && -n "$2" ]] || die "--tooling-ensure requires a mode"
            PY_ARGS+=(--tooling-ensure "$2"); shift 2 ;;
        --tooling-ensure=*)
            PY_ARGS+=(--tooling-ensure "${1#*=}"); shift ;;
        --summary)
            [[ $# -ge 2 && -n "$2" ]] || die "--summary requires a path"
            PY_ARGS+=(--summary "$2"); shift 2 ;;
        --summary=*)
            PY_ARGS+=(--summary "${1#*=}"); shift ;;
        --config)
            [[ $# -ge 2 && -n "$2" ]] || die "--config requires a path"
            CONFIG_FILE="$2"
            shift 2 ;;
        --config=*)
            [[ -n "${1#*=}" ]] || die "--config requires a path"
            CONFIG_FILE="${1#*=}"
            shift ;;
        --keep-temp) PY_ARGS+=(--keep-temp); shift ;;
        --skip-pdk) SKIP_PDK=true; shift ;;
        --quiet)    QUIET=true; PY_ARGS+=(--quiet); shift ;;
        -h|--help)  usage 0 ;;
        *) die "unknown option: $1 (try --help)" ;;
    esac
done

# ── step 1: PDK ──────────────────────────────────────────────────────────────
ensure_pdk() {
    if [[ "$SKIP_PDK" == true ]]; then
        log "skipping PDK ensure (--skip-pdk)"
        return 0
    fi

    local script="${SCRIPT_DIR}/ensure_pdk.sh"
    [[ -x "$script" ]] || die "ensure_pdk.sh not found or not executable: ${script}"

    log "ensuring latest PDK…"
    if [[ "$QUIET" == true ]]; then
        "$script" --config "$CONFIG_FILE" ${LICENSE_ARGS[@]+"${LICENSE_ARGS[@]}"} --quiet
    else
        "$script" --config "$CONFIG_FILE" ${LICENSE_ARGS[@]+"${LICENSE_ARGS[@]}"}
    fi
}

# ── step 2: code-repo root ───────────────────────────────────────────────────
normalise_repo_path() {
    local path="$1"

    # Expand a leading ~ without eval.
    case "$path" in
        "~")   path="$HOME" ;;
        "~/"*) path="${HOME}/${path#\~/}" ;;
    esac

    [[ -e "$path" ]] || { warn "path does not exist: $path"; return 1; }
    [[ -d "$path" ]] || { warn "not a directory: $path"; return 1; }
    [[ "$path" != "/" ]] || { warn "refusing to scan the filesystem root"; return 1; }
    [[ -r "$path" ]] || { warn "directory is not readable: $path"; return 1; }
    [[ -x "$path" ]] || { warn "directory is not searchable: $path"; return 1; }

    # Resolve to an absolute, symlink-free path so later traversal is stable.
    if command -v realpath >/dev/null 2>&1; then
        realpath -e -- "$path" || return 1
    else
        (cd -- "$path" && pwd -P) || return 1
    fi
}

prompt_code_repo() {
    local input resolved

    if [[ -n "$CODE_REPO" ]]; then
        resolved=$(normalise_repo_path "$CODE_REPO") \
            || die "invalid code-repo path: $CODE_REPO"
        CODE_REPO="$resolved"
        return 0
    fi

    if [[ ! -t 0 ]]; then
        die "no code-repo path supplied (use --repo <path> or PDKLOOPER_REPO)"
    fi

    log "PDK is ready. Now point me at the code repository to analyse."
    log "Enter the path to the ROOT of the code-repo (all sub-directories will be scanned)."

    while true; do
        printf '[pdklooper] code-repo root: '
        if ! IFS= read -r input; then
            echo
            die "no code-repo path supplied"
        fi

        # Trim leading/trailing whitespace and a trailing slash (but keep "/").
        input="${input#"${input%%[![:space:]]*}"}"
        input="${input%"${input##*[![:space:]]}"}"
        if [[ -n "$input" && "$input" != "/" ]]; then
            input="${input%/}"
        fi

        case "$input" in
            q|Q|quit|QUIT|exit|EXIT) log "cancelled"; exit 0 ;;
        esac

        if [[ -z "$input" ]]; then
            warn "please enter a path (or 'q' to quit)"
            continue
        fi

        if resolved=$(normalise_repo_path "$input"); then
            CODE_REPO="$resolved"
            break
        fi
        # normalise_repo_path already explained why it failed; ask again.
    done
}

run_analysis() {
    local python="${SCRIPT_DIR}/pdklooper.py"
    [[ -f "$python" ]] || die "pdklooper.py not found: ${python}"

    local py="${PYTHON_BIN:-python3}"
    command -v "$py" >/dev/null 2>&1 || die "Python interpreter not found: ${py}"

    log "discovering modules and running PDK validation…"
    "$py" "$python" --repo "$CODE_REPO" ${PY_ARGS[@]+"${PY_ARGS[@]}"}
}

main() {
    ensure_pdk

    prompt_code_repo

    log "code-repo root: ${CODE_REPO}"
    export CODE_REPO

    run_analysis
}

main "$@"
