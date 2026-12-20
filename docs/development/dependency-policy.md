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
- GitHub Actions may use reviewed release tags or commit pins; cluster images,
  source revisions, archives, and state identities keep exact immutable values.
- Dependabot proposes GitHub Actions updates only. Python updates are manual
  and lockfile-aware until the hosted updater supports the pinned uv toolchain.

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
measurement. The [package gate](provider-coverage-qualification.md#offline-package-gate)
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

## Kubernetes quantity decision

For [#257](https://github.com/stanimirivanov/k8s-infrastructure/issues/257),
keep the [shared Decimal parser](../../src/k8s_infrastructure_provider/_quantities.py)
for exact integer bytes and millicores. The installed `quantity` operation
and the checkout imports use the same conversion rules.
The [official Python client](https://pypi.org/project/kubernetes/37.0.3/)
converts a wider quantity language. Adopting it would remove the scale
factors but still require local type, length, syntax, unit, precision,
integrality, zero and signed 64-bit checks.

The [offline tests](../../tests/test_resource_quantities.py) check a
[shared corpus](../../tests/fixtures/resource_quantities.py) of 49
examples and 780 generated cases. An independent rational calculation
checks the 13 CPU and memory scales at and around five magnitudes and
four decimal positions. All 829 passed locally even at caller precision
six. The [candidate comparison](../../harness/tests/quantity_comparison.py)
uses `kubernetes.utils.quantity.parse_quantity`, converts cores to
millicores and enforces finite integral output, range and opt-in zero.
Every disagreement was an acceptance of a locally refused input.

| Decimal precision | Example disagreements | Generated disagreements |
| --- | ---: | ---: |
| 28 (default) | 21 | 8 |
| 80 (local scaling precision) | 19 | 0 |

For example, at precision 28, `9223372036854775807.000000000000001m`
rounds to the maximum allowed millicore count. At 80 the fractional
result is rejected, but `1Mi` as CPU, `1000m` as memory, `1e3` and an
overlength zero-padded one still pass. These are local accounting
constraints. The comparison makes no claim about API server validation.

### Cost and replay

On Linux amd64 with CPython 3.12.14 and uv 0.12.5, adding the client to a
copy of the `5fdc1b2` project increased the universal lock from 47 to 71
packages and 288,208 to 554,973 bytes. All existing versions stayed fixed.
The runtime-only environment installed 27 distributions including PyYAML,
up from one. The 26 additions accounted for 96,770,940 bytes summed over
installed distribution files excluding bytecode. The repository lock stays
unchanged.

To repeat, copy `pyproject.toml`, `uv.lock` and `.python-version` to an empty
temporary directory. There, resolve with `uv add --no-sync kubernetes==37.0.3`
and stage runtime wheels with
`uv sync --locked --no-install-project --no-dev --no-build`. This preparation
may need network access. The temporary resolution is disposable and
transitive versions can change. Return to the checkout root and use that
environment's Python for
`python -m unittest harness.tests.quantity_comparison tests.test_resource_quantities`.
Normal verification runs the local corpus without installing the client.

Offline, fresh isolated Python processes in the same trial environment
imported one implementation and converted `1750m` once. Each used
`python -I` with the checkout explicitly prepended to the import path.
After one warm-up per implementation, 11 alternating runs each measured
median wall times of 15.3 ms locally and 167.4 ms for the client, including
process startup and exit. These observations inform the dependency choice
and are not timing thresholds. Revisit if another capability already
requires the client and the same refusal cases can be preserved with less
code.

## Readiness waits

For [#258](https://github.com/stanimirivanov/k8s-infrastructure/issues/258),
use the installed `k8s_infrastructure_provider.Readiness` with the selected
target's kubectl runner and deadline. Network health and delegated Argo
qualification forward to this operation until #282 and #284 migrate their
callers. Two rollout command builders become one. Two polling loops become
one for the predicates below. The package adds identity checks and bounds
the subprocess as well as the loop. No new runtime dependency or operator
step is required. The client cost measured above would also apply to a
Python watch, which would need its own target, reconnect and deadline handling.

With kubectl v1.35.0 staged, run
`python -m unittest harness.tests.readiness_comparison` from the checkout
in the locked environment. The [fixture](../../harness/tests/readiness_comparison.py)
serves synthetic responses on loopback with a private temporary config.
One run on Linux gave the following results. Calls count named resource
reads and watch streams, excluding discovery. Times include process startup
and the two-second interval for repeated reads. These are observations,
not performance thresholds.

| Transition | Operation | Processes | Calls | Seconds | Outcome |
| --- | --- | ---: | ---: | ---: | --- |
| Workflow running to succeeded | get phase and identity | 2 | 2 | 2.07 | success |
| Workflow running to succeeded | wait for Succeeded | 1 | 2 | 0.14 | success |
| Workflow running to failed | get phase and identity | 2 | 2 | 2.07 | failed on first terminal read |
| Workflow running to failed | wait for Succeeded | 1 | 2 | 1.03 | fixture timeout, failure reason lost |
| Deployment stale to ready | rollout status | 1 | 2 | 0.04 | success |
| Deployment interrupted watch | rollout status | 1 | 3 | 1.16 | success after reconnect |
| OnDelete stale to ready | get status | 2 | 2 | 2.07 | exact two-node evidence |
| OnDelete | rollout status | 1 | 2 | 0.03 | unsupported strategy |

Native replay shortens the timeout to one second, four for reconnection.
It also checks deletion, progress failure and stale-generation timeout.
The [adapter tests](../../tests/test_readiness.py) cover target binding,
deadline exhaustion and the independent HTTPRoute parent predicate.
A watch disconnect is handled inside the bounded rollout process. A
failed command is final. No watch is started by preview and no fixture
result qualifies live infrastructure.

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


Workflow `uses:` entries may use reviewed release tags or commit SHAs; the
repository policy checker does not enforce one reference style. The reviewed
kind node-image digest, Argo CD release, provider archives, Terraform locks,
Git source selections, and capability identities remain exact. Changes to
those selections require their own compatibility and operational review.

Dependabot updates GitHub Actions only. Python updates are a manual,
lockfile-aware workflow until hosted uv support is reliable for the pinned
toolchain. Every update receives normal tests and review; an automated pull
request does not establish that a provider target, cost, or state transition is
safe.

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
2. Run locked pip-audit 2.10.1 in an isolated audit environment. The
   development group includes the tools for offline tests. A cold runner
   needs registry access to stage them. `--dry-run --require-hashes --disable-pip`
   checks hash presence before filtering platform markers, without pip
   resolution or advisory queries. The parser does not download and verify
   artifact bytes. uv verifies artifacts against the lock at installation.
   The [export test](../../harness/tests/test_supply_chain.py) compares
   release pins and SHA-256 hashes with the lock.
3. `uv audit --locked` is the sole advisory scan. Missing OSV evidence
   is incomplete. A finding rejects the change. See the
   [harness diagnostics](harness.md#supply-chain-verification).

### Qualification and rollback

At the #270 review, the old lock had 50 third-party releases. Adding the
[PyPA pip-audit](https://github.com/pypa/pip-audit) CLI (Apache-2.0) and
its dependencies brought the export to 71 releases and 1,234 hashes.
It provides the maintained requirements parser used by Deploy, with
no addition to the provider wheel. Review its dependency closure with
`uv tree --locked --only-group audit` when refreshing the lock.

On Linux with CPython 3.12.14, a one-time comparison using
`pip-audit --strict --require-hashes --disable-pip` and the PyPI service
reported no known vulnerabilities in 69 releases. Markers skipped
`colorama` and `pyyaml-ft`. uv checked all 71 releases, including both
conditional pins, and reported no vulnerabilities or adverse project
statuses. Keep uv for that broader scope. The pip-audit dry run's
generic success text is suppressed to avoid presenting a parser check
as advisory evidence.

To roll back, restore the previous Make target, dependency groups, lock
and matching harness checks together from `44bd738`. Run `make bootstrap`
and `make supply-chain` again. This retains the uv advisory scan and
removes the export preflight. Requalify before changing scanners.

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
