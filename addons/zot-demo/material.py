"""Private demo credentials and offline verification of a zot recovery point."""

import argparse
import base64
import hashlib
import json
import os
import secrets
import subprocess
import tarfile
from pathlib import Path


def save(path, data):
    with path.open("x") as stream:
        stream.write(data)


def registry_credentials(private):
    import bcrypt

    lines = []
    for tenant in ("alpha", "beta"):
        for role in ("reader", "publisher"):
            user = f"{tenant}-{role}"
            password = secrets.token_urlsafe(32)
            encoded = base64.b64encode(f"{user}:{password}".encode()).decode()
            config = {"auths": {"localhost:15443": {"auth": encoded}}}
            save(private / f"{user}.json", json.dumps(config))
            hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
            lines.append(f"{user}:{hashed}")
    save(private / "htpasswd", "\n".join(lines) + "\n")


def bucket_credentials(private):
    identities = []
    for role, actions in (
        ("setup", ["Admin:perfeng-demo-zot-backups"]),
        ("writer", ["Write:perfeng-demo-zot-backups"]),
        ("reader", ["Read:perfeng-demo-zot-backups"]),
    ):
        key, secret = secrets.token_hex(12), secrets.token_hex(32)
        identities.append(
            {
                "name": role,
                "credentials": [{"accessKey": key, "secretKey": secret}],
                "actions": actions,
            }
        )
        save(private / f"s3-{role}.curl", f'user = "{key}:{secret}"\n')
    save(private / "s3.json", json.dumps({"identities": identities}))


def verify(archive, inventory):
    """Walk both OCI graphs from independent digests using only downloaded bytes."""
    with tarfile.open(archive, "r:gz") as outer:
        inner = outer.extractfile("./registry.tar.gz")
        if inner is None:
            raise ValueError("Missing registry data")
        with tarfile.open(fileobj=inner, mode="r:gz") as registry:

            def read(name):
                stream = registry.extractfile("./alpha/releases/" + name)
                if stream is None:
                    raise ValueError("Missing registry entry")
                return stream.read()

            tags = {
                item.get("annotations", {}).get("org.opencontainers.image.ref.name"): item["digest"]
                for item in json.loads(read("index.json"))["manifests"]
            }
            seen = set()

            def blob(digest):
                algo, hexsum = digest.split(":")
                if algo != "sha256" or len(hexsum) != 64:
                    raise ValueError("Invalid digest")
                data = read("blobs/sha256/" + hexsum)
                if hashlib.sha256(data).hexdigest() != hexsum:
                    raise ValueError("Blob digest mismatch")
                seen.add(digest)
                return data

            def manifest(digest):
                data = json.loads(blob(digest))
                for item in data.get("manifests", []):
                    manifest(item["digest"])
                for item in data.get("layers", []) + ([data["config"]] if "config" in data else []):
                    if len(blob(item["digest"])) != item["size"]:
                        raise ValueError("Descriptor size mismatch")
                return data

            releases = [line.split() for line in inventory.read_text().splitlines()]
            if [r[0] for r in releases] != ["a1", "a2"] or releases[0][1] == releases[1][1]:
                raise ValueError("Expected two distinct releases")
            for tag, digest, ref in releases:
                if tags.get(tag) != digest or tags.get("attestation-" + tag) != ref:
                    raise ValueError("Release or referrer tag mismatch")
                children = manifest(digest)["manifests"]
                if tags["shared"] not in [item["digest"] for item in children]:
                    raise ValueError("Missing shared workload")
                if manifest(ref)["subject"]["digest"] != digest:
                    raise ValueError("Referrer subject mismatch")
            print(
                f"Verified both releases, their shared workload and referrers ({len(seen)} digests)"
            )


def access_checks(state):
    """Use an authorized read as the positive control for each identity."""
    ca = state / "bootstrap/ca.crt"
    host = "localhost:15443"

    def request(user, method, path, body=None, media=None):
        config = json.loads((state / "private" / f"{user}.json").read_text())
        # Pass authorization on a private file descriptor, never in argv.
        import tempfile

        with tempfile.TemporaryFile(mode="w+") as auth:
            auth.write("Authorization: Basic " + config["auths"][host]["auth"] + "\n")
            auth.flush()
            auth.seek(0)
            command = [
                "curl",
                "--silent",
                "--show-error",
                "--max-time",
                "10",
                "--cacert",
                str(ca),
                "--header",
                f"@/proc/self/fd/{auth.fileno()}",
                "--header",
                "Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json",
                "--request",
                method,
                "--write-out",
                "%{http_code}",
            ]
            if media:
                command.extend(["--header", "Content-Type: " + media, "--data-binary", "@-"])
            result = subprocess.run(
                command + [f"https://{host}/v2/{path}"],
                input=body,
                capture_output=True,
                check=True,
                pass_fds=(auth.fileno(),),
            )
            return int(result.stdout[-3:]), result.stdout[:-3]

    for tenant, other in [("alpha", "beta"), ("beta", "alpha")]:
        tag = "a1" if tenant == "alpha" else "control"
        other_tag = "control" if tenant == "alpha" else "a1"
        own = f"{tenant}/releases/manifests/{tag}"
        foreign = f"{other}/releases/manifests/{other_tag}"
        for role in ("reader", "publisher"):
            user = f"{tenant}-{role}"
            status, data = request(user, "GET", own)
            if status != 200 or request(user, "GET", foreign)[0] not in (401, 403):
                raise ValueError(f"{user} read scope failed")
            media = json.loads(data)["mediaType"]
            if request(user, "PUT", f"{other}/releases/manifests/denied-probe", data, media)[
                0
            ] not in (401, 403):
                raise ValueError(f"{user} cross-tenant write scope failed")
            if role == "reader":
                if request(user, "PUT", f"{tenant}/releases/manifests/reader-probe", data, media)[
                    0
                ] not in (401, 403):
                    raise ValueError(f"{user} write scope failed")
    print("Both tenant readers and publishers passed own-read and cross-tenant checks")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["registry", "bucket", "verify", "access"])
    parser.add_argument("path", type=Path)
    parser.add_argument("inventory", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action == "verify":
        verify(args.path, args.inventory)
    elif args.action == "access":
        access_checks(args.path)
    elif args.action == "registry":
        registry_credentials(args.path)
    else:
        bucket_credentials(args.path)
