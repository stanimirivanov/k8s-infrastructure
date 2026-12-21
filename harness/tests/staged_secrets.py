"""Replay the opt-in synthetic comparison. Never scan the contributor checkout."""

import base64
import hashlib
import os
import socket
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from harness.tests.secrets_trial import git, observe, snapshot


def _offline() -> bool:
    import fcntl
    import struct

    parent = os.environ.get("PARENT_NET")
    if not parent or os.readlink("/proc/self/ns/net") == parent:
        return False
    if socket.if_nameindex() != [(1, "lo")]:
        return False
    # SIOCGIFFLAGS reads the current namespace, unlike an inherited sysfs mount.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        flags = fcntl.ioctl(probe, 0x8913, struct.pack("256s", b"lo"))
        return not (struct.unpack_from("H", flags, 16)[0] & 1)


def _fixtures() -> tuple[dict[str, str], dict[str, str], set[str]]:
    sentinels = set()

    def mark(value: str) -> str:
        sentinels.add(value)
        return value

    def digest(label: str) -> str:
        return hashlib.sha256(("synthetic-only:" + label).encode()).hexdigest()

    def encoded(value: str) -> str:
        return mark(base64.b64encode(value.encode()).decode())

    header = "apiVersion: v1\nkind: Secret\nmetadata:\n  name: fixture\n"
    body = mark(base64.b64encode(bytes(range(60))).decode())
    label = "RSA PRIVATE KEY"
    positives = {
        "github.env": "PAT=ghp_" + mark(digest("staged")[:36]) + " # gitleaks:allow",
        "aws.env": "AWS_ACCESS_KEY_ID=" + mark("AKIA" + "37KV2JW5QD6M4TRX"),
        "key.pem": f"-----BEGIN {label}-----\n{body}\n-----END {label}-----",
        "postgres.env": "DATABASE_URL=postgresql://demo:"
        + mark(digest("database")[:20])
        + "@db.invalid:5432/demo",
        "mysql.ini": "dsn=mysql://local:" + mark("local%40demo") + "@mysql.invalid/test",
        "redis.conf": "url=redis://:" + mark("cache-pass") + "@redis.invalid:6379",
        "legacy.env": "PASSWORD=" + mark("spring-demo"),
        "settings.json": '{"password":"' + mark("demo1234") + '"}',
        "values.yaml": "adminPassword: " + mark("winter-demo"),
        "secret.yaml": header
        + "data:\n  payload: "
        + encoded("ghp_" + mark(digest("encoded")[:36])),
        "string.yaml": header + "stringData:\n  password: " + mark("demo-guest"),
        "patch.yaml": "data:\n  password: " + encoded(mark("example-fixture")),
        "auth.conf": "Authorization: Bearer " + mark(digest("bearer")[:40]),
        "client.env": "API_KEY=" + mark(digest("allow")[:32]) + " # pragma: allowlist secret",
    }
    benign = {
        "template.yaml": "env:\n  - name: API_TOKEN\n    value: ${API_TOKEN}",
        "release.lock": "image_digest=sha256:" + mark(digest("image")),
        "example.md": "Set the password to <YOUR_PASSWORD>.",
        "public.env": "PUBLIC_AUTOMATION_TOKEN=" + mark(digest("public-id")[:48]),
        "client.json": '{"client_id":"' + mark(digest("id")[:32]) + '"}',
        "config.yaml": "kind: ConfigMap\ndata:\n  greeting: " + encoded("hello world"),
        "reference.yaml": "valueFrom:\n  secretKeyRef:\n    name: db\n    key: password",
        "service.env": "DATABASE_URL=postgresql://db.invalid:5432/demo",
    }
    return positives, benign, sentinels


def _repository(repo: Path, sentinels: set[str]) -> None:
    repo.mkdir()
    git(repo, "init", "-q", "--template=")
    for name in ("committed", "unstaged", "untracked", "after-add"):
        token = "ghp_" + hashlib.sha256(name.encode()).hexdigest()[:36]
        sentinels.add(token)
        (repo / name).write_text("PAT=" + token)
    (repo / "public.env").touch()
    (repo / "baseline").write_bytes((repo / "committed").read_bytes())
    git(repo, "add", "baseline", "public.env")
    git(
        repo, "-c", "user.name=Trial", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"
    )
    (repo / "baseline").write_bytes((repo / "unstaged").read_bytes())
    (repo / ".gitleaksignore").write_text("github.env:github-pat:1\n")
    (repo / ".gitleaks.toml").write_text("invalid!\n")
    (repo / ".gitattributes").write_text("* diff=trap\n")
    git(repo, "config", "diff.trap.textconv", "touch conversion-ran && cat")


def _commands(work: Path) -> dict[str, list[str]]:
    config = work / "rules.toml"
    config.write_text("[extend]\nuseDefault = true\n")
    ignore = work / ".gitleaksignore"
    ignore.touch()
    return {
        "gitleaks": [
            os.environ["GITLEAKS"],
            "dir",
            "--config",
            str(config),
            "--gitleaks-ignore-path",
            str(ignore),
            "--ignore-gitleaks-allow",
            "--no-banner",
            "--redact",
            "--log-level=error",
            "--exit-code=3",
            "--report-format=json",
            "--report-path=-",
            ".",
        ],
        "detect-secrets": [
            os.environ["DETECT_SECRETS"],
            "scan",
            "--all-files",
            "--no-verify",
            "--disable-filter",
            "detect_secrets.filters.allowlist.is_line_allowlisted",
            ".",
        ],
    }


def _measure(root: Path, name: str, cmd: list[str], sentinels: set[str], planted: set[str]) -> None:
    results = set()
    times = []
    for _ in range(3):
        start = time.monotonic()
        result = observe(root, cmd, name, sentinels)
        times.append(time.monotonic() - start)
        results.add(result)
    if len(results) != 1 or result.status.startswith("incomplete"):
        pytest.fail(f"{name} {root.name} {result.status} or unstable", pytrace=False)
    hits = {path for path, _, _ in result.locations}
    print(
        name,
        root.name,
        result.status,
        "misses",
        len(planted - hits),
        "false positives",
        len(hits - planted),
        "missed fixtures",
        sorted(planted - hits),
        "flagged controls",
        sorted(hits - planted),
        "median",
        round(statistics.median(times), 3),
    )


@pytest.mark.integration
def test_staged_scanners() -> None:
    """Measure synthetic files only after checking namespace and exact index contents."""
    if not _offline():
        pytest.fail("incomplete isolation", pytrace=False)
    with TemporaryDirectory() as work:
        _compare(Path(work))


def _compare(tmp_path: Path) -> None:
    positives, benign, sentinels = _fixtures()
    repo = tmp_path / "repo"
    _repository(repo, sentinels)
    for label, files in (("empty", {}), ("benign", benign), ("mixed", benign | positives)):
        for path, value in files.items():
            (repo / path).write_text(value)
        if files:
            git(repo, "add", "--", *files)
            (repo / "public.env").write_bytes((repo / "after-add").read_bytes())
        target = tmp_path / label
        if snapshot(repo, target, files) != "ready" or (repo / "conversion-ran").exists():
            pytest.fail("incomplete index preparation", pytrace=False)
        for name, cmd in _commands(tmp_path).items():
            _measure(target, name, cmd, sentinels, positives.keys() & files.keys())
