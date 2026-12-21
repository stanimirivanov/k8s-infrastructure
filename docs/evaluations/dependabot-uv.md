# Dependabot uv compatibility

## TL;DR

- Hosted uv proposals remain **unqualified** for this project. The existing
  [Actions updater](../../.github/dependabot.yml) stays unchanged.
- The [manual update procedure](../development/dependency-policy.md#update-a-python-dependency)
  worked with the exact laptop toolchain in a disposable copy.
- Recheck when the updater can respect the required version, or when that
  pin changes. Hosted updates are **production-optional**.

## What the hosted evidence establishes

Reviewed for [#406](https://github.com/stanimirivanov/k8s-infrastructure/issues/406)
on 2026-12-21 at `e8e5e8a`. GitHub's [support matrix](https://docs.github.com/en/code-security/reference/supply-chain-security/supported-ecosystems-and-repositories)
lists the `uv` ecosystem at v0.11. The
[updater image source](https://github.com/dependabot/dependabot-core/blob/f34ccb45913947c899d7bc478b9359c60b2955d8/uv/Dockerfile#L16)
selects 0.13.7. Its [lock updater](https://github.com/dependabot/dependabot-core/blob/f34ccb45913947c899d7bc478b9359c60b2955d8/uv/lib/dependabot/uv/file_updater/lock_file_updater.rb#L402-L432)
uses a targeted `uv lock --upgrade-package`. Neither source identifies
the executable deployed for a particular hosted job.

In separate copies, uv 0.11.0 (a representative patch) and 0.13.7 both
exited 2 on `uv lock --check` and `uv lock --upgrade-package pyyaml==6.0.5`.
Both rejected the exact `==0.12.5` requirement before changing the lock.
Do not relax that requirement or rewrite the declaration for an updater.

There was no Dependabot uv PR in this repository. For a real generated
comparison, [OpenRailAssociation/osrd#20276](https://github.com/OpenRailAssociation/osrd/pull/20276)
changed an exact PyYAML requirement from 6.0.4 to 6.0.5 and updated
[its lock](https://github.com/OpenRailAssociation/osrd/blob/27059ca6c203d01c52ef02c56929f81e45151957/osrd_schemas/uv.lock).
Only the PR metadata and TOML were inspected. Every candidate PyYAML
artifact below matched the bot's URL, byte size and SHA-256. Its nine
additional wheels were for CPython 3.11, supported by that project.
This comparison establishes artifact agreement. It cannot establish
that Dependabot preserves our groups, extras or toolchain. No hosted
job was requested and no settings changed.

## Local comparison

On Linux x86-64 with Python 3.12.14 and uv 0.12.5, start from three
fresh copies of the same revision without virtual environments. Keep
one baseline and repeat the [targeted update](../development/dependency-policy.md#update-a-python-dependency)
in the others with `uv lock --upgrade-package pyyaml==6.0.5`. The current
range already admits that release. Repeat with `--offline` once the
registry metadata is staged. Compare locks and exports with `cmp`.
Only the PyYAML package record changed. The repeated candidate lock and
export were byte-identical. The repository retains its original lock.

| SHA-256 | Value |
| --- | --- |
| Baseline lock | `0c730dacaf4d7be186984c80717674be01eeeefda50f5c378c2bd812b26c0d68` |
| Candidate lock | `be477bb70825b3d7a14ed1e43699bb22b83c9e587e9d3b7e7cf99b0fd7dcd831` |
| Candidate export without header | `2f0d708e41c0f53634f002d59eb14cb0901c0d44be7a4c4e71b54bad49b291af` |

| Measurement | Baseline | Candidate |
| --- | ---: | ---: |
| PyYAML | 6.0.3 | 6.0.5 |
| PyYAML artifacts including sdist | 39 | 57 |
| Installed third-party packages | 71 | 71 |
| Exported third-party releases | 73 | 73 |
| Exported SHA-256 hashes | 1,238 | 1,256 |
| Audited releases | 73 | 73 |
| Known vulnerabilities or adverse statuses | 0 | 0 |

- **Inputs.** Both environments covered dev, build, audit and mutation
  groups and tls, registered-declarations and host-admission extras.
  Clean locked offline sync with staged packages passed. A second sync
  with `--check` required no changes. The export and advisory counts
  include the two marker-dependent releases absent from this installation,
  `colorama` and `pyyaml-ft`. The local project is excluded.
- **Integrity.** Both copies passed the five
  [supply-chain tests](../../harness/tests/test_supply_chain.py) and
  `make supply-chain`. For an independent check parse the requirements
  export with `pip_requirements_parser.RequirementsFile.from_file` in the
  locked audit environment. Compare each name, exact version and sorted
  `hash_options` with that release's wheel and sdist hashes in TOML.
  Both matched exactly, including inactive markers.
- **Refusal.** In disposable copies of both results, change only
  `project.version` from 0.1.0 to 0.1.1 without relocking. With
  `UV_OFFLINE=1`, lock check, locked sync, export and audit each refused
  stale input. `make supply-chain` stopped before export. Neither lock changed.
- **Advisories.** `uv audit --locked --output-format json` reported the
  totals above with OSV access. The baseline `uv audit --locked --offline`
  control lacked cached query data and failed. Treat that as incomplete.
  A valid hashed export alone gives no vulnerability verdict.

## Recheck threshold

Before enabling proposals, obtain a representative generated update for
this project's exact required uv version, declarations and lock. Verify
the updater's effective version, review all changed inputs and rerun the
comparison including refusal controls. Require reproducible locks, exact
artifact coverage and a complete advisory result. Seek separate approval
for a bounded uv schedule and PR limit while preserving Actions updates.
