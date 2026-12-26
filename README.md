# k8s-infrastructure

Project-neutral Kubernetes substrate provisioning, GitOps bootstrap and
capability qualification.

## TL;DR

- Use Linux for [development and CI](docs/decisions/0012-support-linux-development-hosts.md).
- Start with the [operator quickstart](#operator-quickstart) for offline
  previews and choosing the right lifecycle.
- Check [status and evidence](#status) for the exact profile and revision
  before relying on a capability.
- Perfeng operates its existing cluster through its own pinned provider.
  A provider merge never updates a consumer selection.
- Follow the [local handoff](docs/architecture/substrate-capability.md#local-handoff)
  from provider bootstrap to consumer credentials, releases and recovery.
- Run `make verify` while editing and `make validate` before handoff.

## Operator quickstart

Choose the owner before running a command. Start in the Linux checkout.
For other capabilities, [compare profiles and rehearsal aliases](docs/profile-chooser.md).

| Situation | Start here |
| --- | --- |
| Preview a disposable selection across shells | [Use the installed command](#preview-a-disposable-selection) with one private file. No cluster access. |
| First disposable cluster | [Install networking and database controllers](docs/isolated-local-consumers.md#first-disposable-installation) with private state, offline previews and explicit cleanup. |
| Registered target | [Use the shared launcher](docs/registered-kind-targets.md#use-just) directly, through the installed command or with optional Just. Planning touches the host. |
| Retained nodes or an interrupted operation | Preserve identity and state. Follow [registered recovery](docs/registered-kind-targets.md#recover-a-stopped-operation) or [isolated recovery](docs/isolated-local-consumers.md#reuse-or-recovery) for the original owner. |
| Existing consumer | Use its pinned launcher. See [Perfeng ownership](docs/local-kind.md#current-ownership-boundary) and the [recorded selection](#perfeng-selection). |
| Kubernetes patch or expiring minor | [Check deadlines and replacement choices](docs/kubernetes-maintenance.md) before changing any selection. |

### Discover commands offline

For a first cluster, go directly to the [disposable walkthrough](docs/isolated-local-consumers.md#first-disposable-installation).
It uses the checkout. The optional command below lists routes and supports
[disposable preview](#preview-a-disposable-selection), a local host check and historical OpenTofu rehearsals. Its `preview preflight` describes
`perfeng-iac-pilot-74` offline. It cannot assess your laptop or sandbox.

For discovery, follow [Linux setup](#local-setup-on-linux-amd64) through
`make doctor`. Run the following from the checkout root. The first sync
may need downloads. Keep the environment override on that command alone.
Repeating `make bootstrap` prepares the checkout's separate `.venv` for
engineering and registered operations.

```sh
UV_PROJECT_ENVIRONMENT="$PWD/.local/operator" uv sync --locked --no-dev --extra tls
.local/operator/bin/k8s-infrastructure
.local/operator/bin/k8s-infrastructure --help
.local/operator/bin/k8s-infrastructure preview --help
.local/operator/bin/k8s-infrastructure preview preflight
.local/operator/bin/k8s-infrastructure preview plan-create --profile retained-434
```

If you previously used `.venv/bin/k8s-infrastructure`, run the sync above
and use the new path. For examples using the bare command, add the
absolute path to `.local/operator/bin` to PATH. Repeat the sync after
switching provider revisions. Registered commands need their
[prepared provider checkout](docs/registered-kind-targets.md#reserve-the-target).

With no arguments the command lists routes. Use full option names with
a non-empty value as `--name VALUE` or `--name=VALUE`. Registered routes
require exactly one `--provider`. Top-level `preview` accepts `--profile`
(default `pilot`), `--plan-sha256` and `--expected-cluster-uid` at most
once each. The installed command now exits 2 on empty or repeated values,
even identical ones. Remove duplicate options from wrappers before retrying.
Use `--execute` exactly once for disposable staging and nowhere else.

The top-level `preview` shares the action and profile choices of the
[rehearsal](docs/kind-iac-rehearsal.md) parser with `python -m scripts.iac_pilot`.
It never observes the host, reads stdin, creates a plan or runs tools.
For checkout scripts, use [full option names once](docs/development/scripts-refactor.md#checkout-command-arguments).
Installed preview refuses `--execute` and retained destroy previews. Compatibility inputs
`--plan-sha256` and `--expected-cluster-uid` have no effect in preview.

For a retained profile change, follow the [reviewed transition](docs/retained-profile-transition.md).
The [historical OpenTofu commands](docs/local-kind-opentofu.md) belong to
revision `86ddee734de4903136459f7c6369d3610c1f7242`. Never use those
argument forms for a current registration.

### Preview a disposable selection

After [installing the command](#discover-commands-offline), choose an unused
consumer name, local Docker context and loopback HTTPS port. Create a new
private directory outside Git with `mkdir -m 0700 "$HOME/sandbox-kind-state"`.
Stop if it exists. In that directory save this non-secret input as
`selection.toml` with mode 0600. The containing directory is the state root.

```toml
version = 1
profile = "isolated-network-local"
consumer = "sandbox"
docker_context = "default"
https_port = 18443
```

From any shell with the command on PATH, run
`k8s-infrastructure disposable preview "$HOME/sandbox-kind-state/selection.toml"`.
Repeat that same command after reconnecting. No checkout or environment
selection is needed. The preview reads local input and ownership metadata,
never kubeconfig contents. It runs no tools and writes no state.

Expect `execution: not-performed`. Check the target, `mutations` and
`approval`, then the listener and budgets in the detailed configuration.
With `localOwner: absent` you see proposed creation. With
`matching` you see a health preview. Neither proves live identity, free
capacity or readiness. A selection grants no approval.
The `approval` field identifies the corresponding checkout action, which
uses the same target inputs. Follow the walkthrough for execution.

Use only the five fields above, an absolute path without links and a
dedicated directory. On refusal check file ownership, permissions and
port (1024–65535). For conflicting or incomplete state, stop and use
[recovery](docs/isolated-local-consumers.md#reuse-or-recovery).
[Actual installation](docs/isolated-local-consumers.md#preview-the-target)
still needs the reviewed checkout and both previews. Reuse this root,
skip its creation and match the Bash inputs to the file before proceeding.

To check a fresh target against the laptop, run the
[read-only preflight](docs/isolated-local-consumers.md#check-a-new-laptop-target)
from the matching checkout. It explicitly accesses local Docker.
Optionally [stage release inputs](docs/isolated-local-consumers.md#stage-release-inputs)
before creation to reuse verified files during installation and health checks.

## Status

Read the [decision index](docs/decisions/README.md) for **Proposed** and
**Accepted** decisions. Track delivery separately.

| Term | Evidence required |
|:--|:--|
| Implemented | A usable provider operation exists in this revision. |
| Offline verified | The named checks passed for the selected revision. Linked tests below show what to run with [the harness](docs/development/harness.md). |
| Live qualified | An authorized run passed for the recorded revision, profile, target and specific operation. Treat missing evidence as unqualified for that use. |
| Adopted | The consumer records its own selection or cutover. Check its lock before operating. |

### Capability evidence

| Implemented capability | Offline checks | Live evidence and adoption limits |
|:--|:--|:--|
| [kind](docs/local-kind.md), [Argo CD](docs/local-argocd.md) and [verified TLS metrics](docs/resource-metrics.md) on `perfeng-local` | [Lifecycle](tests/test_local_kind.py), [bootstrap](tests/test_argocd_provider.py), [metrics](tests/test_metrics_provider.py) | Perfeng adopted the provider. See the [selection below](#perfeng-selection). A pin alone cannot establish fresh metrics or controller readiness. |
| [Namespaced Workflows](docs/local-argo-workflows.md) on `perfeng-local` | [Installer](tests/test_workflows_provider.py) | Verify installation and restart separately. Consumer templates and submission authority require their own handoff. |
| [Isolated cluster](docs/isolated-local-consumers.md), [delegated Argo](docs/delegated-argo.md), [network](docs/networking-and-ingress.md) and [database](docs/database-and-storage.md) | [Identity](tests/test_consumer_kind.py), [permissions](tests/test_delegated_argo.py), [traffic](tests/test_network.py), [storage](tests/test_database.py) | Qualify delegated access on `isolated-argo-local`. On fresh `isolated-network-local` targets, verify Cilium, Gateway TLS and retained storage independently. Consumers own routes, trust and restore drills. |
| [Full-size profile](docs/isolated-local-consumers.md#full-installation-profile) and [retained transitions](docs/retained-profile-transition.md) | [Handoff](tests/test_consumer_kind.py), [capacity](tests/test_node_capacity.py), [transition](tests/test_profile_transition.py), [interruptions](tests/test_transition_drill.py) | **Implemented, unqualified** for full installation on `isolated-network-full-local`. The [live memory-only run](docs/transition-interruption-qualification.md#evidence-and-remaining-gates) at `fe0da10fe630c961f7f18cc0fd4e1ccf32be43aa` used `isolated-network-transition-test-local`. Interrupted recovery remains pending. |
| [Direct minimal-demo](docs/fleetiq-demo-target-contract.md) | [Host admission](tests/test_host_admission.py), [bootstrap](tests/test_minimal_bootstrap.py), [network](tests/test_minimal_network.py), [database](tests/test_minimal_database.py), [delegation](tests/test_minimal_delegation.py), [Argo cycle](tests/test_minimal_argo_cycle.py) | [Live qualified for cold bootstrap only](docs/minimal-bootstrap.md#qualification-boundary) at `e5f8ea3`. Installed acceptance remains unqualified. Require the book's own receipts at `db9f01b7db30a4a72581781af35c04f38f9a1ec7`. A registered recovery target cannot substitute for the capped direct profile. |
| [OpenTofu rehearsal](docs/kind-iac-rehearsal.md) and [registered targets](docs/registered-kind-targets.md) | [Pilot](tests/test_iac_pilot.py), [routes](tests/test_kind_just_routes.py), [audit](tests/test_registered_audit.py), [withdrawal](tests/test_withdrawal_audit.py) | [PR #75](https://github.com/stanimirivanov/k8s-infrastructure/pull/75) records historical laptop runs for `pilot` and `retained-434`. Require separate receipts for each registration. See [FleetIQ recovery evidence](#fleetiq-recovery) for the limits of the registered rehearsal. |

### Perfeng selection

[Perfeng's release record](https://github.com/stanimirivanov/perfeng-environment/blob/490b650dc8ea9a53fe98003693bab502ad021539/docs/local-infrastructure-release.md)
dates the initial ownership cutover to 2026-09-17. Its
[lock at consumer revision 490b650](https://github.com/stanimirivanov/perfeng-environment/blob/490b650dc8ea9a53fe98003693bab502ad021539/deployments/local-infrastructure.json)
selects provider [`59b175492aad9d4b0900d03fe04dd0b2ff60c8eb`](https://github.com/stanimirivanov/k8s-infrastructure/commit/59b175492aad9d4b0900d03fe04dd0b2ff60c8eb)
for `local-kind/perfeng-local`. Use `perfeng-environment` for operations.
[Archive replay](docs/development/provider-consumer-pin-qualification.md)
checks compatibility without changing the lock or inspecting a running cluster.

### FleetIQ recovery

The [recovery contract](docs/fleetiq-demo-target-contract.md#qualification-evidence-and-limits)
identifies `kind-recovery-qualification` at
`e63865a8b02074ebc979b15e270c7b627e6fa64e`.
The [original #156 denial](docs/decisions/0015-close-expired-delegation-attempt-without-job.md#context)
proves neither successful recovery nor safe closure. The later
[installed rehearsal](https://github.com/stanimirivanov/fleetiq-deploy/issues/156#issuecomment-7446504896)
recovered an accepted Job after a lost response. Closing a window without
an accepted Job requires separate audit evidence.

## Responsibility

This repository owns reusable infrastructure capabilities:

- local kind cluster creation, identity, kubeconfig delivery and destruction;
- provider-specific network, managed Kubernetes, node, storage and access
  infrastructure;
- pinned Argo CD installation and controller-readiness validation;
- generic cluster capability and conformance checks;
- provider infrastructure IAM, cost guardrails, plan/apply/status/destroy
  boundaries and recovery documentation.

It does not own consumer namespaces, workload charts, release selections,
application credentials, database migrations, performance policies or product
acceptance. Perfeng-specific composition remains in `perfeng-environment`, and
reusable Perfeng workload packaging remains in `perfeng-k8s`.

## Planned layout

```text
clusters/
  local-kind/perfeng-local/
  oci-oke/
docs/
  architecture/
  decisions/
  development/
scripts/
tests/
```

Provider implementations remain explicit. Shared validation is preferred over
a lowest-common-denominator Terraform module.

## Development

Run `make doctor` from the checkout root before bootstrap. It checks Git,
GNU Make, **uv 0.12.5**, Python 3.12, Helm v4.1.4 and kubectl v1.35.0
(with Kustomize v5.7.1). The check is offline and needs no project
environment or cluster credentials. Use a host `python3` with the standard
library (3.12 or newer) to run the harness.

Use a full Git clone for `make verify`. The offline
[Perfeng archive replay](docs/development/provider-consumer-pin-qualification.md#automated-offline-gate)
reads a historical commit and the tracked working files.

### Local setup on Linux AMD64

Start with Git, GNU Make, `python3` with venv and pip, curl, tar and
sha256sum. If the tools already match, skip the downloads. Otherwise run
these commands once in a fresh checkout. They install into ignored
`.local/` directories and leave system tools unchanged.

```sh
python3 -m venv .local/toolchain
.local/toolchain/bin/python -m pip install 'uv==0.12.5'
mkdir -m 700 .local/renderers
python3 -m harness hosted-stage kubectl "$PWD/.local/renderers"
curl -fsSL https://get.helm.sh/helm-v4.1.4-linux-amd64.tar.gz -o .local/helm.tar.gz
echo '70b2c30a19da4db264dfd68c8a3664e05093a361cefd89572ffb36f8abfa3d09  .local/helm.tar.gz' | sha256sum -c - &&
  tar -xzf .local/helm.tar.gz -C .local/renderers --strip-components=1 linux-amd64/helm
```

In each new shell, put those tools first on PATH and check the versions.

```sh
export PATH="$PWD/.local/toolchain/bin:$PWD/.local/renderers:$PATH"
make doctor
```

If Python 3.12 is missing, run `uv python install 3.12` with the pinned uv
and repeat `make doctor`. Other platforms need the same tool versions for
[database](docs/database-and-storage.md#controller-overlays) and
[delegated Argo](docs/delegated-argo.md#offline-controller-rendering)
overlays and offline resource-metrics rendering.

Once doctor passes, install the locked environment (may need downloads)
and run the offline checks.

```sh
make bootstrap
make verify
```

Run `make validate` before handoff when current vulnerability data is
available. The [documentation map](docs/README.md) routes contributors to the
[harness](docs/development/harness.md), policy and operating guides. See the
local-kind and Argo CD guides for their preview, execution and staged
consumer-cutover boundaries.

## Project governance

- [Contributor workflow](CONTRIBUTING.md)
- [Engineering standards](docs/development/engineering-standards.md)
- [Architecture decisions](docs/decisions/README.md)
- [Security policy](SECURITY.md)
- [Code of conduct](CODE_OF_CONDUCT.md)
- [Perfeng cross-repository roadmap](https://github.com/stanimirivanov/perfeng-environment/blob/main/docs/roadmap/milestones.md)

The repository boundary originates in
[Perfeng ADR 0004](https://github.com/stanimirivanov/perfeng-environment/blob/main/docs/adr/0004-separate-kubernetes-infrastructure.md).
The actual repository name is recorded in local ADR 0001.

## License

See [LICENSE](LICENSE).
