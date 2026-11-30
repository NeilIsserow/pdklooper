# pdklooper

`pdklooper` discovers Puppet modules/control-repo code, runs `pdk validate`
against everything it finds, performs Puppet 8 → 9 readiness checks, runs
lint/RSpec via the P9-ready toolchain, and produces a Markdown codebase report
(with optional HTML output).

The repository-context, Puppet inventory and coverage ideas are inspired by
control-repo testing tools such as Onceover, but this app uses PDK as the
validation engine and does not depend on Onceover.

## Files

| File | Purpose |
| --- | --- |
| `pdklooper.sh` | Main entrypoint: ensures PDK, prompts for the code-repo root, then invokes the Python analyser. |
| `pdklooper.py` | Compatibility entry point. Re-exports the public API and calls `pdklooper_lib.cli.main`, so `python3 pdklooper.py` and `import pdklooper` keep working. |
| `pdklooper_lib/` | Modular implementation: `base`, `repo`, `prepare`, `pdk`, `tooling`, `validation`, `p9`, `report`, `cli`. |
| `ensure_pdk.sh` | Downloads and installs the latest PDK from Puppet's protected artifact endpoint using a PE License ID from `--license-id`, environment, or run-local config. |
| `tooling/` | P9-ready `Gemfile`, `Gemfile.lock`, `metadata.json`, `Rakefile`, `.rubocop.yml`, `.puppet-lint.rc`, `spec_helper` and lint/RSpec configuration. Written to `pdklooper-tooling/` on each run. |
| `tests/` | Standard-library `unittest` tests for discovery, constraint, parsing, config and P9 helpers. |
| `pdklooper-config.example.json` | Safe template for the run-local config. Copy it to `pdklooper-config.json` and fill in values locally; the real file is ignored. |

## Code layout

The implementation is split by responsibility under `pdklooper_lib/`:

- `base.py` — constants, dataclasses and small pure helpers (including version constraints).
- `repo.py` — `environment.conf`, `Puppetfile`, Hiera, inventory and target discovery.
- `prepare.py` — temporary copies and metadata synthesis.
- `pdk.py` — PDK execution, process helpers and JUnit/text parsing.
- `tooling.py` — P9 tooling bundle, toolchain checks and RSpec preparation.
- `validation.py` — per-target validation and RSpec orchestration.
- `p9.py` — Puppet 9 readiness checks and summaries.
- `report.py` — Markdown and HTML rendering.
- `cli.py` — argument parsing and the main workflow.

`pdklooper.py` remains a thin compatibility layer so existing commands and
imports continue to work.

## Quick start

```bash
cd /path/to/pdklooper

# Interactive: ensure PDK, prompt for the repo, write ./pdklooper-report.md
./pdklooper.sh

# Non-interactive
./pdklooper.sh \
  --repo /path/to/control-repo \
  --output /tmp/pdklooper-report.md
# Also writes ./pdklooper-tooling/
```

The Python analyser can also be run directly:

```bash
python3 pdklooper.py \
  --repo /path/to/control-repo \
  --output /tmp/pdklooper-report.md \
  --json /tmp/pdklooper-report.json
```

## PDK installation

`ensure_pdk.sh` uses the download endpoint behind
<https://forge.puppet.com/resources/pdk>:

```text
https://artifacts-puppetcore.puppet.com/v1/download
  ?type=pdk&os_name=<os>&os_version=<version>&os_arch=<arch>&version=latest
```

Authentication uses the PE License ID as the password with the literal username
`license-id`. A license is resolved from, in order:

1. `--license-id`
2. `$PDK_LICENSE_ID` / `$PE_LICENSE_ID`
3. the run-local JSON config (`pdklooper-config.json` by default)
4. an existing Puppet core apt auth file
5. an existing Puppet core yum repo file
6. an interactive prompt

The config file is not part of the application. Keep it local, do not commit it,
and do not include it when sharing the app. A safe template is provided:

```json
{
  "pdk_license_id": "REPLACE_WITH_PE_LICENSE_ID"
}
```

