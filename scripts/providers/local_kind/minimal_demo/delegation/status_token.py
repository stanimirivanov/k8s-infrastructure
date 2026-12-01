"""Qualify a separate status credential in disposable registered preparation."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from ..... import bootstrap_failure as failure
from .....capabilities.database.qualification import uid_delete
from .....capabilities.delegated_argo.policy import resource
from .....local_kind import CommandFailure
from ... import runtime
from ...kubernetes import create_identified, kube
from ...profile import RegisteredKindTarget
from . import probe
from .policy import username

_CREDENTIAL_LIMIT = 16384
_PEER = struct.Struct("3i")
_REFUSED = b"\x00"
_DELIVERED = b"\x01"
# The neutral child inherits only its preparation socket. It acknowledges
# the bytes on that socket and never emits a token, digest or diagnostics.
_CLIENT = """
import base64
import hashlib
import json, socket, sys
with socket.socket(fileno=int(sys.argv[1])) as channel:
    def exchange(attempt):
        channel.sendall(attempt)
        return channel.recv(16385)
    attempt = sys.argv[2].encode("ascii")
    if sys.argv[3] == "unapproved":
        sys.exit(exchange(attempt) != bytes(1))
    wrong_attempt = b"sha256:" + (b"0" if attempt[-1:] != b"0" else b"1") * 64
    if exchange(wrong_attempt) != bytes(1):
        sys.exit(1)
    response = exchange(attempt)
    if response[:1] != bytes([1]) or len(response) < 2:
        sys.exit(1)
    channel.sendall(hashlib.sha256(response[1:]).digest())
    del response
    sys.exit(exchange(attempt) != bytes(1))
