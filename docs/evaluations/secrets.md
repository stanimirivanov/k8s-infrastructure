# Offline secrets scanner qualification

## TL;DR

- The [follow-up comparison](staged-secrets.md) qualified neither scanner. Retain the original advisory evidence below.
- The scanner detected four of six planted cases, flagged one of four benign
  cases, and returned success for a missing checkout despite logging an error.
- Median wall time was 0.31 seconds for the clean staged patch and 0.34 seconds
  for the roughly 2 MiB staged patch.
- Replay the synthetic benchmark before proposing enforcement. This evaluation
  adds no stage, dependency, hook, or CI gate.

Recorded on 2026-11-29 in `13ecd19`. These synthetic results do not
establish repository coverage. Retain the misses, false alarm and invalid
checkout result even if the scanner is withdrawn. Follow the current
[credential rules](../development/engineering-standards.md#security-networking-and-cost).

## Candidate scope

[Harness stage 12](https://github.com/stanimirivanov/k8s-infrastructure/issues/120)
evaluates local commit-stage use. Gitleaks `git --staged` inspects added text
in the index diff from the Git root. The proposed scope is a contributor's
staged patch, including partially staged tracked files. Unstaged changes,
untracked files, unchanged history, archives and binary payloads are outside
the measured scope. This trial used the embedded rules, disabled decoding and
archive expansion, and ignored inline `gitleaks:allow` markers. No baseline
or custom rule exclusions were used. [Pinned Git source and patch handling](https://github.com/gitleaks/gitleaks/blob/v8.30.0/sources/git.go#L124-L148)
· [Pinned CLI and configuration](https://github.com/gitleaks/gitleaks/blob/v8.30.0/README.md#usage)

## Measured results

Each planted case occupied a separate file. The Kubernetes finding identifies
a Secret manifest by its kind field. Detection of the encoded value itself
was outside this run's configuration.

| Case | Expected | Observed |
|:--|:--|:--|
| GitHub PAT shape with an inline suppression marker | Detection | `github-pat` |
| AWS access key ID shape | Detection | `aws-access-token` |
| Dummy RSA PEM envelope containing synthetic bytes | Detection | `private-key` |
| Kubernetes Secret manifest with a synthetic base64 value | Detection | `kubernetes-secret-yaml` on line 2 |
| PostgreSQL URL with embedded password | Detection | Miss |
| Low-entropy password assignment | Detection | Miss |
| Environment template, OCI digest, and documentation placeholder | Three clean cases | No findings |
| Hash used as a public identifier under a token-like variable name | Clean | False positive from `generic-api-key` |

The mixed patch yielded four detections, two misses, one false positive,
and three true negatives. GitHub-token shapes in a prior commit, an unstaged
tracked change, an untracked file, and the unstaged portion of a partially
staged file produced zero extra findings. Repeated runs matched by file,
line, and rule. At info logging, none of the generated test values checked
by the replay appeared in captured stdout, stderr, or the JSON report.
The `Secret` field was redacted in every finding.
[Upstream finding redaction](https://github.com/gitleaks/gitleaks/blob/v8.30.0/report/finding.go#L72-L81)

Scanner subprocess wall time includes startup, the Git invocation, and report
writing. Each row is five runs on Linux x86-64 with an Intel Core i7-12800H.
The benchmark used a fresh network namespace with only loopback.
The large patch adds 64 synthetic YAML files totaling 2,097,846 bytes.
These timings estimate the scanner's contribution to the stage on this
machine. They cover only the fixtures below.

| Index diff | Exit | Findings | Wall seconds min / median / max |
|:--|--:|--:|:--|
| Empty | 0 | 0 | 0.303 / 0.310 / 0.333 |
| Clean (three files) | 0 | 0 | 0.305 / 0.306 / 0.321 |
| Mixed (ten files) | 3 | 5 | 0.310 / 0.315 / 0.321 |
| Mixed plus bulk YAML | 3 | 5 | 0.325 / 0.337 / 0.357 |

The missing-checkout control completed once with exit 0 and zero findings
despite a Git fatal message and a scanner error on stderr. A prospective
integration needs to prove it reports incomplete scans separately from clean
scans, even with a custom findings exit code. It also needs to address the
observed misses and public-identifier false positive, control working-tree
`.gitleaksignore` and Git diff configuration, and keep diagnostics redacted
and local. Upstream independently loads the target's ignore file, and Git can
use configured text-conversion filters. On withdrawal, record the reason here and preserve the negative results.
[Upstream sidecar handling](https://github.com/gitleaks/gitleaks/blob/v8.30.0/cmd/root.go#L275-L307)
· [Git diff options](https://git-scm.com/docs/git-diff)

## Reproduce

Stage the [official Linux x64 release archive](https://github.com/gitleaks/gitleaks/releases/expanded_assets/v8.30.0)
before disconnecting. The SHA-256 below matched the upstream release
checksum for the measured archive. Use Linux with Git, Python 3.8 or later,
and util-linux `unshare` with user and network namespaces enabled. Choose an
absolute `TMPDIR` with space for the tool and fixtures.

```bash archived
set -euo pipefail
umask 077
work=$(mktemp -d "${TMPDIR:-/tmp}/gitleaks-qualification.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
archive=gitleaks_8.30.0_linux_x64.tar.gz
curl -qfsSL --connect-timeout 10 --max-time 30 --max-filesize 20000000 \
    -o "$work/$archive" \
    "https://github.com/gitleaks/gitleaks/releases/download/v8.30.0/$archive"
printf '%s  %s\n' \
    79a3ab579b53f71efd634f3aaf7e04a0fa0cf206b7ed434638d1547a2470a66e \
    "$work/$archive" | sha256sum --check
tar -xzf "$work/$archive" -C "$work" gitleaks
mkdir "$work/home"
unshare --map-root-user --net env -i PATH=/usr/bin:/bin LC_ALL=C \
    HOME="$work/home" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
    python3 - "$work/gitleaks" "$work" <<'PYTHON'
import base64
import hashlib
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

binary, scratch = map(Path, sys.argv[1:])
repo = scratch / "repo"
config = scratch / "rules.toml"
config.write_text("[extend]\nuseDefault = true\n", encoding="utf-8")

def git(*args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, timeout=10)

def write(name, content):
    (repo / name).write_text(content + "\n", encoding="utf-8")

def digest(label):
    return hashlib.sha256(("synthetic-only:" + label).encode()).hexdigest()

def github(label):
    return "ghp" + "_" + digest(label)[:36]

repo.mkdir()
git("init", "-q", "--template=")
write("baseline.env", "PAT=" + github("committed"))
git("add", ".")
git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
    "commit", "-qm", "Synthetic baseline")

github_value = github("staged")
aws_value = "AKIA" + "37KV2JW5QD6M4TRX"
pem_label = "RSA PRIVATE KEY"
pem_body = base64.b64encode(bytes(range(60))).decode()
dsn_password = digest("database")[:20]
opaque_value = base64.b64encode(github("encoded").encode()).decode()
legacy_value = "spring-demo"
public_value = digest("public-id")[:48]
scope = [github(case) for case in ("committed", "unstaged", "untracked", "after-add")]
positives = {
    "github.env": "PAT=" + github_value + " # gitleaks:allow",
    "aws.env": "AWS_ACCESS_KEY_ID=" + aws_value,
    "key.pem": (
        "-----BEGIN " + pem_label + "-----\n" + pem_body
        + "\n-----END " + pem_label + "-----"
    ),
    "db.env": "DATABASE_URL=postgresql://demo:" + dsn_password
              + "@db.example.invalid:5432/demo",
    "secret.yaml": "apiVersion: v1\nkind: Secret\nmetadata:\n  name: fixture"
                   "\ndata:\n  payload: " + opaque_value,
    "legacy.env": "PASSWORD=" + legacy_value,
}
negatives = {
    "template.yaml": "image: registry.example.invalid/demo:latest\n"
                     "env:\n  - name: API_TOKEN\n    value: ${API_TOKEN}",
    "release.lock": "image_digest=sha256:" + digest("image"),
    "example.md": "Set the password to <YOUR_PASSWORD>.",
    "public.env": "PUBLIC_AUTOMATION_TOKEN=" + public_value,
}
write("baseline.env", "PAT=" + scope[1])
write("untracked.env", "PAT=" + scope[2])
for name, content in negatives.items():
    write(name, content)

report = scratch / "report.json"
scan = [
    str(binary), "git", "--staged", "--config", str(config), "--redact",
    "--ignore-gitleaks-allow", "--no-banner", "--log-level=info",
    "--exit-code=3", "--report-format=json", "--report-path", str(report),
    "--max-decode-depth=0", "--max-archive-depth=0",
]

def measure(label, target, expected, runs=5):
    observations, elapsed = [], []
    for _ in range(runs):
        report.unlink(missing_ok=True)
        start = time.perf_counter()
        result = subprocess.run([*scan, str(target)], capture_output=True,
                                text=True, timeout=10, cwd=scratch)
        elapsed.append(time.perf_counter() - start)
        raw = report.read_text(encoding="utf-8") if report.exists() else ""
        for value in (github_value, aws_value, pem_body, dsn_password,
                      opaque_value, legacy_value, public_value, *scope):
            assert value not in raw + result.stdout + result.stderr, label
        findings = (json.loads(raw) or []) if raw else []
        assert all(finding["Secret"] == "REDACTED" for finding in findings), label
        observations.append((result.returncode, tuple(sorted(
            (finding["File"], finding["StartLine"], finding["RuleID"])
            for finding in findings
        ))))
    assert observations == [observations[0]] * runs, label
    status, findings = observations[0]
    assert (status, findings) == expected, (label, observations[0])
    if label == "missing checkout":
        assert "[git] fatal:" in result.stderr
        assert "stderr is not empty" in result.stderr
        print("Git fatal and scanner error diagnostics observed.")
    print(label, "exit", status, "findings", list(findings),
          f"wall seconds min/median/max {min(elapsed):.3f}/"
          f"{statistics.median(elapsed):.3f}/{max(elapsed):.3f}")

measure("empty staged diff", repo, (0, ()))
git("add", "template.yaml", "release.lock", "example.md")
measure("clean staged diff", repo, (0, ()))
for name, content in positives.items():
    write(name, content)
git("add", *positives, "public.env")
write("github.env", positives["github.env"] + "\nPAT=" + scope[3])
expected_findings = (
    ("aws.env", 1, "aws-access-token"),
    ("github.env", 1, "github-pat"),
    ("key.pem", 1, "private-key"),
    ("public.env", 1, "generic-api-key"),
    ("secret.yaml", 2, "kubernetes-secret-yaml"),
)
measure("mixed staged diff", repo, (3, expected_findings))
for number in range(64):
    name = f"bulk-{number:02}.yaml"
    write(name, ("workload: demo-" + str(number) + "\n") +
          "  replicas: 1\n" * 2340)
git("add", *sorted(file.name for file in repo.glob("bulk-*.yaml")))
print("Bulk YAML bytes:", sum(file.stat().st_size for file in repo.glob("bulk-*.yaml")))
measure("bulk staged diff", repo, (3, expected_findings))
measure("missing checkout", scratch / "absent", (0, ()), runs=1)
PYTHON
```

The replay generates its own repository, commits a synthetic baseline, and
prints fixture paths, rule IDs, statuses, and timing without printing test
values. The temporary checkout, fixtures, and reports are deleted on exit.