Use `--config <path>` or `PDKLOOPER_CONFIG` to point at a different local file.
`--check` uses a HEAD request to compare the installed package version with the
latest artifact without downloading it; `--force` reinstalls even when current.

Supported artifact platforms: Ubuntu 18.04/20.04/22.04/24.04, Debian
10/11/12/13, Enterprise Linux 8/9, Fedora 40/41, SLES 15 and macOS 13/14/15.
macOS downloads the DMG and reports its path for manual installation. Override
detection with `PDK_OS_NAME`, `PDK_OS_VERSION`, `PDK_OS_ARCH`,
`PDK_ARTIFACT_VERSION` or `PDK_ARTIFACT_BASE`.

## Common options

```text
--repo <path>          Code-repo root
--output <path>        Report path (default: ./pdklooper-report.md;
                       use .html for HTML)
--json <path>          Optional JSON results sidecar
--jobs <n>             Validate up to <n> targets concurrently (default: 1)
--timeout <seconds>    Per-target PDK/RSpec timeout (default: 300)
--init-mode <mode>     synthesize | convert | none (default: synthesize)
--puppet-version <v>   Force a Puppet version for pdk validate
--pdk-bin <path>       Path to the pdk executable
--exclude <glob>       Extra directory name/glob to exclude (repeatable)
--only <glob>          Only validate matching target names/paths (repeatable)
--fail-on <level>      never | error | warning | convention (default: never)
--unit-tests <mode>    auto | always | never (default: auto)
--tooling-dir <path>   P9-ready Gemfile/Rakefile/lint/RSpec output dir
                       (default: pdklooper-tooling; empty to disable)
--tooling-ensure <m>   auto | check | install | never (default: auto)
--summary <path>       Optional extra Markdown summary path
--config <path>        Run-local JSON config for secrets/tokens
                       (default: pdklooper-config.json)
--keep-temp            Keep temporary working copies for debugging
--skip-pdk             Skip ensure_pdk.sh (useful during development)
--quiet                Reduce progress output
```

## Secrets and run config

`pdklooper` keeps no credentials in its source tree. Use a run-local JSON file,
for example:

```bash
cp pdklooper-config.example.json pdklooper-config.json
chmod 600 pdklooper-config.json
# edit pdklooper-config.json locally
```

`pdklooper-config.json` and `pdklooper-config.*.json` are ignored. The example
file is safe to share. `testcode/` is also ignored and is intended to stay
local; it is not needed by the app or its tests.

What consumes each value:

- `pdk_license_id` — the only credential the app needs. `ensure_pdk.sh` uses it
  to authenticate to Puppet's PDK artifact endpoint with username `license-id`.

No Forge API token, GitLab token, or sample-repo token is used by
`pdklooper`. The generated tooling Gemfile uses public RubyGems by default; an
optional `GEM_SOURCE_PUPPETCORE` source override is available, but it is not a
secret and the app does not set it.

## How targets are discovered

A directory is treated as a Puppet module when it contains:

- `metadata.json`, or
- the usual module layout: `manifests/*.pp`, `plans/*.pp`, `tasks/*`,
  `functions/*.pp`, `types/*.pp`, `lib/*.rb`, `providers/*.rb`, or `facts.d/*`.

Module containers such as `site-modules/` and `modules/` are treated as
containers when they hold module children, not as modules themselves. Common
non-code directories (`.git`, `vendor`, `spec/`, `test/`, `tests/`,
`spec/fixtures`, `pkg`, `coverage`, `node_modules`, etc.) are excluded, so
fixture modules under `spec/fixtures/modules/` are never validated as targets.

For a control repo, repository-root code such as `manifests/`, `data/`,
`Puppetfile`, `environment.conf`, `hiera.yaml` and `scripts/` is validated as a
separate root target. Child modules are reported individually. PDK's
control-repo validator is also run for `environment.conf` so invalid or unknown
settings are reported.

The report also parses repository context in the style of control-repo testing
tools:

- `environment.conf` modulepath, manifest and config_version
- `Puppetfile` module declarations, source type, pinned/unpinned state
- `hiera.yaml` version, datadir and hierarchy entries
- discovered roles, profiles, classes, defined types, plans, tasks and facts
- manifest coverage: how many `.pp` files PDK actually checked per target

