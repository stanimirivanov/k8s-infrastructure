# Dependency policy

## TL;DR

- Resolve Python 3.12 dependencies from the reviewed `uv.lock` using the uv
  version required by `pyproject.toml`.
- Add a library or external tool only for a current infrastructure capability
  after maintenance, license, security, and replacement review.
- Check [publisher proof](#addon-publisher-verification) separately from
  SHA-256 integrity. Only the pinned CNPG manifest has a staged signature.
- Keep repository verification offline after bootstrap; run vulnerability
  review separately because it needs current advisory data.
- Pin external GitHub Actions to reviewed full commit SHAs. Cluster images,
  source revisions, archives, and state identities keep exact immutable values.
- Review [Kubernetes lifecycle dates and coupled pins](../kubernetes-maintenance.md) before selecting a new node image.
- Dependabot proposes GitHub Actions updates only. Use the
  [manual Python procedure](#update-a-python-dependency) for locked changes.

## Python dependencies and external tools

Runtime Python libraries belong in project dependencies; Ruff, ty, and other
engineering tools belong in the development group. The repository requires uv
0.12.5 locally and installs that version in CI. Update declarations and
`uv.lock` together with that toolchain. A dependency needs a
current use, maintained releases, a compatible license, bounded input behavior,
and a proportionate replacement boundary. Keep dependency-only updates focused
and run `make verify` and `make supply-chain` after each update.

The test complexity comparison uses the MIT-licensed `cognitive-complexity`
library directly. This is the same locked engine used by the Flake8 CCR001
check on `src/`. Keep the two checks aligned when updating the plugin.

The development group uses Typeshed's Apache-2.0 `types-jsonschema`
stubs for strict checks of registered declarations and host admission. Keep them
aligned with the locked `jsonschema` release and remove them when it
ships equivalent typing. They add no runtime code or download step.

The development group locks pytest and pytest-socket (MIT), Hypothesis
(MPL-2.0) and Coverage.py (Apache-2.0). They provide native unittest and
doctest collection, socket blocking, generated examples and child-process
measurement. The [package gate](testing.md#offline-package-gate)
uses the JSON counts because a combined percentage can hide missing
branches. These tools stay outside the runtime wheel.

The registered lifecycle gate uses the development-only pytest-xdist
plugin and execnet (both MIT). The locked versions run two local workers
with identical collected tests and no remote worker configuration.
Serial unittest discovery exceeded the gate's five-minute budget after
adding isolated provider calls. Keep the existing timeout and test scope.
Return to serial execution once the remaining Bash adapters disappear
and measured runtime fits the gate. Neither package enters the wheel.

Import Linter and its graph library Grimp (both BSD-2-Clause) are locked
development tools for checking imports in the unpacked wheel. They run
offline in the package gate and add no provider runtime dependency.

Docker, kind, kubectl, Helm/Kustomize, Terraform/OpenTofu, cloud CLIs, and
provider scanners are explicit boundary tools. Introduce and pin each with the
capability that uses it. A tool download must have a reviewed version and a
repository-anchored integrity check before executing downloaded bytes. These
live or provider-specific prerequisites are not hidden in the Python inner
loop.

## Local accounting and readiness

Use the [shared operations](capability-api.md#shared-kubernetes-and-command-operations)
for integral byte and millicore accounting, bounded rollout and target identity.
Keep the [quantity refusal cases](../../tests/test_resource_quantities.py)
and [readiness fixtures](../../tests/test_readiness.py) when changing a
dependency. The [comparisons](../evaluations/dependencies.md) explain
where the Python client and native watches lost validation or failure detail.

## Updates and immutable identities

The verified resource-metrics capability uses maintained `cryptography` 50.x
(Apache-2.0 OR BSD-3-Clause) for signature/SAN validation and in-memory certificate
issuance. Its locked transitive libraries are CFFI (MIT-0) and pycparser (BSD-3-Clause).
Private keys never enter subprocess arguments, logs or Git. The library boundary
for issuance and request review lives in the provider's
[certificate policy](../../src/k8s_infrastructure_provider/resource_metrics/_certificates.py).
The legacy `scripts/metrics_certificates.py` import forwards to that policy.
Preview and offline Helm verification work without the optional `tls` extra. Helm v4.1.4 is an explicit
offline rendering prerequisite, installed by the reviewed CI setup action.

Hosted automation is **production-optional** for laptop operation.
Run the [offline harness](harness.md#verification-tiers) without GitHub
credentials or a hosted job. The reviewed
kind node-image digest, Argo CD release, provider archives, Terraform locks,
Git source selections, and capability identities remain exact. Changes to
those selections require their own compatibility and operational review.

## Update a Python dependency

GitHub supports uv. The [compatibility evaluation](../evaluations/dependabot-uv.md)
found no hosted update proving compatibility with our exact required version.
Keep the [Actions schedule](../../.github/dependabot.yml) unchanged. Recheck
when the required version changes or the updater can honor it. Hosted
proposals are **production-optional** and require separate authorization.

1. Use a clean checkout and run `make doctor` and `make bootstrap`.
   Review the target release, source, license and dependency impact.
   Update `pyproject.toml` only if a declaration must change. Keep the
   required uv version and all group and extra selections intact.
2. Run `uv lock --upgrade-package NAME==VERSION` with the reviewed
   distribution and version. Review `git diff -- pyproject.toml uv.lock` including
   markers, sources, transitive changes and artifact hashes. Investigate
   unrelated changes before proceeding. If the cache lacks inputs, stage
   the reviewed packages in a disposable environment while connected with
   `uv sync --locked --all-groups --all-extras --no-install-project`.
3. In a fresh environment with staged inputs run `uv lock --check --offline`,
   `uv sync --locked --offline --all-groups --all-extras --no-install-project`
   and `uv export --locked --offline --all-groups --all-extras --no-emit-project --no-header --quiet`.
   Run `uv run --locked --offline --no-sync python -m pytest -q --disable-socket harness/tests/test_supply_chain.py`.
   Repeat the targeted resolution from the same base to check reproducibility.
4. Run `make verify` and `make validate` with the
   [locked audit prerequisites](#locked-python-audit). Stop on drift,
   missing hashes, findings or unavailable advisory data. Submit declaration
   and lock changes together. For rollback restore the reviewed pair from
   the same revision and repeat locked sync and verification.

## Review an action update

Automated proposals require normal tests and review. They grant no
authority for provider changes or live operations.

External workflow steps, reusable jobs and composite steps require the
upstream commit's full 40 hexadecimal characters and a same-line release
comment such as `# v1.2.3`. This includes setup-uv. Use `./` paths within
the repository for local actions and reusable workflows. Container actions
can build a local Dockerfile or reference an image by `@sha256:` and 64
lowercase hex digits. The offline check covers workflow YAML and nested
`action.yml` or `action.yaml` files, including unignored additions.

1. For a manual or Dependabot update, confirm the owner, repository and
   release in the upstream project. Resolve the release to its commit
   (peel annotated tags), verify the action or workflow file at that commit
   and review the upstream diff. Record the evidence in the PR. Keep the
   release comment aligned. Offline checks validate syntax and reviewed
   wiring, not upstream ownership or the tag-to-commit mapping.
2. Run `REFACTOR_BASE=origin/main uv run --locked --offline --no-sync python -m harness check script-sprawl`
   after bootstrap. Match each changed step to its file, job and identity.
   Compare inputs, environment, secrets, permissions, conditions, checkout
   revisions and surrounding shell with the base. Separate unrelated changes
   before accepting a new fingerprint. A digest covers selected fields only.
3. For each reviewed change update only that `inventory.ci` row's `command`
   and reported `sha256` in [the manifest](../../harness/manifest.toml).
   Keep the step kind and independent legacy checks. Rerun the same check
   and inspect the paired diff. To roll back, [restore both files](ci-recovery.md#restore-a-workflow-step).

## Addon publisher verification

The [network inventory](../../clusters/local-kind/isolated-network-local/releases.json)
and [database inventory](../../clusters/local-kind/isolated-network-local/database/releases.json)
pin bytes. The [provider](../../src/k8s_infrastructure_provider/assets/_publisher.py)
binds the signed URL and version to a separately reviewed public key and
[detached signature](../../src/k8s_infrastructure_provider/assets/cnpg-1.30.1.sig).
Keeping proof policy outside the manifests preserves their ownership hashes.
Never accept a key or proof location supplied by a download. Unknown proof
fields are refused. Network preview and staging share the same offline
declaration check before any download. Chart and Gateway pins require
exactly version, URL and SHA-256. Individual Cilium CRDs use URL and SHA-256
with the chart version in the URL. Preview authenticates nothing.

| Pinned artifact | Locally checkable evidence |
| --- | --- |
| [CloudNativePG 1.30.1](https://github.com/cloudnative-pg/cloudnative-pg/releases/tag/v1.30.1) YAML | SHA-256 and detached ECDSA P-256 signature extracted from the publisher's Sigstore v0.3 message bundle. The raw tag and release YAML have identical SHA-256. |
| [Barman Cloud 0.15.1](https://github.com/cloudnative-pg/plugin-barman-cloud/releases/tag/v0.15.1), [cert-manager 1.21.2](https://github.com/cert-manager/cert-manager/releases/tag/v1.21.2), [Gateway API 1.6.3](https://github.com/kubernetes-sigs/gateway-api/releases/tag/v1.6.3) | Digest-only. The checked release asset lists provided YAML without matching detached proofs. |
| Cilium 1.20.3 chart and 22 raw CRDs | Digest-only. The exact chart's adjacent Helm `.prov` URL returned 404. No staged proof covers the selected CRD bytes. |
| kind 0.31.0 storage | Digest-only. The upstream source selection is fixed and the extracted YAML has a separate local hash. |

The Gateway API digest also has a GitHub release-service attestation
(in-toto release v0.2 in a DSSE envelope). Its certificate names
`https://dotcom.releases.github.com`. This is a hosting-service claim.
It provides no upstream workflow identity for this gate. The release
asset remains digest-only here. OCI image signatures, signed tags,
unrelated checksum signatures and
OpenPGP Helm provenance do not authenticate these YAML bytes. Review a new
format with its standard offline verifier before admitting it.

`make database-asset-check` and `make network-asset-check` fetch the selected
public artifacts. The transport checks SHA-256 before parsing. The offline
`verify_publisher_pin` operation verifies the same digest with the locked
`cryptography` 50.0.2 ECDSA prehashed API. It returns a publisher for an
authenticated pin and `None` for digest-only inputs. Calling it alone does
not check payload bytes. The worker keeps stdout reserved for its protocol.
Normal bootstrap includes the verifier. Minimal wheel users need the existing
`tls` extra for signed releases. A missing verifier, missing signature or
failed verification stops admission. Never remove the binding to retry.

### Database and network worker input

A release declaration can contain at most 65,536 bytes including JSON
whitespace. The checkout selectors use the provider's
`read_release_declaration` adapter for paths and supplied bytes until
their capability migrations. Both launchers check the full input before
starting a worker. Workers independently check stdin before selection.
Accepted bytes retain their original formatting.

For `Asset release declaration exceeds its byte limit`, check the size of
the reviewed release file. For `Invalid asset release JSON`, check that
the complete declaration was supplied. Restore the selected revision
before retrying. Never truncate or rewrite an admitted declaration.
These limits are independent of downloaded chart and manifest sizes.

### Review or rotate a release key

At the review boundary, authenticate the exact workflow and release using
[Cosign v3.1.6](https://github.com/sigstore/cosign/releases/tag/v3.1.6).
The runtime trusts the reviewed release key and does not repeat certificate
chain or log verification. No private key, online lookup or Cosign install
is needed for normal use. To replay this review, stage these public files
separately and check the following SHA-256 values before execution.

| Input | SHA-256 |
| --- | --- |
| Linux AMD64 `cosign-linux-amd64` | `318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6` |
| [Sigstore trusted_root.json](https://github.com/sigstore/root-signing/blob/3f9c2356942ea49edb9ee5768ea9be49ae2c2462/targets/trusted_root.json) | `6494e21ea73fa7ee769f85f57d5a3e6a08725eae1e38c755fc3517c9e6bc0b66` |
| CNPG release `cnpg-1.30.1.sigstore.json` | `ec3aef5351c4c6af1bb17991245d7abe7ff144c9d5b67c944e9ce5b8b3b71357` |
| CNPG release `cnpg-1.30.1.yaml` | Use the database inventory's `cnpg.sha256` under `assets`. |

1. In a network-disabled environment with an empty home, run
   `./cosign-linux-amd64 verify-blob --bundle cnpg-1.30.1.sigstore.json --trusted-root trusted_root.json --certificate-identity https://github.com/cloudnative-pg/cloudnative-pg/.github/workflows/release-publish.yml@refs/tags/v1.30.1 --certificate-oidc-issuer https://token.actions.githubusercontent.com cnpg-1.30.1.yaml`.
   Use the [local trust root](https://docs.sigstore.dev/cosign/system_config/custom_components/).
   Keep certificate, timestamp and transparency checks enabled.
2. Only after success, extract the leaf public key as PEM SubjectPublicKeyInfo
   from the base64 DER in `verificationMaterial.certificate.rawBytes`.
   Compare it with the key in the provider and compare the bundle's
   `messageSignature.signature` with the packaged base64 DER signature.
   The short-lived key is specific to this workflow run.
3. For an update, independently review the release identity, issuer, tool
   and trust root. Update the inventory, URL binding, key, proof, package
   data and staged source list together. Recheck a wrong identity and
   altered bytes. Run `python -m unittest tests.test_publisher`,
   `make package-check`, both asset checks, `make verify` and `make validate`.
   Treat loss of previously available publisher evidence as a review
   decision. Existing archives remain on their original pins.

## Supply-chain response

The database capability selects CloudNativePG 1.30.1, Barman Cloud Plugin 0.15.1
and cert-manager 1.21.2 (Apache-2.0 projects), with official manifests SHA-256
pinned and OCI images pinned by digest. The supported plugin requires cert-manager;
it is an explicit provider prerequisite, not an unreviewed install hook.
PostgreSQL 18.4 under the [PostgreSQL License](https://www.postgresql.org/about/licence/)
is the neutral persistence fixture, not an implicit consumer database upgrade.
The plugin sidecar includes [Barman (GPL-3.0-or-later)](https://github.com/EnterpriseDB/barman);
its license is distinct from the Apache-2.0 plugin wrapper. Runtime-image redistribution
must preserve the applicable upstream component notices and source obligations.
This introduces no Python library or custom database/backup implementation.
Kind's existing provisioner is checked against a packaged reference;
its configuration is not silently adopted or modified. Exact sources and images
live in the [database inventory](../../clusters/local-kind/isolated-network-local/database/releases.json).

The isolated network capability uses Cilium 1.20.3 and standard Gateway API
1.6.3 (Apache-2.0), with the official chart and each API manifest SHA-256 pinned.
The Cilium chart retains upstream image digests and is rendered with existing
Helm v4.1.4; schema-writing operator permissions are removed. No Cilium CLI or
additional Python dependency is introduced. Neutral live probes use go-httpbin
2.26.0 (MIT) and curl 8.23.0 (curl license), selected from maintained upstream
releases and pinned by OCI digest. They receive no product credentials. Their
boundary is [network fixtures](../../scripts/network_fixtures.py), not production
application packaging. Public source and exact selections are in the
[release inventory](../../clusters/local-kind/isolated-network-local/releases.json).

## Locked Python audit

Run `make supply-chain` separately from offline verification. The existing
PR and scheduled drift jobs use this same target. `make validate` combines
both steps. Normal `make verify` exports `UV_OFFLINE=1` to its prerequisites.
Preview commands do not call the advisory service.

1. `uv lock --check` rejects a missing or stale lock. Pinned uv 0.12.5
   exports with `--locked --offline --all-groups --all-extras --no-emit-project`.
   Keep the default hashes. Include runtime, TLS, registered declarations, host admission,
   build, development, audit and mutation dependencies. Omit only this
   project. An empty or failed export stops the check.
2. Make runs `python -m harness check-export` on the successful export
   in an isolated locked audit environment. The
   [MIT parser](https://pypi.org/project/pip-requirements-parser/32.0.1/)
   previously shipped through pip-audit. Use its public requirements API
   directly. It handles continuations, options and markers. The
   [harness](../../harness/locked_export.py) compares each release and its
   complete SHA-256 list with the lock, including inactive platform pins.
   It rejects conflicting active versions, missing hashes and incomplete
   exports. Installation still verifies downloaded bytes.
   Keep the parser restricted to generated uv output. Its release cadence
   is slow. Recheck compatibility on uv or Python changes using the
   [export tests](../../harness/tests/test_supply_chain.py). Cold setup
   needs registry access unless the audit group is staged.
3. `uv audit --locked` is the sole advisory scan. Missing OSV evidence
   is incomplete. A finding rejects the change. See the
   [harness diagnostics](harness.md#supply-chain-verification).

### Audit recovery

The [parser comparison](../evaluations/dependencies.md#locked-export-parser-comparison)
records installation costs, marker handling and advisory coverage.
Review the closure with `uv tree --locked --only-group audit` on refresh.
For rollback restore the previous Make target, audit group, lock and
matching harness code and tests together from `831da59`. Repeat
`make bootstrap`, `make verify` and `make supply-chain`. That revision
checks hash presence but cannot detect swapped hashes during preflight.

Findings are assessed for affected version, reachability,
available fix, and operational exposure. Exceptions require an owner, scope,
reason, review trigger, and expiry. If advisory data cannot be obtained, report
the command as not run and state the residual risk; do not call it passed.

Python package license metadata is not consistently reliable. Dependency
admission includes explicit human license review until a maintained, pinned
scanner and reviewed baseline are available. The harness does not claim an
automated license pass that it cannot prove.

## Kind storage reference

The [kind v0.31.0 source](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/build/nodeimage/const_storage.go)
embeds the default manifest. The tagged tree has no equivalent standalone
YAML. The generic Rancher release differs in its image pair, storage path,
default class, Linux selector and control-plane tolerations. Keep the
[extracted YAML](../../src/k8s_infrastructure_provider/assets/kind-storage.yaml)
as a comparison fixture. Copyright 2019 The Kubernetes Authors,
[Apache-2.0](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/LICENSE).
The only edits are expanding both image constants and adding provenance
comments. No provisioner code is built or installed.

The [release selection](../../clusters/local-kind/isolated-network-local/database/releases.json)
retains the original source URL, version and SHA-256 because existing
ownership labels hash the selection. The [provider](../../src/k8s_infrastructure_provider/assets/_manifests.py)
binds that source to the reviewed YAML SHA-256
`690a2b8349854bf6971c8f9f2b769dce7f1cfd415d855b9abb1f18fd2ffc869b`.
It verifies the bytes before parsing. The reference checks expected image
tags. It cannot attest a running image digest.

At release review only, stage the linked source as `const_storage.go`
in an empty private scratch directory. From that directory verify and
reproduce the reference with standard tools. Go is unnecessary.

```sh
(
  set -eu
  echo '6b6c4ff9b43c288a3c46617aebf2d658991c7dffd6f507c251c003d57d9402c6  const_storage.go' | sha256sum -c -
  awk -F'"' '
BEGIN { print "# Copyright 2019 The Kubernetes Authors. SPDX-License-Identifier: Apache-2.0"
        print "# Extracted from kind v0.31.0 const_storage.go with both image constants expanded." }
/^const storageProvisionerImage = / { provisioner = $2 }
/^const storageHelperImage = / { helper = $2 }
/^const defaultStorageManifest = / { body = 1; next }
/^`$/ { exit }
body {
    gsub(/` \+ storageProvisionerImage \+ `/, provisioner)
    gsub(/` \+ storageHelperImage \+ `/, helper)
    print
}
  ' const_storage.go > candidate.yaml
  echo '690a2b8349854bf6971c8f9f2b769dce7f1cfd415d855b9abb1f18fd2ffc869b  candidate.yaml' | sha256sum -c -
)
```

For an upgrade, check the new upstream format and license first. Review
both image tags and their digest pins, the nine documents, setup and
teardown scripts, embedded helper Pod and storage class against the
matching kind node release. Update the derivation, source selection,
packaged YAML, provider pins and normalized fixture together. Run
`uv run --locked --offline --no-sync python -m unittest tests.test_kind_storage tests.test_database_entrypoints tests.test_bounded_bootstrap`
and `make verify`. A changed selection needs a separate compatibility
review before rollout. Keep in-flight attempts on their original pin.
Roll back by using the previous complete provider revision and matching
package for future requests. Do not apply this YAML, replace the driver
or modify existing volumes.
