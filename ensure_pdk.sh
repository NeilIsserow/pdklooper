#!/usr/bin/env bash
# =============================================================================
# ensure_pdk.sh — ensure the latest Puppet Development Kit (PDK) is installed.
#
# PDK packages are published in Puppet's protected artifact repository. The
# download links on https://forge.puppet.com/resources/pdk resolve to:
#
#   https://artifacts-puppetcore.puppet.com/v1/download
#     ?type=pdk&os_name=<os>&os_version=<version>&os_arch=<arch>&version=latest
#
# Authentication uses the PE License ID as the password with the literal
# username "license-id".
#
# The script first resolves an existing license from:
#   1. --license-id
#   2. $PDK_LICENSE_ID or $PE_LICENSE_ID
#   3. a run-local JSON config (default: pdklooper-config.json)
#   4. an existing Puppet core apt auth file
#   5. an existing Puppet core yum repo file
#   6. an interactive prompt (when stdin is a TTY)
#
# The run-local JSON config is not part of the application and should not be
# committed or shared. It may contain:
#   { "pdk_license_id": "..." }
#
# Usage:
#   ./ensure_pdk.sh [options]
#
# Options:
#   --license-id <ID>   PE License ID / repo credential. Optional if configured.
#   --config <path>     Run-local JSON config (default: pdklooper-config.json).
#   --check             Report only; do not download or install.
#                       Exit 0 = current, 2 = missing/outdated, 1 = error.
#   --force             Download and reinstall even when already current.
#   --quiet             Reduce output.
#   -h, --help          Show this help.
#
# Environment overrides:
#   PDK_BIN              Path to pdk binary (default /opt/puppetlabs/pdk/bin/pdk)
#   PDK_LICENSE_ID       PE License ID
#   PE_LICENSE_ID        PE License ID (fallback)
#   PDKLOOPER_CONFIG     Run-local JSON config path
#                        (default: pdklooper-config.json)
#   PDK_ARTIFACT_BASE    Artifact download endpoint
#   PDK_ARTIFACT_VERSION PDK artifact version (default: latest)
#   PDK_OS_NAME          Force artifact OS name (ubuntu, debian, el, fedora, sles, osx)
#   PDK_OS_VERSION       Force artifact OS version
#   PDK_OS_ARCH          Force artifact architecture
#   PDK_APT_AUTH_FILE    apt auth file used as a credential fallback
#   PDK_YUM_REPO_FILE    yum repo file used as a credential fallback
# =============================================================================
set -euo pipefail

PDK_BIN="${PDK_BIN:-/opt/puppetlabs/pdk/bin/pdk}"
# Fall back to a pdk already on PATH if the standard PE location is absent.
if [[ ! -x "$PDK_BIN" ]] && command -v pdk >/dev/null 2>&1; then
    PDK_BIN=$(command -v pdk)
fi

HOME="${HOME:-/root}"
ARTIFACT_BASE="${PDK_ARTIFACT_BASE:-https://artifacts-puppetcore.puppet.com/v1/download}"
ARTIFACT_HOST="${ARTIFACT_BASE#*//}"
ARTIFACT_HOST="${ARTIFACT_HOST%%/*}"
APT_HOST="apt-puppetcore.puppet.com"
ARTIFACT_VERSION="${PDK_ARTIFACT_VERSION:-latest}"
CONFIG_FILE="${PDKLOOPER_CONFIG:-pdklooper-config.json}"
APT_AUTH_FILE="${PDK_APT_AUTH_FILE:-/etc/apt/auth.conf.d/apt-puppetcore-puppet.conf}"
YUM_REPO_FILE="${PDK_YUM_REPO_FILE:-/etc/yum.repos.d/puppet8-release.repo}"

CHECK_ONLY=false
FORCE=false
QUIET=false
LICENSE_ID="${PDK_LICENSE_ID:-${PE_LICENSE_ID:-}}"
OS_KIND=""
OS_NAME=""
OS_VERSION=""
OS_ARCH=""
ARTIFACT_URL=""
ARTIFACT_FILENAME=""
NETRC=""
DOWNLOAD_DIR=""
DOWNLOADED_PACKAGE=""
KEEP_DOWNLOAD=false