PyYAML is used when available for `hiera.yaml`; a small built-in fallback
parser is used otherwise.

## Puppet 8 → 9 readiness

By default `pdk validate` runs against PDK's current Puppet 9 version (for PDK
4.0.1 that is Puppet 9.1.0 / Ruby 4.0.7). Use `--puppet-version` if you need to
force a different target.

The readiness checks look for the code-side items in the P8 → P9 guide:

- `metadata.json` Puppet upper bounds that exclude Puppet 9
- PDK metadata older than PDK 4
- removed PE 2026.0 operating systems in `operatingsystem_support`
- Ruby/Gemfile/gemspec/`.ruby-version` constraints that exclude Ruby 4
- `puppet-syntax` gem usage (Puppet 9 uses `puppetlabs-syntax`)
- `puppetlabs_spec_helper`, `puppet-strings`, `puppet-blacksmith`,
  `voxpupuli-puppet-lint-plugins`, `rspec-puppet` and `puppetlabs-syntax`
  versions that are not P9-compatible
- the old `puppet-syntax/tasks/puppet-syntax` Rakefile require
- `.rubocop.yml` `TargetRubyVersion` outside the RuboCop-supported range
  (3.4 is the highest target supported by PDK 4.0.1's RuboCop 1.73.x)
- CI workflows, including `.github/workflows/` and `.circleci/config.yml`, that
  still target Ruby 3.x, JDK 11 or Puppet 8
- source-pattern checks are limited to code/config file types, so Hiera or JSON
  data keys such as `sha1:` are not mistaken for Ruby SHA-1 usage
- `Kernel.open('|...')` pipe usage removed in Ruby 4
- PSON / `multi_json` usage removed in Puppet 9
- SHA-1 usage (removed as a signing digest)
- OpenSSL usage (OpenSSL 3.5 / TLS 1.3 review)
- deferred-function / `preprocess_deferred` usage
- legacy Windows encodings

Findings are included in the Markdown report, optional HTML report and JSON.

## Linter and RSpec tooling

- **Linter:** `pdk validate` runs `puppet-lint` and `rubocop`; their results are
  summarized separately in the report.
- **RSpec:** `pdk test unit` is run automatically when a target has
  `spec/**/*_spec.rb` files (`--unit-tests auto`). Use `--unit-tests always`
  to force a run or `--unit-tests never` to skip it. If `metadata.json` has an
  empty or missing `operatingsystem_support`, the temporary RSpec copy uses a
  P9-safe default platform list so `on_supported_os` can run; the report notes
  this. The source repository is not changed.
- **P9 tooling bundle:** each run writes `pdklooper-tooling/` containing the
  corrected files needed to run lint/RSpec outside PDK.

PDK 4.0.1's generated toolchain still carries some Puppet 8 assumptions, so the
bundle corrects them:

| File | P9 correction |
| --- | --- |
| `Gemfile` | `puppetlabs_spec_helper ~> 9.0`, Puppet 9-compatible lint/RSpec gems |
| `Rakefile` | `puppetlabs-syntax/tasks/puppetlabs-syntax` instead of `puppet-syntax` |
| `.rubocop.yml` | `TargetRubyVersion: 3.4` (RuboCop parser limit; Ruby 4 API checks are handled separately) |
| `.ruby-version` | `4.0.7` |
| `.puppet-lint.rc` | PDK lint defaults |
| `spec/spec_helper.rb` | `puppetlabs_spec_helper` + `rspec-puppet-facts` |

The bundle is written to `pdklooper-tooling/` by default; use
`--tooling-dir <path>` to change it, or `--tooling-dir ''` to disable it.

### Ensuring the toolchain

The app now checks and downloads the lint/RSpec toolchain itself, in the same
spirit as `ensure_pdk.sh` does for PDK:

- `--tooling-ensure auto` (default): run `pdk bundle check`; if anything is
  missing, run `pdk bundle install`.
- `--tooling-ensure check`: check only, report missing/outdated tools.
- `--tooling-ensure install`: run `pdk bundle install` if needed.
- `--tooling-ensure never`: skip the toolchain check.

The toolchain is pinned to the Puppet 9 / Ruby 4-compatible versions bundled
with PDK 4.0.1, rather than blindly installing arbitrary latest gems. The
report includes a **Toolchain status** table showing the minimum and installed
versions.

## Markdown report

The default report is `pdklooper-report.md`. It contains the P9 readiness
findings, target status, detailed per-target findings, coverage, repository
context, inventory, linter results, RSpec results, toolchain status, tooling
bundle details and recommended next steps.

For an HTML report instead, use an `.html` output path:

```bash
./pdklooper.sh --repo /path/to/repo --output /tmp/report.html
```

`--summary <path>` writes an additional shorter Markdown summary when needed.

## Non-destructive validation

The analysed repository is never modified:

1. Each module/root target is copied to a temporary directory.
2. PDK runs only against the temporary copy.
3. Temporary copies are deleted afterwards (`--keep-temp` keeps them for
   debugging).

This matters because `pdk validate` may create `pdk.yaml` (and other helper
files) in the directory it runs in.

## Non-PDK directories (`--init-mode`)

PDK only treats a module as PDK-compatible when its `metadata.json` contains
`pdk-version` or `template-url`.

- `synthesize` (default): adds the minimum PDK metadata to the **temporary
  copy**, preserving the original metadata otherwise. Fast and predictable.
- `convert`: runs `pdk convert --force --skip-interview` in the **temporary
  copy**, then validates the converted module. This is closer to a full PDK
  initialisation, but can take longer and may apply PDK template defaults.
- `none`: skips targets that are not already PDK-compatible.

In every mode the source repository is left untouched.

## Report contents

The default Markdown report includes:

- Executive summary: targets, errors, warnings, conventions, files checked,
  manifest coverage, P9 readiness, toolchain and RSpec status.
- Puppet 9 readiness findings (errors/warnings, informational details, passed
  checks).
- Toolchain status: minimum vs installed versions for PDK, Puppet, Facter,
  Bolt, puppet-lint, RuboCop, RSpec and related gems.
- Linter results: puppet-lint and RuboCop.
- RSpec unit test results.
- Most common issue types.
- Repository context: modulepath, Hiera hierarchy, Puppetfile modules,
  pinned/unpinned status.
- Puppet inventory: classes, defined types, plans, tasks, functions, facts,
  roles and profiles.
- Target summary and detailed per-target findings:
  - status and issue counts
  - PDK/Puppet/Ruby versions
  - PDK-compatible / initialised-for-analysis indicators
  - full issue table (severity, validator/rule, location, message)
  - RSpec findings
- P9 tooling bundle contents and versions.
- Recommended next steps.

The optional HTML report (`.html` output) adds per-target cards, expandable raw
PDK/RSpec output, and client-side search/severity filters.

## CI use

By default the command exits `0` even when validation issues are found. For CI,
use `--fail-on`; the threshold includes PDK validation issues, Puppet 9
readiness findings and RSpec failures:

```bash
# Fail the job if any PDK, readiness or RSpec errors are found
./pdklooper.sh --repo /path/to/control-repo --fail-on error

# Fail on errors or warnings
./pdklooper.sh --repo /path/to/control-repo --fail-on warning

# Validate only selected targets
./pdklooper.sh --repo /path/to/control-repo --only 'site-modules/profile,role'
```

## Tests

Run the analyser's unit tests without PDK or network access:

```bash
python3 -m unittest discover -s tests -v
```

## Requirements

- Python 3.9+ (standard library; PyYAML is optional for richer `hiera.yaml` parsing)
- PDK **4.0** recommended for Puppet 9 / Ruby 4 validation (`ensure_pdk.sh`
  downloads the latest package from Puppet's protected artifact endpoint)
- PDK 3.8+ supports Ruby 4 detection; older PDK versions cannot validate the
  P9 toolchain correctly
- `ensure_pdk.sh` supports Ubuntu, Debian, Enterprise Linux 8/9, Fedora 40/41
  and SLES 15; macOS downloads the DMG for manual installation. On unsupported
  platforms, install PDK manually and run with `--skip-pdk` or `--pdk-bin`.
