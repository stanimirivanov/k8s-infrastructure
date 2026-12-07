"""Networking previews, explicit partial bootstrap recovery and native qualification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.error import URLError

import yaml

from ...providers.local_kind.profile import (
    MINIMAL_PROFILE,
    NETWORK_PROFILES,
    Target,
    configuration,
    scheduler_envelopes,
)
from ...runtime import diagnostics as bootstrap_failure
from .assets import download, render, selection
from .tls import validate_hostname


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("asset-check", "apply", "health", "handoff", "qualify", "remove")
    )
    parser.add_argument("--profile", choices=(*NETWORK_PROFILES, MINIMAL_PROFILE))
    parser.add_argument("--consumer")
    parser.add_argument("--docker-context")
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--hostname")
    parser.add_argument("--request", type=Path)
    parser.add_argument("--host-id")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-delete")
    args = parser.parse_args(argv)
    try:
        if args.action == "asset-check":
            import tempfile

            from ...providers.local_kind.minimal_demo.image_catalog import verify_rendered_images

            assets = download()
            with tempfile.TemporaryDirectory(prefix="network-assets-") as directory:
                for profile in (*NETWORK_PROFILES, MINIMAL_PROFILE):
                    target = Target(
                        "qual-validation", "local-engine", Path(directory), profile, 18443
                    )
                    shared, documents = render(target, *assets)
                    if profile == MINIMAL_PROFILE:
                        from . import resources
                        from .fixtures import workloads

                        minimal_images = resources.required_images(
                            resources.controllers(documents), workloads(target)
                        )
                        verify_rendered_images("network", minimal_images)
                        print(
                            json.dumps(
                                {
                                    "minimalDemoRequiredImages": minimal_images,
                                    "minimalDemoResourceEnvelope": resources.rendered_bounds_with_envelopes(
                                        scheduler_envelopes(target), documents
                                    ),
                                },
                                sort_keys=True,
                            )
                        )
                    print(
                        f"Verified pinned networking assets and Helm render for {profile}: "
                        f"{len(shared)} APIs, {len(documents)} resources; no cluster access."
                    )
            return 0
        if any(
            value is None
            for value in (
                args.profile,
                args.consumer,
                args.docker_context,
                args.state_root,
                args.https_port,
            )
        ):
            raise ValueError(
                "Explicit profile, consumer, Docker context, private state root and HTTPS port required"
            )
        target = Target(
            args.consumer, args.docker_context, args.state_root, args.profile, args.https_port
        )
        hostname = validate_hostname(args.hostname or f"{target.consumer}.localhost")
        if target.profile == MINIMAL_PROFILE:
            if args.action != "qualify" or not target.consumer.startswith("qual-"):
                raise ValueError(
                    "Minimal-demo only supports dedicated cold networking qualification on a qual- target"
                )
            if args.execute:
                if args.request is None or not args.host_id:
                    raise ValueError(
                        "Minimal-demo requires the original admission request and current host ID"
                    )
                from ...providers.local_kind.minimal_demo.network import qualify
                from ...providers.local_kind.state import read_bounded

                print(
                    json.dumps(
                        qualify(
                            target, hostname, json.loads(read_bounded(args.request)), args.host_id
                        ),
                        indent=2,
                    )
                )
                return 0
        elif args.request is not None or args.host_id is not None:
            raise ValueError("Host admission inputs are only supported for minimal-demo")
        if not args.execute:
            result = {
                "action": args.action,
                "execution": "not-performed",
                "cluster": target.name,
                "context": target.context,
                "dockerContext": target.docker_context,
                "kindConfiguration": configuration(target),
                "origin": f"https://{hostname}:{target.https_port}",
                "assets": selection(),
                "mutations": (
                    "Verify admitted capped pre-Cilium nodes, stage Cilium, then create disposable bounded probe fixtures. Retain receipt and fixtures; remove through minimal_bootstrap down."
                    if target.profile == MINIMAL_PROFILE
                    else "Create only fresh-profile CNI/Gateway resources; apply explicitly recovers this profile's partial bootstrap. Qualify creates neutral namespaces, policies, TLS leaf and routes. Removal destroys only the confirmed whole target; no in-place CNI uninstall or trust-store change."
                ),
            }
        else:
            from . import runtime

            if args.action == "apply":
                result = runtime.resume(target)
            elif args.action in {"health", "handoff"}:
                result = runtime.health(target)
            elif args.action == "qualify":
                from .qualification import qualify

                result = qualify(target, hostname)
            else:
                from ...providers.local_kind.lifecycle import down

                down(target, args.confirm_delete)
                result = {
                    "cluster": target.name,
                    "outcome": "removed",
                    "hostTrustStoreChanged": False,
                }
        print(json.dumps(result, indent=2))
        return 0
    except bootstrap_failure.Failure as error:
        print(
            json.dumps(
                {
                    "failure": error.evidence,
                    "receipt": "Check the selected target's private network qualification receipt if reserved.",
                }
            )
        )
    except ValueError as error:
        print(
            "Networking input/response parsing failed; private details withheld."
            if isinstance(error, json.JSONDecodeError)
            else f"Networking refused or incomplete: {error}"
        )
    except (OSError, URLError, TypeError, KeyError, yaml.YAMLError):
        print(
            "Networking prerequisite or command failed; partial state retained; private details withheld."
        )
    return 1