# ── output helpers ────────────────────────────────────────────────────────────
log()  { [[ "$QUIET" == true ]] || printf '[pdk] %s\n' "$*"; }
warn() { printf '[pdk] WARNING: %s\n' "$*" >&2; }
die()  { printf '[pdk] ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: ./ensure_pdk.sh [options]

Ensure the latest Puppet Development Kit (PDK) is installed from Puppet's
protected artifact repository, authenticated with a PE License ID.

Options:
  --license-id <ID>   PE License ID / artifact credential. Optional if configured.
  --config <path>     Run-local JSON config (default: pdklooper-config.json).
  --check             Report only; do not download or install.
                      Exit 0 = current, 2 = missing/outdated, 1 = error.
  --force             Download and reinstall even when already current.
  --quiet             Reduce output.
  -h, --help          Show this help.

Credential lookup order:
  1. --license-id
  2. $PDK_LICENSE_ID or $PE_LICENSE_ID
  3. run-local JSON config
  4. existing Puppet core apt auth file
  5. existing Puppet core yum repo file
  6. interactive prompt if stdin is a TTY

Environment overrides:
  PDK_BIN              Path to pdk binary (default /opt/puppetlabs/pdk/bin/pdk)
  PDK_LICENSE_ID       PE License ID
  PE_LICENSE_ID        PE License ID (fallback)
  PDKLOOPER_CONFIG     Run-local JSON config path
  PDK_ARTIFACT_BASE    Artifact download endpoint
  PDK_ARTIFACT_VERSION PDK artifact version (default: latest)
  PDK_OS_NAME          Force artifact OS name
  PDK_OS_VERSION       Force artifact OS version
  PDK_OS_ARCH          Force artifact architecture
  PDK_APT_AUTH_FILE    apt auth file used as a credential fallback
  PDK_YUM_REPO_FILE    yum repo file used as a credential fallback
EOF
    exit "${1:-0}"
}

cleanup() {
    [[ -n "${NETRC:-}" ]] && rm -f "$NETRC"
    if [[ "${KEEP_DOWNLOAD:-false}" != true ]]; then
        [[ -n "${DOWNLOAD_DIR:-}" ]] && rm -rf "$DOWNLOAD_DIR"
    fi
    return 0
}
trap cleanup EXIT

# ── privilege handling ────────────────────────────────────────────────────────
SUDO=()
if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
        SUDO=(sudo)
    else
        die "must run as root (sudo is not available)"
    fi
fi
run_priv() {
    if [[ ${#SUDO[@]} -gt 0 ]]; then
        "${SUDO[@]}" "$@"
    else
        "$@"
    fi
}

# ── argument parsing ──────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --license-id)
            [[ $# -ge 2 && -n "$2" ]] || die "--license-id requires a value"
            LICENSE_ID="$2"
            shift 2
            ;;
        --license-id=*)
            [[ -n "${1#*=}" ]] || die "--license-id requires a value"
            LICENSE_ID="${1#*=}"
            shift
            ;;
        --config)
            [[ $# -ge 2 && -n "$2" ]] || die "--config requires a path"
            CONFIG_FILE="$2"
            shift 2
            ;;
        --config=*)
            [[ -n "${1#*=}" ]] || die "--config requires a path"
            CONFIG_FILE="${1#*=}"
            shift
            ;;
        --check)  CHECK_ONLY=true; shift ;;
        --force)  FORCE=true; shift ;;
        --quiet)  QUIET=true; shift ;;
        -h|--help) usage 0 ;;
        *) die "unknown option: $1 (try --help)" ;;
    esac
done

# Distribution metadata drives artifact OS names and versions.
if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
fi

# ── credential lookup / storage ───────────────────────────────────────────────
read_config_license() {
    [[ -n "$CONFIG_FILE" && -r "$CONFIG_FILE" ]] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    python3 - "$CONFIG_FILE" 2>/dev/null <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        data = json.load(handle)
except Exception:
    raise SystemExit(1)
if not isinstance(data, dict):
    raise SystemExit(1)
for key in ("pdk_license_id", "license_id", "pe_license_id"):
    value = data.get(key)
    if isinstance(value, str) and value.strip():
        print(value.strip())
        break
else:
    raise SystemExit(1)
PY
}

