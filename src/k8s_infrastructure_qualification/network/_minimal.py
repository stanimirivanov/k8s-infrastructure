"""Require real policy and TLS evidence after a bounded minimal-demo installation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import _tls
from ._checks import Document, Qualification

if TYPE_CHECKING:
    from k8s_infrastructure_provider.isolated import Target
    from k8s_infrastructure_provider.minimal_network import MinimalNetwork, NetworkRun


@dataclass
class MinimalQualification:
    """Compose the selected provider with the same neutral probes as isolated networking."""

    provider: MinimalNetwork
    probes: Qualification[Target]

    def qualify(
        self, target: Target, hostname: str, request: Document, expected_host_id: str
    ) -> Document:
        """Bind both observations to the original target under a single continuation lock."""
        _tls.validate_hostname(hostname)
        with self.provider.attempt(target, request, expected_host_id) as run:
            self.run_qualification(run, hostname)
        return run.receipt

    def run_qualification(self, run: NetworkRun, hostname: str) -> None:
        """Record distinct checkpoints for startup, enforcement, routing and final bounds."""
        selected = self.provider.install(run, self.probes.workloads)
        documents = selected[2]
        with run.phase("fixture-admission", "resource-admission-refused"):
            self.provider.admit_fixtures(run, selected)
            self.probes.create_fixtures(run.target, documents=documents)
            run.receipt["fixturePods"] = self.provider.fixture_pods(
                run.target, documents, run.receipt["cachedImages"]
            )
            run.checkpoint("fixture-admission")
        with run.phase("allowed-denied-traffic"):
            run.headroom()
            evidence = self.probes.traffic(run.target)
            if not evidence:
                raise ValueError("Missing traffic probe evidence")
            run.receipt["networkEvidence"] = evidence
            run.checkpoint("allowed-denied-traffic")
        with run.phase("gateway-and-policy"):
            run.headroom()
            evidence = self.probes.tls(run.target, hostname)
            if not evidence:
                raise ValueError("Missing TLS probe evidence")
            run.receipt["tlsEvidence"] = evidence
            run.checkpoint("gateway-and-policy")
        with run.phase("installed-budget", "resource-admission-refused"):
            self.provider.verify_installed(run, selected)
