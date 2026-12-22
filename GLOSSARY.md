# Kubernetes substrate

The infrastructure provider provisions Kubernetes targets and grants scoped
access to consumers.

## Language

**Closed without an accepted Job**:
An expired delegation attempt whose launch access has ended and for which
the provider has established that no eligible submission produced or can
still produce a Job.

**Profile**:
A reviewed topology and capability selection. A consumer pin selects a
provider revision. Neither a profile name nor a revision identifies a live
cluster. Use the [profile chooser](docs/profile-chooser.md) and the
[status vocabulary](README.md#status).

**I01**:
The [isolated cluster lifecycle](docs/isolated-local-consumers.md), including
private state, node identity and confirmed disposal. Related labels are
I02 for [delegated Argo](docs/delegated-argo.md), I03 for
[networking and trusted ingress](docs/networking-and-ingress.md) and I04
for [database and storage](docs/database-and-storage.md).

**Stage B**:
In the [FleetIQ retained transition](docs/migrations/fleetiq-full-installation-transition.md),
the separately approved activation of delegated Argo and consumer installation
after foundation checks and provider handoff.

**D06**:
FleetIQ Deploy's persistent installation acceptance work. A substrate
handoff is a prerequisite. Only the consumer can accept the installation.
D08 refers to separate release execution acceptance. See the
[delegation limits](docs/delegated-argo.md).