# Read the credential from an existing apt auth file.
read_apt_license() {
    local f pass
    local files=()
    [[ -r "$APT_AUTH_FILE" ]] && files+=("$APT_AUTH_FILE")
    for f in /etc/apt/auth.conf.d/*.conf /etc/apt/auth.conf; do
        [[ -r "$f" && "$f" != "$APT_AUTH_FILE" ]] && files+=("$f")
    done

    [[ ${#files[@]} -gt 0 ]] || return 1
    for f in "${files[@]}"; do
        pass=$(awk -v apt_host="$APT_HOST" -v artifact_host="$ARTIFACT_HOST" '
            $1 == "machine" && ($2 == apt_host || $2 == artifact_host) {
                login = ""; pass = ""
                for (i = 3; i <= NF; i++) {
                    if ($i == "login")    login = $(++i)
                    if ($i == "password") pass  = $(++i)
                }
                if (pass != "") { print pass; exit }
            }' "$f" 2>/dev/null || true)
        [[ -n "$pass" ]] && { printf '%s\n' "$pass"; return 0; }
    done
    return 1
}

find_yum_repo_file() {
    local f
    if [[ -r "$YUM_REPO_FILE" ]] && grep -qs "yum-puppetcore.puppet.com" "$YUM_REPO_FILE"; then
        printf '%s\n' "$YUM_REPO_FILE"
        return 0
    fi
    for f in /etc/yum.repos.d/*.repo; do
        [[ -r "$f" ]] || continue
        if grep -qs "yum-puppetcore.puppet.com" "$f"; then
            printf '%s\n' "$f"
            return 0
        fi
    done
    return 1
}

read_yum_license() {
    local repo_file
    repo_file=$(find_yum_repo_file) || return 1
    awk -F= '
        /^[[:space:]]*password[[:space:]]*=/ {
            v = $0; sub(/^[^=]*=/, "", v); gsub(/^[[:space:]]+|[[:space:]]+$/, "", v)
            if (v != "" && v !~ /^</) { print v; exit }
        }' "$repo_file" 2>/dev/null
}

resolve_license() {
    if [[ -n "$LICENSE_ID" ]]; then
        return 0
    fi
    if LICENSE_ID=$(read_config_license); then
        log "using PDK credential from ${CONFIG_FILE}"
        return 0
    fi
    if LICENSE_ID=$(read_apt_license); then
        log "using existing Puppet core apt credential"
        return 0
    fi
    if LICENSE_ID=$(read_yum_license); then
        log "using existing Puppet core yum credential"
        return 0
    fi
    if [[ -t 0 ]]; then
        read -rsp "[pdk] PE License ID (artifact credential, not echoed): " LICENSE_ID
        echo
        [[ -n "$LICENSE_ID" ]] || die "no license ID supplied"
        return 0
    fi
    die "no PE License ID available. Pass --license-id, set PDK_LICENSE_ID, or run interactively."
}

# ── platform detection ────────────────────────────────────────────────────────
codenames_to_ubuntu() {
    case "${1:-}" in
        bionic) printf '18.04\n' ;;
        focal)  printf '20.04\n' ;;
        jammy)  printf '22.04\n' ;;
        noble)  printf '24.04\n' ;;
        *)      return 1 ;;
    esac
}

codenames_to_debian() {
    case "${1:-}" in
        buster)   printf '10\n' ;;
        bullseye) printf '11\n' ;;
        bookworm) printf '12\n' ;;
        trixie)   printf '13\n' ;;
        *)        return 1 ;;
    esac
}

detect_platform() {
    local machine id like ver codename

    if [[ "$(uname -s)" == "Darwin" ]]; then
        OS_KIND=dmg
        OS_NAME=osx
        OS_VERSION="${PDK_OS_VERSION:-$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)}"
        case "$(uname -m)" in
            arm64) OS_ARCH=arm64 ;;
            *)     OS_ARCH=x86_64 ;;
        esac
    elif [[ -r /etc/os-release ]]; then
        id="${ID:-}"
        like="${ID_LIKE:-}"
        ver="${VERSION_ID:-}"
        codename="${VERSION_CODENAME:-${UBUNTU_CODENAME:-}}"

        case "$id" in
            ubuntu)
                OS_KIND=deb; OS_NAME=ubuntu; OS_VERSION="$ver"
                ;;
            debian)
                OS_KIND=deb; OS_NAME=debian; OS_VERSION="${ver%%.*}"
                ;;
            rhel|centos|rocky|almalinux|ol|oracle|scientific|cloudlinux|virtuozzo)
                OS_KIND=rpm; OS_NAME=el; OS_VERSION="${ver%%.*}"
                ;;
            fedora)
                OS_KIND=rpm; OS_NAME=fedora; OS_VERSION="${ver%%.*}"
                ;;
            sles|opensuse*|suse*)
                OS_KIND=rpm; OS_NAME=sles; OS_VERSION="${ver%%.*}"
                ;;
            *)
                case " $like " in
                    *ubuntu*)
                        OS_KIND=deb; OS_NAME=ubuntu
                        OS_VERSION=$(codenames_to_ubuntu "${UBUNTU_CODENAME:-$codename}" || true)
                        [[ -n "$OS_VERSION" ]] || OS_VERSION="$ver"
                        ;;
                    *debian*)
                        OS_KIND=deb; OS_NAME=debian
                        OS_VERSION=$(codenames_to_debian "$codename" || true)
                        [[ -n "$OS_VERSION" ]] || OS_VERSION="${ver%%.*}"
                        ;;
                    *rhel*|*centos*)
                        OS_KIND=rpm; OS_NAME=el; OS_VERSION="${ver%%.*}"
                        ;;
                    *)
                        die "unsupported OS '${id:-unknown}'; install PDK manually from https://forge.puppet.com/resources/pdk"
                        ;;
                esac
                ;;
        esac

        if [[ -z "${PDK_OS_ARCH:-}" ]]; then
            if [[ "$OS_KIND" == deb ]] && command -v dpkg >/dev/null 2>&1; then
                OS_ARCH=$(dpkg --print-architecture 2>/dev/null || true)
            fi
            if [[ -z "$OS_ARCH" ]]; then
                machine=$(uname -m)
                case "$machine" in
                    x86_64|amd64)  OS_ARCH=x86_64 ;;
                    aarch64|arm64) OS_ARCH=aarch64 ;;
                    *) die "unsupported architecture '${machine}'" ;;
                esac
            fi
        fi
    else
        die "could not detect the operating system (missing /etc/os-release)"
    fi

    if [[ -n "${PDK_OS_NAME:-}" ]]; then
        OS_NAME="$PDK_OS_NAME"
        case "$OS_NAME" in
            ubuntu|debian)       OS_KIND=deb ;;
            el|fedora|sles)      OS_KIND=rpm ;;
            osx)                 OS_KIND=dmg ;;
        esac
    fi
    OS_VERSION="${PDK_OS_VERSION:-$OS_VERSION}"
    OS_ARCH="${PDK_OS_ARCH:-$OS_ARCH}"

    [[ -n "$OS_NAME" && -n "$OS_VERSION" && -n "$OS_ARCH" ]] \
        || die "could not determine PDK artifact platform (name=${OS_NAME:-} version=${OS_VERSION:-} arch=${OS_ARCH:-})"

    case "$OS_KIND:$OS_NAME" in
    esac

    case "$OS_NAME" in
        ubuntu)
            case "$OS_VERSION" in 18.04|20.04|22.04|24.04) ;; *)
                die "unsupported Ubuntu version '${OS_VERSION}' (supported: 18.04, 20.04, 22.04, 24.04)" ;;
            esac
            ;;
        debian)
            case "$OS_VERSION" in 10|11|12|13) ;; *)
                die "unsupported Debian version '${OS_VERSION}' (supported: 10, 11, 12, 13)" ;;
            esac
            ;;
        el)
            case "$OS_VERSION" in 8|9) ;; *)
                die "unsupported Enterprise Linux version '${OS_VERSION}' (supported: 8, 9)" ;;
            esac
            ;;
        fedora)
            case "$OS_VERSION" in 40|41) ;; *)
                die "unsupported Fedora version '${OS_VERSION}' (supported: 40, 41)" ;;
            esac
            ;;
        sles)
            case "$OS_VERSION" in 15) ;; *)
                die "unsupported SLES version '${OS_VERSION}' (supported: 15)" ;;
            esac
            ;;
        osx)
            case "$OS_VERSION" in 13|14|15) ;; *)
                die "unsupported macOS version '${OS_VERSION}' (supported: 13, 14, 15)" ;;
            esac
            ;;
        *)
            die "unsupported PDK artifact OS '${OS_NAME}'"
            ;;
    esac

    case "$OS_KIND:$OS_ARCH" in
        deb:amd64|deb:arm64) ;;
        rpm:x86_64) ;;
        rpm:aarch64)
            [[ "$OS_NAME" == "el" ]] || die "architecture '${OS_ARCH}' is not available for ${OS_NAME} 15/40/41"
            ;;
        dmg:x86_64|dmg:arm64) ;;
        *) die "unsupported PDK artifact architecture '${OS_ARCH}' for ${OS_NAME}" ;;
    esac
}

# ── artifact query / download ─────────────────────────────────────────────────
prepare_netrc() {
    NETRC=$(mktemp)
    chmod 600 "$NETRC"
    printf 'machine %s login license-id password %s\n' "$ARTIFACT_HOST" "$LICENSE_ID" > "$NETRC"
}

fetch_headers() {
    local netrc="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSIL --retry 3 --connect-timeout 15 --netrc-file "$netrc" "$ARTIFACT_URL"
    elif command -v wget >/dev/null 2>&1; then
        wget --server-response --spider --netrc-file="$netrc" "$ARTIFACT_URL" 2>&1
    else
        warn "neither curl nor wget is available"
        return 1
    fi
}

filename_from_headers() {
    local headers="$1"
    printf '%s\n' "$headers" | tr -d '\r' \
        | sed -n 's/.*[Ff]ilename="\{0,1\}\([^";]*\)"\{0,1\}.*/\1/p' \
        | tail -n 1
}

