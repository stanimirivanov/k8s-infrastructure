# ADR-0016: Verify stopped kind nodes before their first start

- Status: Proposed
- Date: 2026-12-18
- Related work: [Bounded Docker adapter #261](https://github.com/stanimirivanov/k8s-infrastructure/issues/261), [capped nodes](0008-capped-kind-node-allocatable.md)

## TL;DR

Keep an operation-scoped Docker launcher for fresh minimal-demo nodes.
Use native Docker commands to create each stopped node, inspect it and
start only the verified ID after saving the evidence. Refuse protocol drift.

## Context

The [pinned profile](../../clusters/local-kind/minimal-demo/profile.yaml)
limits the host resources available to each node from its first instruction.
Kubelet reservations change what Kubernetes can schedule later. They cannot
cap bootstrap processes or enforce the parent container's cgroup limits.

The [kind v0.31.0 node API](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/apis/config/v1alpha4/types.go#L85-L133)
exposes mounts, port mappings and kubeadm patches. It has no resource-cap
fields or stopped-node callback. The [Docker provider](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/cluster/internal/providers/docker/provision.go#L120-L244)
builds the arguments and [runs the node](https://github.com/kubernetes-sigs/kind/blob/v0.31.0/pkg/cluster/internal/providers/docker/provision.go#L380-L386)
before returning control. A later Docker update leaves an uncapped interval.

## Decision

Limit PATH interception to the selected kind process and its children.
The checkout supplies the admitted profile, private journal directory and
context-bound runner. The provider's `bounded_docker.create_node` accepts
only the reviewed Linux IPv4 node invocation. Unknown helpers, extra flags
and image changes fail before creation. There is no fallback to Docker run.

1. Reserve an exclusive claim. Use [Docker create](https://docs.docker.com/reference/cli/docker/container/create/)
   with the pinned cached image, caps, bounded tmpfs and logs, and restart disabled.
2. Save the full returned ID. Inspect that ID while stopped. Match the exact
   name, labels, image reference, CPU, memory, swap, PIDs and port bindings.
   Require a zero start time and no restarts. The API binds to loopback.
   Only an opted-in worker may publish the reviewed loopback HTTPS port.
3. Flush the observation and start intent before starting that ID. Record
   completion separately. A lost response leaves the outcome uncertain.
   Retain the claim and inspect ownership and state before recovery.
4. For HTTPS, the existing foundation step runs inside the started control
   plane before returning to kind for kubeadm. It cannot provide step 2.

## Alternatives

The [Docker SDK](https://docker-py.readthedocs.io/en/stable/containers.html)
can create a stopped container, reload its attributes and start it. It would
still require interception, equivalent daemon selection and the same journal.
It adds a client dependency and a second connection path. The native CLI
already supplies all three operations on the selected context.

## Upgrade and removal

Compare the candidate kind source and profile with the independent argv in
[the replay](../../tests/test_bounded_creation.py). Run
`uv run --locked --offline --no-sync python -m unittest tests.test_bounded_creation tests.test_bounded_bootstrap`
and `make package-check`. Require refusal on a changed version, unknown
arguments, partial ID, wrong limits or listeners and interrupted evidence
or start. Update the fixture only after reviewing the upstream change.

Offline replay cannot qualify Docker behavior. Before qualifying changed
enforcement, obtain separate approval for a named disposable target and
adequate headroom or an idle window. Follow the [cold bootstrap procedure](../minimal-bootstrap.md)
on the pinned daemon context with fresh nodes. Correlate each claim and
stopped observation with the same live ID, first start, actual cgroup limits
and listener mode. Preserve readiness and failure evidence. Cleanup requires
separate authorization. Never use an active project cluster.

Remove interception when a supported kind path can enforce the same limits,
pause for durable inspection before first start and preserve ownership and
failure recovery. Require equivalent replay and disposable cold evidence.
