# k8s-infrastructure

Project-neutral Kubernetes substrate provisioning, GitOps bootstrap and
capability qualification.

## TL;DR

- Development and CI require Linux; see [host support](docs/decisions/0012-support-linux-development-hosts.md).
- This repository will own reusable local and cloud Kubernetes substrates.
- It will install and qualify Argo CD, but it will not own applications that
  Argo CD reconciles for consuming projects.
- The imported local-kind and Argo CD lifecycles are cutover-ready, preserve
  the existing Perfeng identities and require explicit live execution.
- A pinned, namespace-scoped Argo Workflows add-on is available for an explicit
  local-kind release pilot; it does not install consumer workflows.
- Consumer Applications and repository credentials remain outside this
  repository.
- Perfeng records its provider cutover as accepted and remains the operator entry
  point through its immutable provider selection. Workspace changes do not update it.
- A project-neutral [isolated consumer profile](docs/isolated-local-consumers.md)
  adds explicit identities for FleetIQ and future projects, with separate
  qualification for networking, controllers and storage.
- Run `make verify` while editing and `make validate` before handoff.
- [Delegated Argo](docs/delegated-argo.md) adds opt-in isolated controllers and
  constrained release permissions, with native qualification separate from rollout.

## Operator quickstart

From the checkout on Linux, use the [pinned tools](#local-setup-on-linux-amd64).
Install the command with uv 0.12.5 and Python 3.12. The first sync may
need registry access. These examples need no credentials or cluster.

```sh
uv sync --locked
.venv/bin/k8s-infrastructure
.venv/bin/k8s-infrastructure --help
.venv/bin/k8s-infrastructure preview --help
.venv/bin/k8s-infrastructure preview preflight
.venv/bin/k8s-infrastructure preview plan-create --profile retained-434
```

With no arguments the command lists routes. The offline preview shares
the [rehearsal](docs/kind-iac-rehearsal.md) parser and output with
`python -m scripts.iac_pilot` without `--execute`. It names the action
and profile target. It never observes the host, reads stdin, creates a
plan or runs tools. The default preview profile is `pilot`. A retained
destroy preview is refused. The compatibility inputs `--plan-sha256`
and `--expected-cluster-uid` have no effect in preview. The installed
command rejects `--execute`. Use `python -m k8s_infrastructure_provider`
in the installed environment for the same interface.

- For the [base lifecycle](docs/local-kind.md), check ownership before
  choosing a state root. For a consumer-pinned target, use the consumer's
  immutable provider selection. Installing this CLI never updates a pin.
- For a [registered target](docs/registered-kind-targets.md), use
  `bash clusters/local-kind/registered-kind/run.sh --help` or optional
  `just --list kind`. For registration the installed command also accepts
  `k8s-infrastructure register --provider CHECKOUT TARGET ENVIRONMENT CANDIDATE`.
  This observes Docker and writes a private reservation. The installed
  `plan`, `apply`, `verify`, `bootstrap`, `plan-destroy` and `destroy` commands also require
  `--provider CHECKOUT` and take the same positional arguments as the
  launcher. A registered
  plan accesses the host and saves private evidence. Apply and destroy
  each require separate approval of their own exact plan and digest.
- For [retained transitions](docs/retained-profile-transition.md),
  follow the owning recovery procedure. The [archived OpenTofu examples](docs/local-kind-opentofu.md)
  belong to revision `86ddee734de4903136459f7c6369d3610c1f7242`.
- Make is for [engineering checks](#development). `make bootstrap`
  prepares tool dependencies only. Repeat `uv sync --locked` to install
  the operator command in that environment.

## Status

The opt-in [database/storage capability](docs/database-and-storage.md) adds pinned
CloudNativePG, Barman Cloud Plugin and cert-manager, explicit database namespace
authority and a non-default local Retain class. Native persistence/retention
qualification is separate from consumer backup/restore acceptance.

The opt-in [network profile](docs/networking-and-ingress.md) supplies Cilium and
Gateway APIs on fresh isolated targets, with explicit loopback HTTPS selection
and separate native traffic/TLS qualification. It does not migrate existing CNIs
or install consumer routing, certificates or host trust.

The opt-in [resource metrics capability](docs/resource-metrics.md) adds a
verified-TLS Metrics Server chart and explicit node/serving-certificate
operations. It does not deploy an Application or change the existing cluster.
Consumer selection must pin its merged provider revision and real public CA.

The repository contains its contributor harness, the initial
[substrate capability boundary](docs/architecture/substrate-capability.md), the
[local-kind lifecycle](docs/local-kind.md) and the
[Argo CD bootstrap](docs/local-argocd.md), plus the
[Argo Workflows add-on](docs/local-argo-workflows.md). Their CLIs provide offline previews
and explicit live execution with target, ownership and timeout checks.
`perfeng-environment` records the cutover as accepted on 2026-09-17 and selects
provider `5970bffa1f3d200e73d5a55e0cd4ef34ed9ef3b7`. It remains the supported
operator entry point for its existing cluster and Argo CD installation; a new
provider merge never changes that selection automatically.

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
[Perfeng ADR 0004](https://github.com/stanimirivanov/perfeng-environment/blob/main/docs/decisions/0004-separate-kubernetes-infrastructure.md).
The actual repository name is recorded in local ADR 0001.

## License

See [LICENSE](LICENSE).