artifact_version_from_filename() {
    local name="$1"
    [[ -n "$name" ]] || return 1
    name="${name##*/}"
    case "$OS_KIND" in
        deb)
            name="${name#pdk_}"
            printf '%s\n' "${name%%_*}"
            ;;
        rpm)
            name="${name#pdk-}"
            name="${name%.${OS_ARCH}.rpm}"
            printf '%s\n' "$name"
            ;;
        dmg)
            name="${name#pdk-}"
            printf '%s\n' "${name%%.osx*}"
            ;;
    esac
}

pdk_version() {
    [[ -x "$PDK_BIN" ]] || return 1
    "$PDK_BIN" --version 2>/dev/null | sed -n '1p'
}

pdk_package_version() {
    local value=""
    case "$OS_KIND" in
        deb)
            value=$(dpkg-query -W -f='${Status}\t${Version}\n' pdk 2>/dev/null \
                | awk -F'\t' '$1 ~ /install ok installed/ {print $2; exit}' || true)
            ;;
        rpm)
            value=$(rpm -q --qf '%{VERSION}-%{RELEASE}\n' pdk 2>/dev/null || true)
            ;;
        dmg)
            value=$(pdk_version || true)
            ;;
    esac
    value="${value#*:}"
    [[ -n "$value" ]] || return 1
    printf '%s\n' "$value"
}

