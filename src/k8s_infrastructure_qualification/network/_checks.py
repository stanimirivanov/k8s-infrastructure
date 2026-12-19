"""Explicit live traffic/TLS qualification; installed policies alone are not evidence."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import ssl
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from . import _tls as https
from ._fixtures import MINIMAL_PROFILE, Target, namespaces, policies, routes, workloads

type Document = dict[str, Any]


# Constant shell program, public URL passed as a separate argument. A successful
# kubectl exec is distinct from curl's network result, so API/RBAC failures can
# never masquerade as policy denials. Neither requests nor responses carry keys.
CURL_PROBE = 'http=$(curl --ipv4 --connect-timeout 3 --max-time 5 --silent --output /dev/null --write-out "%{http_code}" "$1"); code=$?; printf "%s %s" "$code" "$http"'


def one_header(headers: Document, name: str) -> str:
    """Read exactly one unambiguous echo header."""
    values = [value for key, value in headers.items() if key.casefold() == name.casefold()]
    if len(values) != 1:
        raise ValueError("Neutral HTTPS echo omitted or duplicated a required header")
    value = values[0]
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if not isinstance(value, str):
        raise ValueError("Neutral HTTPS echo returned an ambiguous header")
    return value


def _current(item: Document, kind: str, condition: str, expected: str) -> bool:
    status = item.get("status", {})
    parents = status.get("parents", []) if kind == "httproute" else [status]
    for parent in parents:
        matching = [state for state in parent.get("conditions", []) if state["type"] == condition]
        if not matching or any(
            state.get("status") != expected
            or state.get("observedGeneration") != item["metadata"]["generation"]
            for state in matching
        ):
            return False
    return bool(parents)


def _progress(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def _browser(context: ssl.SSLContext, hostname: str, port: int, origin: str) -> None:
    deadline = time.monotonic() + 120
    while True:
        try:
            status, _, body = https.request(
                context,
                hostname,
                port,
                "/anything",
                {"Origin": origin, "Cookie": "network-probe=neutral"},
            )
            if status == 200:
                break
        except (OSError, ssl.SSLError):
            pass
        if time.monotonic() >= deadline:
            raise ValueError("Trusted neutral HTTPS route did not become ready")
        time.sleep(2)
    headers = json.loads(body)["headers"]
    for key, value in {
        "Host": f"{hostname}:{port}",
        "Origin": origin,
        "Cookie": "network-probe=neutral",
    }.items():
        if one_header(headers, key) != value:
            raise ValueError(f"Gateway changed neutral browser {key} semantics")
    cookie = "network-probe=neutral; Secure; HttpOnly; SameSite=Lax"
    status, response_headers, _ = https.request(
        context,
        hostname,
        port,
        "/response-headers?Set-Cookie=" + quote(cookie, safe=""),
    )
    if status != 200 or not any(
        key.casefold() == "set-cookie" and value == cookie for key, value in response_headers
    ):
        raise ValueError("Gateway changed the neutral secure session cookie")


@dataclass(frozen=True)
class Qualification[T: Target]:
    """Exercise native policies, routing and certificate checks using supplied target operations."""

    kube: Callable[..., str]
    create_identified: Callable[[T, Document], Document]
    selection: Callable[[], Document]
    health: Callable[[T], Document]
    require_profile: Callable[[T], int]

    def probe(self, target: T, namespace: str, url: str) -> tuple[int, int]:
        """Read the curl exit status separately from the HTTP status."""
        output = self.kube(
            target, ["-n", namespace, "exec", "client", "--", "sh", "-c", CURL_PROBE, "--", url]
        )
        fields = output.strip().split()
        if len(fields) != 2 or any(not value.isdecimal() for value in fields):
            raise ValueError("Incomplete native curl result; no network qualification pass")
        return int(fields[0]), int(fields[1])

    def expect_probe(self, target: T, namespace: str, url: str, expected: tuple[int, int]) -> None:
        """Bound convergence to the required independent curl and HTTP results."""
        deadline = time.monotonic() + 60
        while True:
            actual = self.probe(target, namespace, url)
            if actual == expected:
                return
            if time.monotonic() >= deadline:
                raise ValueError(
                    f"Native network boundary in {namespace} did not converge: "
                    f"expected curl/HTTP {expected}, observed {actual}"
                )
            time.sleep(2)

    def wait_condition(
        self, target: T, namespace: str, kind: str, name: str, state: tuple[str, str]
    ) -> None:
        """Require current generation evidence for every route parent."""
        condition, expected = state
        deadline = time.monotonic() + 120
        while True:
            item = json.loads(self.kube(target, ["-n", namespace, "get", kind, name, "-o", "json"]))
            if _current(item, kind, condition, expected):
                return
            if time.monotonic() >= deadline:
                raise ValueError(f"Neutral {kind} {condition} did not reach {expected}")
            time.sleep(2)

    def create_fixtures(
        self,
        target: T,
        *,
        documents: list[Document] | None = None,
        namespace_created: Callable[[Document], None] | None = None,
    ) -> dict[str, Document]:
        """Create neutral probe workloads and return the namespace creation identities."""
        documents = self.workloads(target) if documents is None else documents
        spaces = [item for item in documents if item["kind"] == "Namespace"]
        for item in spaces:
            if self.kube(
                target,
                [
                    "get",
                    "namespace",
                    item["metadata"]["name"],
                    "--ignore-not-found",
                    "-o",
                    "jsonpath={.metadata.uid}",
                ],
            ).strip():
                raise ValueError(
                    "Qualification namespace exists; inspect retained fixtures before retry"
                )
        created = {}
        for item in spaces:
            namespace = self.create_identified(target, item)
            if namespace_created is not None:
                namespace_created(namespace)
            created[namespace["metadata"]["name"]] = namespace
        for name, namespace in created.items():
            if (
                self.kube(
                    target, ["get", "namespace", name, "-o", "jsonpath={.metadata.uid}"]
                ).strip()
                != namespace["metadata"]["uid"]
            ):
                raise ValueError(
                    "Neutral namespace identity changed; refusing foreign fixture creation"
                )
        self.kube(
            target,
            ["create", "-f", "-"],
            [item for item in documents if item["kind"] != "Namespace"],
        )
        for space in namespaces(target):
            self.kube(
                target,
                [
                    "-n",
                    space,
                    "wait",
                    "--for=condition=Ready",
                    "pod/echo",
                    "pod/client",
                    "--timeout=300s",
                ],
            )
        return created

    def traffic(self, target: T) -> Document:
        """Bracket policy denials with working positive controls."""
        a, b = namespaces(target)
        ips = {}
        for ns in (a, b):
            address = self.kube(
                target, ["-n", ns, "get", "service", "echo", "-o", "jsonpath={.spec.clusterIP}"]
            ).strip()
            ips[ns] = str(ipaddress.IPv4Address(address))
        urls = {ns: f"http://{ip}:8080/status/200" for ns, ip in ips.items()}
        # Prove both paths healthy before isolation; denial cannot mean dead backend.
        for source in (a, b):
            for url in urls.values():
                self.expect_probe(target, source, url, (0, 200))
        self.kube(target, ["create", "-f", "-"], policies(target))
        self.expect_probe(target, a, urls[a], (0, 200))
        self.expect_probe(target, b, urls[a], (28, 0))  # ingress from another consumer
        self.expect_probe(target, a, urls[b], (28, 0))  # egress to another consumer
        self.expect_probe(target, b, urls[b], (0, 200))
        self.expect_probe(target, a, f"http://echo.{a}.svc.cluster.local:8080/status/200", (0, 200))
        self.expect_probe(target, a, self.selection()["ciliumCRDs"][0]["url"], (0, 200))
        self.expect_probe(target, a, "https://registry-1.docker.io/v2/", (0, 401))
        self.expect_probe(target, a, urls[a], (0, 200))
        return {
            "crossConsumerIngress": "denied",
            "crossConsumerEgress": "denied",
            "clusterDNS": "observed",
            "providerAndRegistryEgress": "observed",
            "positiveControls": "observed before and after policy",
        }

    def private_tls(self, target: T, namespace: str, origin: str, resolution: str, ca: str) -> None:
        """Check the same trusted URL from a Pod using the fixture's private address."""
        result = self.kube(
            target,
            [
                "-n",
                namespace,
                "exec",
                "-i",
                "client",
                "--",
                "curl",
                "--ipv4",
                "--connect-timeout",
                "3",
                "--max-time",
                "5",
                "--silent",
                "--show-error",
                "--noproxy",
                "*",
                "--cacert",
                "/dev/stdin",
                "--resolve",
                resolution,
                "--output",
                "/dev/null",
                "--write-out",
                "%{http_code}",
                origin + "/status/200",
            ],
            request_timeout=15,
            input_data=ca.encode(),
        )
        if result.strip() != "200":
            raise ValueError("Trusted neutral HTTPS route did not serve from the private Gateway")

    def tls(
        self,
        target: T,
        hostname: str,
        *,
        gateway_created: Callable[[Document], None] | None = None,
        listener_port: int = 8443,
        private_address: ipaddress.IPv4Address | None = None,
    ) -> Document:
        """Prove neutral Gateway behavior and optionally retain its creation identity."""
        https.validate_hostname(hostname)
        if target.profile == MINIMAL_PROFILE and target.https_port is not None:
            port = target.https_port
        else:
            port = self.require_profile(target)
        a, b = namespaces(target)
        ca, secret = https.fixture_certificate(a, hostname)
        self.kube(target, ["create", "-f", "-"], [secret])
        del secret
        documents = routes(target, hostname, listener_port=listener_port)
        if gateway_created is not None:
            gateway, *documents = documents
            gateway_created(self.create_identified(target, gateway))
        self.kube(target, ["create", "-f", "-"], documents)
        self.wait_condition(target, a, "gateway", "neutral-https", ("Programmed", "True"))
        self.wait_condition(target, a, "httproute", "neutral-echo", ("Accepted", "True"))
        self.wait_condition(target, b, "httproute", "foreign-attachment", ("Accepted", "False"))
        context = ssl.create_default_context(cadata=ca)
        origin = f"https://{hostname}:{port}"
        _browser(context, hostname, port, origin)
        https.rejection(ssl.create_default_context(), hostname, port, wrong_host=False)
        wrong_host_mode = https.wrong_host_rejection(
            context, "wrong." + hostname, port, selected_hostname=hostname
        )
        if (
            https.request(context, hostname, port, "/anything", {"Host": "unselected.invalid"})[0]
            != 404
        ):
            raise ValueError("Gateway routed an unselected HTTP hostname")
        if private_address is not None:
            if listener_port != port:
                raise ValueError("Private and host Gateway URLs must use the same port")
            self.private_tls(target, b, origin, f"{hostname}:{port}:{private_address}", ca)
        return {
            **({"privateTrustedTLS": "observed"} if private_address is not None else {}),
            "origin": origin,
            "trustedTLS": "observed",
            "untrustedTLS": "denied",
            "wrongHostTLS": "denied",
            "wrongHostRejection": wrong_host_mode,
            "foreignRouteAttachment": "denied",
            "hostOriginAndCookies": "preserved",
            "publicTrustSHA256": hashlib.sha256(ca.encode()).hexdigest(),
            "hostTrustStoreChanged": False,
            "CAKeyExported": False,
        }

    def qualify(self, target: T, hostname: str) -> Document:
        """Run traffic and TLS checks only after independent health observation."""
        result = self.health(target)
        _progress("Networking health passed; creating neutral qualification fixtures...")
        self.create_fixtures(target)
        _progress("Neutral fixtures ready; qualifying traffic, DNS and external HTTPS...")
        network = self.traffic(target)
        _progress(
            "Traffic qualification passed; qualifying trusted ingress and negative controls...",
        )
        secure = self.tls(target, hostname)
        return {
            **result,
            "trafficAndTLS": "observed",
            "networkEvidence": network,
            "tlsEvidence": secure,
            "fixtureRetention": "retained for inspection; whole-target disposal remains explicit",
        }

    def workloads(self, target: T, *, images: Document | None = None) -> list[Document]:
        """Build disposable probe Pods, Services and namespaces."""
        return workloads(target, images=self.selection()["probes"] if images is None else images)
