"""Use bounded Docker and the node's native CRI image service."""

import json
import os
import re
from dataclasses import dataclass

from .. import runtime  # noqa: TID252  Use the selected archive.
from ..cold_start import Bootstrap  # noqa: TID252  Use the selected archive.
from ..host_admission import compat as host_admission  # noqa: TID252  Use the selected archive.
from ..isolated import Target  # noqa: TID252  Use the selected archive.
from ._attempt import Attempt, Document
from ._policy import ConflictingImage, cache_hit

host_observation = host_admission.observation
CRI_IMAGE = ["crictl", "--image-endpoint", "unix:///run/containerd/containerd.sock"]


@dataclass(frozen=True)
class NodeImages:
    """Share bounded commands and exact readback with network qualification."""

    provider: Bootstrap

    def image_command(
        self, target: Target, node_id: str, args: list[str], *, endpoint: str | None = None
    ) -> str:
        """Address the original immutable node and its CRI image service."""
        if endpoint is None:
            return self.provider.commands.command(
                target, ["docker", "--context", target.docker_context, "exec", node_id, *args]
            )
        return self.docker_at_endpoint(endpoint, ["exec", node_id, *args])

    def docker_at_endpoint(self, endpoint: str, args: list[str]) -> str:
        """Run a bounded command against the previously verified physical daemon."""
        return runtime.checked_output(
            ["docker", "--host", endpoint, *args],
            self.provider.root,
            env={"PATH": os.environ.get("PATH", os.defpath)},
            timeout=self.provider.commands.remaining_timeout(130),
            limit=262144,
        ).decode("utf-8")

    @staticmethod
    def repository_digest(image: str) -> str:
        """Return the digest-qualified reference in the CRI repository format."""
        tagged, digest = image.split("@", 1)
        return tagged.rsplit(":", 1)[0] + "@" + digest

    def inspect_staged_image(
        self, target: Target, journal: Document, image: str, *, endpoint: str | None = None
    ) -> dict[str, str]:
        """Read back configuration and repository identities for the exact ref."""
        response = self.image_command(
            target,
            journal["id"],
            [*CRI_IMAGE, "inspecti", "-o", "json", image],
            endpoint=endpoint,
        )
        observed = json.loads(response)["status"]
        expected = self.repository_digest(image)
        config = observed.get("id")
        digests = observed.get("repoDigests")
        if (
            not isinstance(digests, list)
            or expected not in digests
            or not isinstance(config, str)
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", config)
        ):
            raise ValueError(
                f"Exact immutable image must already be staged on the {journal['role']}"
            )
        return {"configDigest": config, "repoDigest": expected}

    def in_cache(self, attempt: Attempt, journal: Document, image: str) -> bool:
        # A failed inspecti also represents an unavailable CRI, so it cannot
        # authorize a pull. Require an affirmative inventory read first.
        response = self.image_command(
            attempt.target,
            journal["id"],
            [*CRI_IMAGE, "images", "-o", "json"],
            endpoint=attempt.selection["dockerEndpoint"],
        )
        try:
            return cache_hit(
                json.loads(response)["images"],
                self.repository_digest(image),
                image.split("@", 1)[0],
            )
        except ConflictingImage:
            raise runtime.Failure(
                {"phase": "image-cache", "category": "unreviewed-image-digest"}
            ) from None

    @staticmethod
    def disk_floor(request: Document, host_id: str, decision: Document) -> dict[str, int]:
        available = {}
        for account in request["disk"]:
            path = host_observation.ordinary_path(account["path"])
            filesystem = host_admission.digest([host_id, path.stat().st_dev])
            if filesystem not in available:
                status = os.statvfs(path)
                available[filesystem] = status.f_bavail * status.f_frsize
        if set(available) != {store["filesystemId"] for store in decision["filesystems"]}:
            raise ValueError("Network disk charge moved to a different observed filesystem")
        if min(available.values()) < 10 * host_admission.GIB:
            raise ValueError("Physical disk free space fell below the reviewed floor")
        return available