version_is_current() {
    local installed="$1" latest="$2"
    [[ -n "$installed" && -n "$latest" ]] || return 1
    installed="${installed#*:}"
    case "$OS_KIND" in
        dmg) [[ "$latest" == "$installed" || "$latest" == "$installed".* ]] ;;
        *)   [[ "$installed" == "$latest" ]] ;;
    esac
}

download_public_file() {
    local url="$1" dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 --connect-timeout 15 -o "$dest" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O "$dest" "$url"
    else
        return 1
    fi
}

import_rpm_key() {
    local key_url="https://yum-puppetcore.puppet.com/public/RPM-GPG-KEY-puppet"
    local key
    key=$(mktemp)
    if download_public_file "$key_url" "$key"; then
        run_priv rpm --import "$key" 2>/dev/null \
            || warn "could not import the Puppet RPM signing key from ${key_url}"
    else
        warn "could not download the Puppet RPM signing key from ${key_url}"
    fi
    rm -f "$key"
}

download_package() {
    local netrc="$1" dest
    DOWNLOAD_DIR=$(mktemp -d)
    dest="${DOWNLOAD_DIR}/${ARTIFACT_FILENAME:-pdk-package.${OS_KIND}}"

    log "downloading ${ARTIFACT_FILENAME:-PDK package}"
    if command -v curl >/dev/null 2>&1; then
        if [[ "$QUIET" == true ]]; then
            curl -fsSL --retry 3 --connect-timeout 15 --netrc-file "$netrc" -o "$dest" "$ARTIFACT_URL"
        else
            curl -fSL --retry 3 --connect-timeout 15 --progress-bar --netrc-file "$netrc" -o "$dest" "$ARTIFACT_URL"
        fi
    elif command -v wget >/dev/null 2>&1; then
        wget -q --netrc-file="$netrc" -O "$dest" "$ARTIFACT_URL"
    else
        warn "neither curl nor wget is available"
        return 1
    fi

    [[ -s "$dest" ]] || { warn "downloaded PDK package is empty"; return 1; }
    DOWNLOADED_PACKAGE="$dest"
    return 0
}

verify_package() {
    local pkg="$1"
    case "$OS_KIND" in
        deb) dpkg-deb --info "$pkg" >/dev/null 2>&1 ;;
        rpm) rpm -qp "$pkg" >/dev/null 2>&1 ;;
        dmg) [[ "$(uname -s)" == "Darwin" ]] && hdiutil imageinfo "$pkg" >/dev/null 2>&1 ;;
        *)   return 1 ;;
    esac
}