"""


@contextmanager
def _recipient_process(attempt: str, mode: str) -> Iterator[tuple[socket.socket, subprocess.Popen]]:
    provider, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with provider, child:
        provider.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _CLIENT, str(child.fileno()), attempt, mode],
            pass_fds=(child.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={},
        )
        child.close()
        try:
            yield provider, process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


def _message(channel: socket.socket) -> tuple[bytes, tuple[int, int, int]]:
    channel.settimeout(runtime.remaining_timeout(5))
    try:
        payload, controls, flags, _ = channel.recvmsg(128, socket.CMSG_SPACE(_PEER.size))
        if flags or len(controls) != 1:
            raise ValueError
        level, kind, value = controls[0]
        if (level, kind) != (socket.SOL_SOCKET, socket.SCM_CREDENTIALS) or not payload:
            raise ValueError
        return payload, _PEER.unpack(value)
    except TimeoutError:
        raise TimeoutError(
            "The private status preparation process did not respond in time"
        ) from None
    except (OSError, ValueError, struct.error):
        raise ValueError("The private status preparation process did not authenticate") from None


class StatusRecipient:
    """Bind neutral private delivery to the child created for one attempt."""

    def __init__(self, attempt: str, channel: socket.socket, process: subprocess.Popen) -> None:
        self.attempt = attempt
        self.channel = channel
        self.process = process
        self.peer = (process.pid, os.geteuid(), os.getegid())
        self.delivered = False

    def _respond(
        self, channel: socket.socket, credential: bytes | None, expires_at: datetime | None = None
    ) -> bool:
        request, peer = _message(channel)
        response = (
            _DELIVERED + credential
            if peer == self.peer and request == self.attempt.encode("ascii") and credential
            else _REFUSED
        )
        if response != _REFUSED and expires_at is not None:
            seconds_left = (expires_at - datetime.now(UTC)).total_seconds()
            if seconds_left <= 0:
                raise ValueError("The reviewed status credential expired before private delivery")
            channel.settimeout(min(runtime.remaining_timeout(5), seconds_left))
        channel.sendall(response)
        return response != _REFUSED

    def prove_unauthorized_process(self, credential: bytes) -> bool:
        """Require refusal for a sibling sending the exact reviewed attempt."""
        with _recipient_process(self.attempt, "unapproved") as (channel, process):
            if self._respond(channel, credential) or process.wait(
                timeout=runtime.remaining_timeout(5)
            ):
                raise ValueError("Unapproved process received private status delivery")
        return True

    def deliver(self, credential: bytes, *, expires_at: datetime | None = None) -> dict:
        """Require wrong-attempt refusal and exact acknowledgment of delivery."""
        if self.delivered or not 0 < len(credential) <= _CREDENTIAL_LIMIT:
            raise ValueError("Status credential delivery requires one bounded credential")
        if self._respond(self.channel, credential, expires_at):
            raise ValueError("A wrong attempt received the status credential")
        if not self._respond(self.channel, credential, expires_at):
            raise ValueError("The reviewed status attempt did not receive the credential")
        if _message(self.channel) != (hashlib.sha256(credential).digest(), self.peer):
            raise ValueError("The reviewed status process did not acknowledge the credential")
        self.delivered = True
        return {"wrongAttemptDenied": True, "credentialReceived": True}

    def retire(self) -> bool:
        """Confirm the original process cannot obtain another delivery."""
        if not self.delivered:
            raise ValueError("No credential was delivered to the reviewed status attempt")
        if self._respond(self.channel, None) or self.process.wait(
            timeout=runtime.remaining_timeout(5)
        ):
            raise ValueError("Retired status credential delivery remained available")
        self.channel.close()
        return True


@contextmanager
def prepare_recipient(attempt: str) -> Iterator[StatusRecipient]:
    """Start the neutral process with an inherited private preparation channel."""
    with _recipient_process(attempt, "reviewed") as (channel, process):
        yield StatusRecipient(attempt, channel, process)


AUDIENCE = "urn:k8s-infrastructure:qualification:status"
WRONG_AUDIENCE = AUDIENCE + ":denied"
EXPIRATION_SECONDS = 600
ACCOUNT = "status-client"
ISSUER = "status-issuer"
OUTSIDER = "status-unapproved"
WITNESS = "status-witness"
RETIREMENT = "status-retirement"
REVIEW_ENDPOINT = "/apis/authentication.k8s.io/v1/tokenreviews"
_FIXTURE_REQUIREMENT = "The intended status process and its host custody boundary require approval."


def fixture_namespace(consumer: str) -> str:
    """Name the private qualification-only namespace for this consumer."""
    return f"{consumer}-demo-status-proof"


def issuance_endpoint(namespace: str, account: str) -> str:
    """Address the named TokenRequest subresource."""
    return f"/api/v1/namespaces/{namespace}/serviceaccounts/{account}/token"


def incomplete(reason: str = _FIXTURE_REQUIREMENT) -> dict:
    """Describe the outstanding installed recipient boundary."""
    return {"qualification": "incomplete", "installedEligible": False, "custodyGap": reason}


def _fixtures(namespace: str) -> list[dict]:
    issue_role = "status-issue"
    review_role = namespace + "-review"

    def binding(kind: str, name: str, role_kind: str, role_name: str, subject: str) -> dict:
        return resource(
            kind,
            name,
            namespace if kind == "RoleBinding" else None,
            apiVersion="rbac.authorization.k8s.io/v1",
            roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": role_kind, "name": role_name},
            subjects=[{"kind": "ServiceAccount", "name": subject, "namespace": namespace}],
        )

    return [
        resource("Namespace", namespace, None),
        *(
            resource("ServiceAccount", name, namespace, automountServiceAccountToken=False)
            for name in (ACCOUNT, ISSUER, OUTSIDER, WITNESS)
        ),
        resource("Secret", RETIREMENT, namespace, type="Opaque"),
        resource(
            "Role",
            issue_role,
            namespace,
            rules=[
                {
                    "apiGroups": [""],
                    "resources": ["serviceaccounts/token"],
                    "resourceNames": [ACCOUNT],
                    "verbs": ["create"],
                }
            ],
        ),
        binding("RoleBinding", "status-issuance", "Role", issue_role, ISSUER),
        resource(
            "ClusterRole",
            review_role,
            None,
            apiVersion="rbac.authorization.k8s.io/v1",
            rules=[
                {
                    "apiGroups": ["authentication.k8s.io"],
                    "resources": ["tokenreviews"],
                    "verbs": ["create"],
                }
            ],
        ),
        binding("ClusterRoleBinding", namespace + "-witness", "ClusterRole", review_role, WITNESS),
    ]


class _TargetChanged(failure.IdentityMismatch):
    """Stop fixture cleanup after a confirmed change of incarnation."""


def _check_incarnation(target: RegisteredKindTarget) -> None:
    live = json.loads(kube(target, ["get", "namespace", "kube-system", "-o", "json"]))
    if live["metadata"]["uid"] != target.reviewed_identity()["kubeSystemUid"]:
        raise _TargetChanged("The live cluster UID differs from the status preparation")


def _request_body(namespace: str, name: str, uid: str, bound_uid: str) -> dict:
    return {
        "apiVersion": "authentication.k8s.io/v1",
        "kind": "TokenRequest",
        "metadata": {"namespace": namespace, "name": name, "uid": uid},
        "spec": {
            "audiences": [AUDIENCE],
            "expirationSeconds": EXPIRATION_SECONDS,
            "boundObjectRef": {
                "apiVersion": "v1",
                "kind": "Secret",
                "name": RETIREMENT,
                "uid": bound_uid,
            },
        },
    }


def _post(client: RegisteredKindTarget, path: str, body: dict) -> dict:
    response = kube(
        client,
        ["create", "--raw", path, "-f", "-"],
        input_data=json.dumps(body).encode(),
        request_timeout=5,
    )
    try:
        result = json.loads(response)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except ValueError:
        raise ValueError("The status credential API returned a malformed response") from None


def _refuse_issuance(client: RegisteredKindTarget, path: str, request: dict) -> None:
    try:
        _post(client, path, request)
    except CommandFailure as error:
        if not error.timed_out and error.denial == ("authorization", "forbidden"):
            return
        raise
    raise ValueError("Scoped status TokenRequest did not receive authorization denial")


def _issued_credential(
    response: dict, expected: dict, requested_at: datetime, received_at: datetime
) -> tuple[str, dict]:
    try:
        meta, spec, status = (response[field] for field in ("metadata", "spec", "status"))
        account = expected["metadata"]
        token = status["token"]
        if (
            response["apiVersion"] != expected["apiVersion"]
            or response["kind"] != expected["kind"]
            or {key: meta.get(key) for key in account} != account
            or spec["audiences"] != [AUDIENCE]
            or spec["boundObjectRef"] != expected["spec"]["boundObjectRef"]
            or type(spec["expirationSeconds"]) is not int
            or not 0 < spec["expirationSeconds"] <= EXPIRATION_SECONDS
            or len(token) > _CREDENTIAL_LIMIT
            or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}", token)
        ):
            raise ValueError
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        claimed_scope = claims["kubernetes.io"]
        issued = datetime.fromisoformat(meta["creationTimestamp"])
        reported = datetime.fromisoformat(status["expirationTimestamp"])
        if (
            claims["aud"] not in (AUDIENCE, [AUDIENCE])
            or claims["sub"] != username(account["namespace"], account["name"])
            or claimed_scope["namespace"] != account["namespace"]
            or claimed_scope["serviceaccount"] != {"name": account["name"], "uid": account["uid"]}
            or claimed_scope["secret"]
            != {"name": RETIREMENT, "uid": expected["spec"]["boundObjectRef"]["uid"]}
            or issued.utcoffset() is None
            or reported.utcoffset() is None
            or type(claims["iat"]) is not int
            or type(claims["exp"]) is not int
            or not 0 < claims["exp"] - claims["iat"] <= spec["expirationSeconds"]
            or (reported - issued).total_seconds() != spec["expirationSeconds"]
        ):
            raise ValueError
        signed_at = datetime.fromtimestamp(claims["iat"], UTC)
        expires_at = datetime.fromtimestamp(claims["exp"], UTC)
        # Kubernetes timestamps the response before admission and the bound
        # Secret lookup, then samples the clock again for the JWT claims.
        if not requested_at.replace(
            microsecond=0
        ) <= issued <= signed_at <= received_at or received_at >= min(reported, expires_at):
            raise ValueError
        return token, {
            "issuedAt": issued.isoformat(),
            "signedIssuedAt": signed_at.isoformat(),
            "reportedExpiration": reported.isoformat(),
            "effectiveExpiration": expires_at.isoformat(),
        }
    except (AttributeError, TypeError, KeyError, ValueError, OverflowError):
        raise ValueError(
            "Status credential audience, identity or expiry differs from review"
        ) from None


def _review(witness: RegisteredKindTarget, credential: str, audience: str) -> dict:
    body = {
        "apiVersion": "authentication.k8s.io/v1",
        "kind": "TokenReview",
        "spec": {"token": credential, "audiences": [audience]},
    }
    result = _post(witness, REVIEW_ENDPOINT, body)
    if (
        result.get("apiVersion") != body["apiVersion"]
        or result.get("kind") != body["kind"]
        or result.get("spec", {}).get("audiences") != [audience]
        or not isinstance(result.get("status"), dict)
    ):
        raise ValueError("The witness received a mismatched Kubernetes TokenReview")
    return result["status"]


def _expect_review_rejection(status: dict, error: str) -> None:
    if (
        status.get("authenticated", False) is not False
        or status.get("audiences")
        or status.get("user", {}).get("username")
        or error not in status.get("error", "")
    ):
        raise ValueError("The independent witness did not verify the expected credential refusal")


def _withdraw(target: RegisteredKindTarget, item: dict) -> str:
    _check_incarnation(target)
    metadata = item["metadata"]
    ref = [item["kind"].lower(), metadata["name"]]
    namespace = metadata.get("namespace")
    if namespace:
        ref.extend(("-n", namespace))
    live_uid = kube(
        target, ["get", *ref, "--ignore-not-found", "-o", "jsonpath={.metadata.uid}"]
    ).strip()
    if not live_uid:
        return "already-absent"
    if live_uid != metadata["uid"]:
        raise failure.IdentityMismatch("Status fixture UID changed before withdrawal")
    uid_delete(target, item)
    kube(target, ["wait", "--for=delete", *ref, "--timeout=15s"])
    return "removed"


def _remove_recorded(
    target: RegisteredKindTarget, name: str, original: dict, cleanup: dict
) -> None:
    cleanup["outcomes"][name] = {"outcome": _withdraw(target, original[name])}
    del original[name]


def _cleanup_fixtures(
    target: RegisteredKindTarget, namespace: str, original: dict[str, dict], cleanup: dict
) -> None:
    priority = ("status-issuance", RETIREMENT, namespace + "-witness")
    order = [*priority, *(name for name in reversed(original) if name not in priority)]
    # Leave room to save evidence before the registered launcher watchdog.
    with runtime.cleanup_deadline(30):
        for name in order:
            if "stop" in cleanup:
                break
            if name not in original:
                continue
            item = original[name]
            if item["kind"] == "Namespace" and (
                "uncertainCreate" in cleanup
                or any(doc["metadata"].get("namespace") == namespace for doc in original.values())
            ):
                # A namespace delete would cascade to unverified objects.
                cleanup["outcomes"][name] = {"outcome": "retained"}
                continue
            try:
                # A stalled revocation must leave time for the next one.
                with runtime.deadline(15 if item["kind"] == "Namespace" else 8):
                    _remove_recorded(target, name, original, cleanup)
            except (Exception, KeyboardInterrupt) as error:
                safe = failure.evidence(error, "status-cleanup", "dependency-failure")
                cleanup["outcomes"][name] = {"outcome": "unconfirmed", "failure": safe}
                if isinstance(error, (KeyboardInterrupt, _TargetChanged)):
                    cleanup["stop"] = safe
    cleanup["unconfirmedUIDs"] = [item["metadata"]["uid"] for item in original.values()]


def qualify(
    target: RegisteredKindTarget, attempt: str, receipt: dict, publish: Callable[[str], None]
) -> None:
    """Exercise reviewed status issuance, delivery, independent review and cleanup."""
    namespace = fixture_namespace(target.consumer)
    original: dict[str, dict] = {}
    cleanup: dict = {"outcomes": {}}
    receipt.update(
        incomplete(),
        namespace=namespace,
        neutralFixtureVerified=False,
        fixtures=[],
        fixturesRemoved=False,
        cleanup=cleanup,
    )
    if (
        not target.consumer.startswith("qual-")
        or not target.provider_revision
        or not re.fullmatch(r"sha256:[a-f0-9]{64}", attempt)
    ):
        raise ValueError("Status preparation requires a reviewed disposable registered target")
    _check_incarnation(target)
    try:
        for document in _fixtures(namespace):
            cleanup["uncertainCreate"] = {
                "kind": document["kind"],
                "name": document["metadata"]["name"],
            }
            created = create_identified(target, document)
            del cleanup["uncertainCreate"]
            meta = created["metadata"]
            original[meta["name"]] = created
            receipt["fixtures"].append(
                {
                    "kind": created["kind"],
                    "name": meta["name"],
                    "uid": meta["uid"],
                }
            )
            publish("status-fixtures")
            if any(
                created.get(key) != value for key, value in document.items() if key != "metadata"
            ):
                raise ValueError("The created status fixture differs from reviewed authority")
        _prove(target, namespace, attempt, original, receipt, publish)
    except (Exception, KeyboardInterrupt) as error:
        safe = failure.evidence(error, "status-credential", "dependency-failure")
        receipt["failure"] = safe
        if isinstance(error, (KeyboardInterrupt, _TargetChanged)):
            cleanup["stop"] = safe
        raise
    finally:
        _cleanup_fixtures(target, namespace, original, cleanup)
        receipt["fixturesRemoved"] = not original and "uncertainCreate" not in cleanup
    if not receipt["fixturesRemoved"]:
        raise ValueError("Status credential fixture withdrawal is incomplete")
    receipt["neutralFixtureVerified"] = True
    publish("status-cleaned")


def _prove(
    target: RegisteredKindTarget,
    namespace: str,
    attempt: str,
    original: dict[str, dict],
    receipt: dict,
    publish: Callable[[str], None],
) -> None:
    account_uid = original[ACCOUNT]["metadata"]["uid"]
    retirement_uid = original[RETIREMENT]["metadata"]["uid"]
    with (
        TemporaryDirectory(prefix="status-proof-credentials-") as directory,
        prepare_recipient(attempt) as recipient,
    ):
        issuer, outsider, witness = (
            probe._token_client(target, namespace, name, Path(directory) / name)
            for name in (ISSUER, OUTSIDER, WITNESS)
        )
        receipt["review"] = {
            "target": target.reviewed_identity(),
            "operationDigest": attempt,
            "serviceAccount": {"name": ACCOUNT, "namespace": namespace, "uid": account_uid},
            "issuingPrincipal": username(namespace, ISSUER),
            "witnessPrincipal": username(namespace, WITNESS),
            "audience": AUDIENCE,
            "reviewedExpirationSeconds": EXPIRATION_SECONDS,
            "boundObject": {"kind": "Secret", "name": RETIREMENT, "uid": retirement_uid},
            "recipient": {
                "kind": "neutral-preparation-child",
                "boundary": "inherited-linux-unix-socket",
                "pid": recipient.peer[0],
                "uid": recipient.peer[1],
                "gid": recipient.peer[2],
            },
        }
        publish("status-reviewed")
        path = issuance_endpoint(namespace, ACCOUNT)
        request = _request_body(namespace, ACCOUNT, account_uid, retirement_uid)
        live = json.loads(
            kube(target, ["get", "serviceaccount", ACCOUNT, "-n", namespace, "-o", "json"])
        )
        _check_incarnation(target)
        if live["metadata"]["uid"] != account_uid or live["metadata"].get("deletionTimestamp"):
            raise ValueError("The reviewed status ServiceAccount changed before issuance")
        _refuse_issuance(outsider, path, request)
        other = _request_body(
            namespace, OUTSIDER, original[OUTSIDER]["metadata"]["uid"], retirement_uid
        )
        _refuse_issuance(issuer, issuance_endpoint(namespace, OUTSIDER), other)
        requested_at = datetime.now(UTC)
        response = _post(issuer, path, request)
        credential, expiry = _issued_credential(response, request, requested_at, datetime.now(UTC))
        verified = _review(witness, credential, AUDIENCE)
        reviewed_identity = {"username": username(namespace, ACCOUNT), "uid": account_uid}
        if (
            verified.get("authenticated") is not True
            or verified.get("audiences") != [AUDIENCE]
            or verified.get("error")
            or any(
                verified.get("user", {}).get(key) != value
                for key, value in reviewed_identity.items()
            )
        ):
            raise ValueError("Independent witness could not verify the reviewed status identity")
        _expect_review_rejection(_review(witness, credential, WRONG_AUDIENCE), "token audiences")
        receipt["verification"] = {
            **expiry,
            "authenticatedIdentity": reviewed_identity,
            "returnedAudience": AUDIENCE,
            "wrongAudienceDenied": True,
            "otherAccountDenied": True,
            "unapprovedCallerDenied": True,
        }
        publish("status-witnessed")
        delivery_cutoff = min(
            datetime.fromisoformat(expiry["reportedExpiration"]),
            datetime.fromisoformat(expiry["effectiveExpiration"]),
        )
        if datetime.now(UTC) >= delivery_cutoff:
            raise ValueError("The reviewed status credential expired before private delivery")
        credential_bytes = credential.encode("ascii")
        unapproved_process_denied = recipient.prove_unauthorized_process(credential_bytes)
        receipt["delivery"] = {
            **recipient.deliver(credential_bytes, expires_at=delivery_cutoff),
            "unapprovedProcessDenied": unapproved_process_denied,
        }
        del credential_bytes
        publish("status-delivered")
        unavailable = recipient.retire()
        _remove_recorded(target, "status-issuance", original, receipt["cleanup"])
        probe._authenticate(issuer, username(namespace, ISSUER))
        _refuse_issuance(issuer, path, request)
        _remove_recorded(target, RETIREMENT, original, receipt["cleanup"])
        reviews = _verify_revocation(witness, credential, expiry["effectiveExpiration"])
        receipt["retirement"] = {
            "deliveryUnavailable": unavailable,
            "issuanceDenied": True,
            "credentialRejected": True,
            "revocationReviews": reviews,
        }
        publish("status-retired")


def _verify_revocation(witness: RegisteredKindTarget, credential: str, expires: str) -> int:
    cutoff = time.monotonic() + 65
    reviews = 0
    while datetime.now(UTC) < datetime.fromisoformat(expires) and time.monotonic() < cutoff:
        status = _review(witness, credential, AUDIENCE)
        reviews += 1
        if status.get("authenticated") is not True:
            _expect_review_rejection(status, "service account token has been invalidated")
            if datetime.now(UTC) < datetime.fromisoformat(expires):
                return reviews
            break
        time.sleep(1)
    raise ValueError("The witness could not confirm status credential retirement before expiry")
