# Upgrading from Puppet Enterprise 2025.y to Puppet Enterprise 2026.y
### A customer guide — Puppet Enterprise 8 to Puppet Enterprise 9

**Applies to:** Puppet Enterprise 2023.8 LTS and 2025.y → Puppet Enterprise 2026.y  
**Last updated:** October 2026

---

> **⚠️ Important notice**
>
> This document was created with the assistance of artificial intelligence (Claude, developed by Anthropic) using the Perforce, Puppet, and publicly available sources listed in Appendix A. AI-generated content can contain errors or omissions even when drawn from reliable sources. All information is subject to change — versions, platform support, dates, and product behaviour may be updated after publication. **Please verify details against the official Puppet Enterprise documentation before acting on anything in this guide, and consider discussing your upgrade plans with your Technical Account Manager (TAM) before you begin.**

---

## Table of contents

1. [Overview](#1-overview)
2. [What is changing](#2-what-is-changing)
3. [What is not changing](#3-what-is-not-changing)
4. [Changes in detail, and what to do](#4-changes-in-detail-and-what-to-do)
   - 4.1 [Ruby 4.0 and custom code](#41-ruby-40-and-custom-code)
   - 4.2 [OpenSSL 3.5, TLS 1.3, and SHA-1 removal](#42-openssl-35-tls-13-and-sha-1-removal)
   - 4.3 [Deferred functions are pre-processed by default](#43-deferred-functions-are-pre-processed-by-default)
   - 4.4 [PSON support removed](#44-pson-support-removed)
   - 4.5 [Puppet Server and PuppetDB (JDK 21, PostgreSQL 17)](#45-puppet-server-and-puppetdb)
   - 4.6 [Patch management reporting](#46-patch-management-reporting)
   - 4.7 [Reliable CA storage migration and recovery](#47-reliable-ca-storage-migration-and-recovery)
   - 4.8 [Windows agents](#48-windows-agents)
   - 4.9 [Security hardening](#49-security-hardening)
5. [Operating system and platform support](#5-operating-system-and-platform-support)
   - 5.1 [Primary server platforms in PE 2026.0](#51-primary-server-platforms-in-pe-20260)
   - 5.2 [Agent platforms in PE 2026.0](#52-agent-platforms-in-pe-20260)
   - 5.3 [Platform removals](#53-platform-removals)
   - 5.4 [New platforms added](#54-new-platforms-added)
6. [Modules](#6-modules)
7. [Support lifecycle and timing](#7-support-lifecycle-and-timing)
8. [Choosing your upgrade path](#8-choosing-your-upgrade-path)
   - 8.1 [PE 2025.y to PE 2026.y](#81-pe-2025y-to-pe-2026y)
   - 8.2 [PE 2023.8 LTS to PE 2026.y](#82-pe-20238-lts-to-pe-2026y)
   - 8.3 [Not ready for Puppet 9 yet?](#83-not-ready-for-puppet-9-yet)
9. [Readiness checklist](#9-readiness-checklist)
10. [Resources and getting help](#10-resources-and-getting-help)
- [Appendix A — Sources](#appendix-a--sources)
- [Appendix B — Disclaimer](#appendix-b--disclaimer)

---

## 1. Overview

Puppet Enterprise 2026.0, released October 15, 2026, is the first Puppet Enterprise release built on Puppet 9. It delivers meaningful security and runtime improvements: Ruby moves from 3.2 to 4.0, OpenSSL upgrades from 3.0 to 3.5 (with TLS 1.3 as the default), and Puppet Server and PuppetDB move to JDK 21 and Jetty 12. PostgreSQL 17 replaces PostgreSQL 14 as the bundled database.

The good news: **the Puppet language itself is largely unchanged from Puppet 8.** Most existing manifests, Hiera data, and built-in resource types will continue to work as they do today. Your upgrade effort will concentrate on a handful of areas — principally custom Ruby code, integrations that depend on OpenSSL or SHA-1, and the operating systems your nodes run on.

### The short version — what to focus on

- **Custom Ruby code** (custom facts, functions, types, providers): test against Ruby 4.0 before upgrading.
- **Operating systems:** Ubuntu 18.04 and Ubuntu 20.04 agent support is removed (Ubuntu 20.04 is also removed from primary server support). See Section 5 for the full list of additions and removals.
- **SHA-1 is removed.** Move any SHA-1-dependent certificates or workflows to SHA-256 or stronger.
- **OpenSSL moves to 3.5** with TLS 1.3 as default. Recompile anything built against Puppet's bundled OpenSSL and verify integrations.
- **JDK 21 and PostgreSQL 17** are required for Puppet Server and PuppetDB. The PE installer handles both — plan for extra time during the upgrade window.
- **Deferred functions** are now pre-processed before catalog application. Review any code that relied on the Puppet 8 timing.
- **Modules:** update the Forge modules you depend on and run `pdk update` on any modules you maintain.

---

## 2. What is changing

The table below covers the changes most likely to require your attention. It is not exhaustive — for a complete list of deprecations and removals, see the PE 2026.0 release notes (linked in Section 10).

| Area | Puppet Enterprise 2025.y (Puppet 8) | Puppet Enterprise 2026.y (Puppet 9) | What it means for you |
|---|---|---|---|
| **Ruby runtime** | Ruby 3.2 | Ruby 4.0 (4.0.5) | Audit and test custom facts, functions, types, and providers. |
| **OpenSSL** | OpenSSL 3.0 | OpenSSL 3.5 (TLS 1.3 default) | Recompile anything built against Puppet's bundled OpenSSL; verify integrations and cipher suites. |
| **Signing digest** | SHA-1 supported | SHA-1 removed | Move SHA-1-dependent certificates or workflows to SHA-256 or stronger **before** upgrading. |
| **JDK (Puppet Server / PuppetDB)** | JDK 11 | JDK 21 | The PE installer handles this. Allow additional time in your upgrade window. |
| **JRuby** | JRuby 9.4 | JRuby 10.1 | Review any custom Java-based extensions for JDK 21 compatibility. |
| **Web server (Puppet Server / PuppetDB)** | Jetty 9 | Jetty 12 | No direct customer action required; included in the PE upgrade. |
| **PostgreSQL** | PostgreSQL 14 | PostgreSQL 17 | The PE installer upgrades the bundled database. Confirm backups first and allow extra time. |
| **Deferred functions** | Post-catalog (lazy evaluation, `preprocess_deferred = false`) | Pre-processed (`preprocess_deferred = true`) | Restores Puppet 7 behaviour. Review code that depends on when deferred functions run. |
| **PSON serialization** | Not used by default; legacy add-on support | PSON support fully removed | Migrate any code that relies on PSON or `multi_json` to JSON. |
| **Windows encoding** | Default external encoding varies by locale | UTF-8 default | Convert configuration files and command output using non-ASCII characters to UTF-8 first. |
| **Windows installer and toolchain** | WiX 3.x, legacy MSVC | WiX 5.x, UCRT-based toolchain | Validate custom MSI wrappers or deployment scripts; check compatibility if you compile Windows gems. |
| **FIPS cryptography (PE)** | OpenSSL 3.0.9 FIPS provider | OpenSSL 3.1.2 FIPS provider | Review FIPS-enabled deployments before upgrading. |
| **CA storage** | File-backed CA storage | Database-backed CA storage by default | Improved reliability. The migration is handled automatically; no pre-action required unless you have customised CA settings. |
| **Supported platforms** | Some end-of-life OS versions still supported | End-of-life versions removed; new versions added | See Section 5. Migrate affected nodes before upgrading. |
| **Puppet language** | Baseline | Largely unchanged | Most manifests and modules should continue to work. |

---

## 3. What is not changing

Much of what you rely on every day stays the same:

- **Puppet language:** existing manifests and modules should continue to work without changes.
- **Structured facts:** no changes — your fact references stay the same.
- **Strict mode:** no changes to strict mode enforcement.
- **Hiera:** configuration and data are unchanged.
- **Built-in resource types:** these behave as before.

---

## 4. Changes in detail, and what to do

### 4.1 Ruby 4.0 and custom code

Puppet Enterprise 2026.0 ships with Ruby 4.0 (4.0.5). Ruby-based extensions — custom facts, functions, types, providers, and report processors — are where you are most likely to encounter issues. The most common causes are removed methods and changed behaviour in Ruby's standard library.

**What to do:**

1. Test all custom facts, functions, types, providers, and report processors against Ruby 4.0.
2. Update to **PDK 4.0** (or PDK 3.8.0 at minimum). It adds Ruby 4 validators so you can find and fix issues while still running Puppet 8.
3. Check custom facts for the `Kernel.open` pipe form. Ruby 4.0 no longer allows opening a subprocess by passing a string that begins with a pipe character (`|`):

   | No longer supported | Replace with |
   |---|---|
   | `open('| <command>') { \|pipe\| ... }` | An explicit subprocess call such as `IO.popen`, or within custom facts, `Facter::Core::Execution.execute`. |

4. Review Ruby gems your code depends on; update `metadata.json` and your Gemfile to Ruby 4-compatible versions.
5. Review any Bolt dependency in your modules — Bolt must be at a version that supports Ruby 4.
6. Review any custom Java-based extensions for JDK 21 compatibility.

---

### 4.2 OpenSSL 3.5, TLS 1.3, and SHA-1 removal

PE 2026.0 bundles OpenSSL 3.5, upgraded from 3.0 in PE 2025.y. This upgrade resolves multiple OpenSSL-related security issues, makes TLS 1.3 the default protocol version, and introduces support for post-quantum cryptography algorithms including ML-KEM, ML-DSA, and SLH-DSA.

As part of this modernisation, **SHA-1 is removed** as a signing digest.

**What to do:**

- Identify certificates, tooling, or workflows that still depend on SHA-1 and move them to SHA-256 or stronger **before upgrading.**
- Recompile any application built against Puppet's bundled OpenSSL, and verify integrations that use it.
- Validate the cipher suites your integrations require, and update development environments to match.
- **FIPS customers:** PE 2026.0 uses the OpenSSL 3.1.2 FIPS provider. Review the FIPS-enabled PE documentation before upgrading.

---

### 4.3 Deferred functions are pre-processed by default

In Puppet 8, `preprocess_deferred` defaulted to `false`, so deferred functions were evaluated lazily at catalog application. In Puppet 9 the setting defaults to `true`, so deferred functions are processed before the catalog is applied — restoring the Puppet 7 behaviour.

**What to do:** if your code depends on deferred functions running at catalog-application time, refactor it to work with the new default. Pay particular attention to custom types and providers.

---

### 4.4 PSON support removed

If any of your code relies on PSON or on the `multi_json` library, migrate to JSON before upgrading. Confirm that no binary data is being placed in catalogs without using the `Binary` data type or the `binary_file` function.

---

### 4.5 Puppet Server and PuppetDB

Puppet Server now runs on JRuby 10.1 and requires **JDK 21 at minimum**. Its embedded web server moves to Jetty 12. PuppetDB 9 likewise requires JDK 21 and Jetty 12. Support for JDK 8 and JDK 11 is removed.

**The PE installer handles the JDK 21 and PostgreSQL 17 upgrades for you.** Plan for additional time in your upgrade window to allow for the PostgreSQL 14 → 17 database migration.

**Other things to check:**

- **Customised `bootstrap.cfg`:** if you have edited this file (for example, to prevent certain services from starting), document your changes. The upgrade adds a new, uncustomised `bootstrap.cfg` and leaves your old file in place; you will need to re-apply your changes to the new file.
- **Status endpoint authentication:** by default, `/status/v1/services` now requires an authenticated client. `/status/v1/simple` remains unauthenticated, so load balancer health checks should use that endpoint.
- **PuppetDB access controls:** PuppetDB 9 enables its certificate allowlist by default, and its `/metrics` endpoint denies access by default. If you have customised PuppetDB or Puppet Server connection settings, review the PuppetDB release notes before upgrading.

---

### 4.6 Patch management reporting

Patching tasks now report failures that occur while packages are being installed, rather than showing an overall success. Advanced Patching flags failed Windows patch runs as failures in the patch runs report, so your reports reflect what actually happened.

**What to do:** review any automation or alerting that consumes patch run results, as runs that previously appeared successful may now correctly show failures.

---

### 4.7 Reliable CA storage migration and recovery

PE 2026.0 uses database-backed CA storage by default. Several improvements make moving existing CA data to the database — and recovering afterward — more reliable:

- Puppet runs no longer fail after CA cleanup.
- Missing on-disk CA files are handled gracefully.
- Mismatched backup restores are rejected up front.
- Fresh installs and imports are more reliable.
- Recovery no longer writes other nodes' settings into the primary.

**What to do:** no pre-action required unless you have heavily customised CA settings. If you have a non-standard CA configuration, review the CA migration documentation before upgrading.

---

### 4.8 Windows agents

- **UTF-8 by default.** Puppet now uses UTF-8 as the default external encoding on Windows, aligning with the wider Ruby ecosystem. Most current Windows systems already default to UTF-8. If you have Puppet configuration files, resource names, or command output containing non-ASCII characters encoded as Windows-1252 or ISO-8859-1, convert them to UTF-8 before upgrading.
- **Installer and toolchain.** The Windows installer moves to WiX 5.x and the build toolchain to UCRT. Impact is low for most customers, but validate any custom MSI wrappers or deployment scripts, and verify compatibility if you compile Windows gems.
- **Windows 10 (x86_64)** is among the removed agent platforms (see Section 5.3). Windows 11 remains supported.

---

### 4.9 Security hardening

PE 2026.0 includes a broad security refresh covering Git tooling (used by r10k), nginx, Jetty, logging libraries, FIPS cryptography, and the toolchain used to build PE client tools. Critical-severity vulnerabilities are included in this refresh. Additional hardening includes:

- **Stricter SSH key validation.** Malformed SSH keys — for example, those containing embedded newline characters — are now rejected, preventing unsafe content from being written to managed files.
- **Improved autoloader validation.** `puppet resource` now validates autoloader inputs more strictly, helping prevent unintended code loading through user-controlled values.
- **Updated curl** (8.20.0 → 8.21.0), addressing multiple CVEs.
- **Logging library updates** addressing CVE-2026-9828, CVE-2026-10532, and CVE-2026-13006. Note: these fixes are **not** available in the PE 2023.8.x line.

> **LTS customers (PE 2023.8.x):** PE 2023.8.12 (the final LTS security release) includes FIPS cryptography updates and Git tooling fixes but does **not** include the logging library (logback-core) fixes listed above, as the 2023.8 line uses an older upstream branch. End of support for PE 2023.8.x is **February 27, 2027**.

---

## 5. Operating system and platform support

PE 2026.0 removes support for several operating systems that have reached vendor end of life, and adds support for newer ones. **Plan your OS migration alongside your PE upgrade** — agents on removed platforms must be migrated before or immediately after upgrading.

> **Always verify your specific OS versions and architectures against the official [Puppet Enterprise supported operating systems](https://help.puppet.com/pe/current/topics/supported_operating_systems_and_devices.htm) page before scheduling your upgrade.** The tables below reflect PE 2026.0.0 as of October 2026 and may not reflect later patch releases.

---

### 5.1 Primary server platforms in PE 2026.0

The following operating systems are supported for the PE primary server in PE 2026.0.0 (all x86_64 / amd64):

| Operating system | Versions supported | Notes |
|---|---|---|
| Amazon Linux 2023 | 2023 | |
| EL (AlmaLinux, Oracle Linux, RHEL, Rocky Linux) | 8, 9 | |
| RHEL 10 | 10 | RHEL only |
| RHEL 8 FIPS | 8 | FIPS-enabled deployments only |
| SLES | 15 | |
| Ubuntu | 22.04, 24.04, **26.04** | 26.04 added in PE 2026.0 |

> **Ubuntu 20.04 primary server support has been removed** in PE 2026.0. If your PE primary server currently runs Ubuntu 20.04, plan an OS upgrade to 22.04 or later before migrating to PE 2026.0. Major OS upgrades to the primary server require a [backup and restore of PE](https://help.puppet.com/pe/current/topics/backing_up_and_restoring_pe.htm).

---

### 5.2 Agent platforms in PE 2026.0

The following platforms are available as agent repos in PE 2026.0.0:

| Operating system | Versions / architectures |
|---|---|
| AIX | 7.2 (ppc), 7.3 (ppc) |
| Amazon Linux 2023 | x86_64, aarch64, FIPS (x86_64) |
| Debian | 11 (amd64, aarch64), 12 (amd64, aarch64), 13 (amd64, aarch64) |
| EL (AlmaLinux, Oracle Linux, RHEL, Rocky Linux) | 8 (x86_64, aarch64, ppc64le), 9 (x86_64, aarch64, ppc64le), 10 (x86_64, aarch64) |
| RHEL FIPS | 8 (x86_64), 9 (x86_64) |
| Fedora | 41 (x86_64) |
| macOS | 14 Sonoma (x86_64, arm64), 15 Sequoia (arm64), 26 Tahoe (x86_64, arm64) |
| SLES | 12 (x86_64), 15 (x86_64) |
| Solaris | 11 (i386, sparc) |
| Ubuntu | 22.04 (amd64, aarch64), 24.04 (amd64, aarch64), **26.04 (amd64, aarch64)** |
| Windows | Windows Server 2012/2016/2019/2022/2025, Windows 8/10/11 (x64); FIPS (x64) |

---

### 5.3 Platform removals

The following platforms have been removed in PE 2026.0 (agent and/or primary server, as noted):

| Removed platform | Removed from | Recommended migration target |
|---|---|---|
| Ubuntu 18.04 (amd64, aarch64) | Agents | Ubuntu 22.04 or later |
| Ubuntu 20.04 (amd64, aarch64) | Agents and **primary server** | Ubuntu 22.04 or later |
| Amazon Linux 2 | Agents | Amazon Linux 2023 |
| RHEL 7 / CentOS 7 | Agents | RHEL 8 or later (or compatible distribution) |
| Debian 10 | Agents | Debian 11 or later |
| Fedora 36, 40 | Agents | Fedora 41 or later |
| macOS 13 (Intel and Apple silicon) | Agents | macOS 14 (Sonoma) or later |
| Windows 10 (x86_64) | Agents | Windows 11 |

> **Need more time on an older operating system?** Extended agent support is available for platforms that have been removed. Contact your Puppet account team to discuss options if you cannot migrate before upgrading.

---

### 5.4 New platforms added

| New platform | Added to | Notes |
|---|---|---|
| Ubuntu 26.04 (amd64, aarch64) | Primary server and agents | |
| AlmaLinux 10 (x86_64, aarch64) | Agents | |
| Rocky Linux 10 (x86_64, aarch64) | Agents | |
| macOS 26 Tahoe (x86_64, arm64) | Agents | |
| Debian 12 armhf | Agents | Requires manual installation |

---

## 6. Modules

### 6.1 Puppet-supported (puppetlabs) modules

Perforce is updating supported modules on the Forge for Puppet 9 in priority order:

| Tier | Timing | Example modules |
|---|---|---|
| **Tier 1** | Top priority | apache, apt, augeas_core, contact, docker, inifile, firewall, haproxy, java, lvm, mysql, ntp, postgresql, powershell, stdlib |
| **Tier 2** | After Tier 1 | accounts, acl, iis, kubernetes, motd, mount_iso, sqlserver, sslcertificate, tomcat, windows_env, windows_eventlog |
| **Tier 3** | After Tier 2 | influxdb, host_core, node_manager, puppet_metrics_collector, ruby-pwsh, yumrepo_core, zfs_core, zone_core |
| **Other** | As needed or on request | Modules outside the tiers are updated based on usage and customer requests. |

Module lists are examples. Check each module's Forge page for supported Puppet versions before upgrading.

---

### 6.2 What changes for modules

- **Ruby 4 compatibility:** custom types, providers, and facts written in Ruby must be reviewed.
- **Upper-bound updates:** modules that pin `puppet` below `9.x` in `metadata.json` need their upper bound raised. Running `pdk update` makes this straightforward.
- **Workflow updates:** CI and GitHub Actions workflows that reference Ruby 3.2 or specific JDK versions need updating. PDK templates handle this automatically on `pdk update`.
- **Bolt dependencies:** modules that depend on Bolt need a version of Bolt that supports Ruby 4.

---

### 6.3 Updating your own modules (step by step)

1. **Clean up first.** Remove deprecated constructs, assign data types to class parameters, replace legacy facts with structured facts, and update code for strict mode.
2. **Run `pdk update`.** This raises Puppet and Ruby upper bounds in `metadata.json`, updates CI workflows, and brings your module in line with the current template.
3. **Run `pdk validate`.** This reports syntax issues and compatibility warnings. PDK 3.8.0 and later include a Ruby 4 detection layer that flags incompatibilities.
4. **Review custom Ruby code.** Check types, providers, facts, and functions for APIs removed or changed in Ruby 4.
5. **Test against Puppet 9** and run your full test suite before moving production systems.

---

## 7. Support lifecycle and timing

Puppet Enterprise now follows a **Latest / Latest-1** model, replacing the earlier long-term support (LTS) model. The Puppet components in each release follow that release's maintenance and end-of-life timeline.

| Release track | Support level | Key dates |
|---|---|---|
| **PE 2026.y (Puppet 9) — Latest** | Full active support: new features, security patches, defect fixes, technical support | Released August 2026. Remains Latest until PE 2027.0 ships (projected August 2027). End of maintenance and support projected around August 2028. |
| **PE 2025.y (Puppet 8) — Latest-1** | Limited active support: security patches, defect fixes, technical support | Latest-1 until PE 2027.0 ships (projected August 2027), after which PE 2025.y reaches end of maintenance and support. |
| **PE 2023.8 LTS — Extended support period** | Critical security and bug fixes only; no new features or platform additions | **End of maintenance and support: February 27, 2027.** Begin planning your upgrade to PE 2025.y or 2026.y now. |

> Any Puppet Enterprise version older than Latest-1 receives no security patches, defect fixes, or technical support. Dates marked "projected" may change — the [Puppet Enterprise lifecycle policy](https://puppet.com/misc/puppet-enterprise-lifecycle) is the authoritative source.

---

## 8. Choosing your upgrade path

Your path depends on which version of PE you run today.

| Starting point | Target | Relative effort | Summary |
|---|---|---|---|
| PE 2025.y (Puppet 8) | PE 2026.y (Puppet 9) | Medium | Prepare code and platforms, then upgrade PE. JDK 21 and PostgreSQL 17 are handled by the installer. |
| PE 2023.8 LTS (Puppet 8) | PE 2026.y (Puppet 9) | Higher | Two-step upgrade via PE 2025.y strongly recommended. Plan early — end of support is February 27, 2027. |

---

### 8.1 PE 2025.y to PE 2026.y

1. **Check your platforms.** Migrate any nodes and infrastructure hosts running removed operating systems (Section 5.3). Pay particular attention to Ubuntu 18.04 and 20.04 agents and any Ubuntu 20.04 primary server.
2. **Prepare your code and modules.** Test custom Ruby code against Ruby 4.0 (update to PDK 4.0 or PDK 3.8.0 or later first), run `pdk update` on your modules, and review PSON, SHA-1, and deferred-function usage (Sections 4.1–4.4).
3. **Review customisations.** Document any `bootstrap.cfg` changes and plan for the status endpoint and PuppetDB access changes (Section 4.5).
4. **Review patch management reporting.** Update any automation or alerting that consumes patch run results (Section 4.6).
5. **Test in a staging environment** that mirrors production, and confirm the upgrade succeeds there before scheduling your production window.
6. **Take a verified backup of your PE installation.**
7. **Upgrade Puppet Enterprise to 2026.y.** PostgreSQL 14 → 17 and JDK 11 → 21 are both handled by the installer — allow additional time.
8. **Upgrade agents** in stages after the infrastructure upgrade is verified, starting with non-production groups.

---

### 8.2 PE 2023.8 LTS to PE 2026.y

PE 2023.8 reaches end of maintenance and support on **February 27, 2027** — start planning now. A two-step upgrade is strongly recommended:

1. **Upgrade to PE 2025.y (Puppet 8) first**, and verify that your environment is healthy.
2. **Then upgrade to PE 2026.y (Puppet 9)**, following the steps in [8.1](#81-pe-2025y-to-pe-2026y).

This path carries higher effort because you pass through two PE upgrades. Our Support and Professional Services teams can help you plan the sequence and schedule.

> **Also note:** PE 2023.8.12 does not include the logging library (logback-core) CVE fixes delivered in PE 2026.0 and PE 2025.12.0. Upgrading to a current release addresses this gap.

---

### 8.3 Not ready for Puppet 9 yet?

PE 2025.y remains supported as Latest-1 until PE 2027.0 ships (projected August 2027 — see Section 7). The preparation work — PDK Ruby 4 validation, module updates, and OS migration — can be done while you are still running Puppet 8, making the eventual upgrade smoother.

---

## 9. Readiness checklist

Work through this list with your team. Items are listed roughly in the order we recommend.

### Platform and infrastructure

- [ ] Inventory all operating systems and architectures for agents, the PE primary server, compilers, and PuppetDB hosts.
- [ ] Identify nodes on removed platforms (Section 5.3) and schedule OS migrations — particularly Ubuntu 18.04 and 20.04 agents, and any Ubuntu 20.04 primary server.
- [ ] Confirm backups of your PE installation are current and verified.

### Code and modules

- [ ] Test custom facts, functions, types, providers, and report processors against Ruby 4.0.
- [ ] Search custom facts for `open('|` pipe usage and replace with `IO.popen` or `Facter::Core::Execution.execute`.
- [ ] Identify SHA-1 usage in certificates, integrations, and workflows; move to SHA-256 or stronger.
- [ ] Recompile anything built against Puppet's bundled OpenSSL; validate cipher suites and integrations.
- [ ] Check for PSON or `multi_json` dependencies and migrate to JSON.
- [ ] Review custom types and providers that use deferred functions (`preprocess_deferred` now defaults to `true`).
- [ ] Update Forge modules and your own modules (`pdk update`, `pdk validate`).

### Windows

- [ ] Convert any configuration files, resource names, or command output using non-ASCII characters to UTF-8.
- [ ] Validate custom MSI wrappers or deployment scripts for WiX 5.x compatibility.

### PE infrastructure

- [ ] Review `bootstrap.cfg` customisations — document changes; the upgrade does not overwrite your file.
- [ ] Plan for the status endpoint authentication change (`/status/v1/simple` for health checks).
- [ ] Review PuppetDB certificate allowlist and `/metrics` access settings.
- [ ] For FIPS deployments: review the OpenSSL 3.1.2 FIPS provider documentation.
- [ ] Review patch management reporting and update any downstream automation.
- [ ] Review CA storage settings if you have a non-standard CA configuration.

### Testing

- [ ] Build a staging environment that mirrors production and run the full PE upgrade there first.
- [ ] Use PDK (`pdk validate`, `pdk test unit`) to run unit tests and validate your modules.
- [ ] Run `puppet-lint` and `puppet parser validate` on existing manifests.
- [ ] Run acceptance tests in a realistic environment before production rollout.

### Rollout

- [ ] Upgrade the PE primary server, then compilers and PuppetDB, before agents.
- [ ] Upgrade agents in stages — start with non-production groups.
- [ ] Review [server and agent compatibility](https://help.puppet.com/pe/current/topics/primary_agent_compatibility.htm) for mixed-version environments during rollout.

---

## 10. Resources and getting help

| Resource | Link |
|---|---|
| PE 2026.0 release notes | <https://help.puppet.com/pe/current/topics/release-notes-pe-x-0.htm> |
| Upgrade from Puppet 8 to Puppet 9 | <https://help.puppet.com/core/current/Content/PuppetCore/upgrading-from-puppet8-to-puppet9.htm> |
| Puppet 9 upgrade considerations (PE) | <https://help.puppet.com/pe/current/topics/puppet-9-upgrade-considerations.htm> |
| Supported operating systems (PE 2026.0) | <https://help.puppet.com/pe/current/topics/supported_operating_systems_and_devices.htm> |
| PE 2026.0.0 download page | <https://www.puppet.com/releases/202600> |
| PE lifecycle policy | <https://puppet.com/misc/puppet-enterprise-lifecycle> |
| Backing up and restoring PE | <https://help.puppet.com/pe/current/topics/backing_up_and_restoring_pe.htm> |
| Server and agent compatibility | <https://help.puppet.com/pe/current/topics/primary_agent_compatibility.htm> |
| Component versions in recent PE releases | <https://help.puppet.com/pe/current/topics/component_versions_in_recent_pe_releases.htm> |
| FIPS-enabled PE | <https://help.puppet.com/pe/current/topics/fips.htm> |
| PuppetDB release notes | <https://help.puppet.com/pdb/current/topics/release_notes.htm> |
| Puppet Server release notes | <https://help.puppet.com/core/current/Content/PuppetCore/server/release_notes.htm> |
| PDK documentation | <https://help.puppet.com/pdk/current/topics/pdk.htm> |
| Extended agent support | <https://www.puppet.com/extended-agent-support> |

> **We are here to help.** Contact Puppet Support or your Perforce account team with questions, to arrange a readiness review, or to engage Puppet Professional Services for upgrade planning and execution.

---

## Appendix A — Sources

This guide was compiled from the following sources. Where sources conflicted, the official Puppet documentation and lifecycle pages were treated as authoritative. Content was retrieved in October 2026.

### A.1 Perforce-provided materials

| Source | Type | Used for |
|---|---|---|
| *Puppet 9 Readiness: What's New, What's Changing, & What You Need to Do* (July 2026) | Perforce webinar slide deck (PDF) | Component changes, what is unchanged, lifecycle tracks, module tiers, module update steps, upgrade paths and effort, platform end-of-life guidance. |
| *Puppet 8 vs. Puppet 9: Customer Upgrade Considerations* | Perforce comparison document (PDF) | Puppet 8 vs Puppet 9 comparison (Ruby, OpenSSL, SHA-1, Windows installer and toolchain, platform support), pre-upgrade action list. |

### A.2 Official Puppet documentation and announcements

| Source | Used for |
|---|---|
| **Puppet Enterprise 2026.0, 2025.12.0, and 2023.8.12 Are Here** (Gavin Patton, DEV Community, Oct 2026) — <https://dev.to/puppet/puppet-enterprise-20260-2025120-and-2023812-are-here-36ic> | PE 2026.0 features: Puppet 9 foundation, patch management reporting, CA storage improvements, security refresh, platform additions and removals, PE 2025.12.0 and PE 2023.8.12 details, logging CVE note for LTS customers. |
| **PE 2026.0.0 release download page** — <https://www.puppet.com/releases/202600> | Full agent platform table (OSes, versions, and architectures), primary server platforms, client tools platforms. |
| **Supported operating systems and devices (PE 2026.0)** — <https://help.puppet.com/pe/current/topics/supported_operating_systems_and_devices.htm> | Primary server platforms including Ubuntu 22.04, 24.04, 26.04; agent Ubuntu versions including 26.04 addition and 18.04/20.04 removal. |
| **Upgrade from Puppet 8 to Puppet 9** (Puppet platform documentation, 9.1.0 edition) — <https://help.puppet.com/core/current/Content/PuppetCore/upgrading-from-puppet8-to-puppet9.htm> | Ruby 4.0 changes (`Kernel.open`), deferred functions, FIPS, `bootstrap.cfg`, status endpoint, Windows UTF-8, module upgrade steps, testing guidance. |
| **Puppet 9 upgrade considerations (PE)** — <https://help.puppet.com/pe/current/topics/puppet-9-upgrade-considerations.htm> | PE-specific upgrade considerations: custom facts, OpenSSL, deferred functions, FIPS. |
| **Puppet 9.0 release overview** (Jason St-Cyr, Perforce) — <https://jasonstcyr.com/2026/09/09/puppet-core-9-0-and-8-21-released-ruby-4-0-openssl-3-5-platform-changes-and-security-hardening/> | Ruby 4.0.5, OpenSSL 3.5 and TLS 1.3 default, PSON removal, Jetty 12, security hardening (SSH keys, autoloader, curl), PDK 3.8.0 Ruby 4 validators. |
| **Puppet Enterprise lifecycle policy** — <https://puppet.com/misc/puppet-enterprise-lifecycle> | Latest/Latest-1 model, PE 2023.8 EOMS February 27, 2027, PE 2025.y transition to Latest-1. |
| **PuppetDB release notes** — <https://help.puppet.com/pdb/current/topics/release_notes.htm> | PuppetDB 9 JDK 21 and Jetty 12 requirements, certificate allowlist and `/metrics` defaults. |
| **Puppet Server release notes** — <https://help.puppet.com/core/current/Content/PuppetCore/server/release_notes.htm> | Puppet Server 9 JRuby, JDK, and Jetty updates. |
| **Puppet platform lifecycle** — <https://help.puppet.com/core/current/Content/PuppetCore/platform_lifecycle.htm> | Component versions in puppet-agent 9.0.0 (Ruby 4.0.5, Facter 4.21.0). |

### A.3 Further reading referenced by the sources above

- Ruby 4.0 release notes: <https://github.com/ruby/ruby/blob/master/doc/NEWS/NEWS-4.0.0.md>
- Ruby 4.0 language changes: <https://rubyreferences.github.io/rubychanges/4.0.html>
- OpenSSL 3.5.0 release notes: <https://github.com/openssl/openssl/releases/tag/openssl-3.5.0>
- JDK 21 release notes: <https://www.oracle.com/java/technologies/javase/21u-relnotes.html>
- PostgreSQL 17 release notes: <https://www.postgresql.org/docs/release/17.0/>
- PE 2026.0 full release notes: <https://help.puppet.com/pe/current/topics/release-notes-pe-x-0.htm>
- Puppetlabs modules tiered review cycles: <https://dev.to/puppet/puppetlabs-modules-now-have-tiered-review-cycles-42ob>

---

## Appendix B — Disclaimer

**AI-generated content.** This document was created with the assistance of artificial intelligence (Claude, developed by Anthropic) from the sources listed in Appendix A. AI-generated content can contain mistakes, omissions, or outdated statements, even when drawn from reliable sources. This document should not be treated as a substitute for the official Puppet Enterprise documentation, release notes, or guidance from Perforce.

**Subject to change.** The information in this guide reflects publicly available materials as of October 2026. Software versions, component requirements, supported platforms, product behaviour, and lifecycle dates (particularly those marked "projected") are subject to change without notice. Later releases may differ from what is described here.

**Discuss with your TAM.** Every environment is different. Before planning or carrying out an upgrade, we recommend reviewing the current official documentation for your exact versions and discussing your plans, timing, and risks with your Technical Account Manager (TAM), Puppet Support, or Puppet Professional Services.

**No warranty.** This guide is provided for general planning purposes only, without warranty of any kind, express or implied. Perforce Software, Inc. is not responsible for outcomes resulting from reliance on this document. Always test upgrades in a non-production environment and take verified backups before making changes to production systems.

---

*© Perforce Software, Inc. All rights reserved.*