install_package() {
    local pkg="$1" reinstall=false
    [[ "$FORCE" == true ]] && reinstall=true

    case "$OS_KIND" in
        deb)
            if command -v apt-get >/dev/null 2>&1; then
                if [[ "$reinstall" == true ]]; then
                    run_priv env DEBIAN_FRONTEND=noninteractive apt-get install --reinstall -y "$pkg" \
                        || run_priv dpkg -i "$pkg" \
                        || return 1
                elif ! run_priv env DEBIAN_FRONTEND=noninteractive apt-get install -y "$pkg"; then
                    run_priv dpkg -i "$pkg" || return 1
                    run_priv env DEBIAN_FRONTEND=noninteractive apt-get install -y -f || return 1
                fi
            else
                run_priv dpkg -i "$pkg" || return 1
            fi
            ;;
        rpm)
            import_rpm_key
            if command -v dnf >/dev/null 2>&1; then
                if [[ "$reinstall" == true ]]; then
                    run_priv dnf reinstall -y "$pkg" \
                        || run_priv rpm -Uvh --replacepkgs "$pkg" \
                        || return 1
                else
                    run_priv dnf install -y "$pkg" || run_priv rpm -Uvh "$pkg" || return 1
                fi
            elif command -v yum >/dev/null 2>&1; then
                run_priv yum install -y "$pkg" || run_priv rpm -Uvh "$pkg" || return 1
            else
                run_priv rpm -Uvh "$pkg" || return 1
            fi
            ;;
        dmg)
            KEEP_DOWNLOAD=true
            die "PDK was downloaded to ${pkg}. Open the DMG and run its installer manually."
            ;;
        *)
            die "unsupported package type '${OS_KIND}'"
            ;;
    esac
}

# ── main ──────────────────────────────────────────────────────────────────────
main() {
    detect_platform
    resolve_license

    ARTIFACT_URL="${ARTIFACT_BASE}?type=pdk&os_name=${OS_NAME}&os_version=${OS_VERSION}&os_arch=${OS_ARCH}&version=${ARTIFACT_VERSION}"

    if [[ -x "$PDK_BIN" ]] && pdk_version >/dev/null 2>&1; then
        log "found existing PDK: $(pdk_version)"
    else
        log "PDK not found or not runnable at ${PDK_BIN}"
    fi

    prepare_netrc
    local headers filename latest installed
    if ! headers=$(fetch_headers "$NETRC"); then
        die "could not query the PDK artifact repository (check the PE License ID and network access to ${ARTIFACT_HOST})"
    fi
    filename=$(filename_from_headers "$headers")
    [[ -n "$filename" ]] || die "could not determine the latest PDK package from the artifact repository"

    ARTIFACT_FILENAME="${filename##*/}"
    latest=$(artifact_version_from_filename "$ARTIFACT_FILENAME") \
        || die "could not determine the PDK version from ${ARTIFACT_FILENAME}"
    installed=$(pdk_package_version || true)

    log "platform: ${OS_NAME} ${OS_VERSION} (${OS_ARCH}); latest PDK package: ${latest}"
    if [[ -n "$installed" ]]; then
        log "installed PDK package: ${installed} (pdk --version: $(pdk_version || echo unknown))"
    else
        log "installed PDK package: not installed"
    fi

    if [[ "$CHECK_ONLY" == true ]]; then
        if [[ -z "$installed" ]]; then
            warn "PDK is not installed (latest package ${latest})"
            return 2
        fi
        if version_is_current "$installed" "$latest"; then
            log "PDK is current: ${installed}"
            return 0
        fi
        warn "PDK ${installed} is older than latest ${latest}"
        return 2
    fi

    if [[ "$FORCE" != true ]] && [[ -n "$installed" ]] && version_is_current "$installed" "$latest"; then
        log "PDK is already current: ${installed}"
        return 0
    fi

    download_package "$NETRC" || die "could not download the PDK package"
    local pkg="$DOWNLOADED_PACKAGE"
    verify_package "$pkg" || die "downloaded file is not a valid ${OS_KIND} package: ${pkg}"

    log "installing PDK ${latest}"
    install_package "$pkg"

    local current
    current=$(pdk_version || true)
    [[ -n "$current" ]] || die "PDK package installed but ${PDK_BIN} is not runnable"
    log "PDK ready: ${current} (package ${latest})"
    return 0
}

main "$@"
