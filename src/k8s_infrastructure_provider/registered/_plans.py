"""Stage and revalidate the same immutable inputs for create and encrypted teardown."""

import hashlib
import os
import re
import subprocess  # noqa: S404  Translate pin validation failures.
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import records  # noqa: TID252  Use selected archive custody rules.
from ..runtime import checked_output  # noqa: TID252  Use the checkout's bounded runner.
from ._files import Refusal, occupied, private, read_receipt, write_receipt
from ._plan_policy import PROVIDER, Record, require
from ._policy import encoded
from ._review import _blob, _git, clean_revision, observe_daemon, reviewed


def digest(path: Path) -> str:
    """Hash only a dedicated private file."""
    private(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def destroy_bytes(path: Path, expected: str | None = None) -> bytes:
    """Bound the encoded v0 file before hashing, decoding or copying it."""
    try:
        data = records.read_private(path, 2 * 1024 * 1024)
    except (OSError, ValueError):
        raise Refusal(
            "Expected an unchanged private destroy plan up to 2 MiB. "
            "Stop and have Operations review the saved attempt."
        ) from None
    if expected is not None:
        require(
            hashlib.sha256(data).hexdigest() == expected,
            "The saved plan SHA-256 does not match the exact approved file.",
        )
    return data


def approval(name: str, time: str) -> Record:
    """Validate a supplied approval without inferring one from the host."""
    require(
        name.strip() and not re.search(r"[\x00-\x1f\x7f]", name),
        "Use a single-line approver name from the approval record.",
    )
    try:
        if datetime.strptime(time, "%Y-%m-%dT%H:%M:%SZ").isoformat() + "Z" == time:
            return {"approver": name, "approvalUtc": time}
    except ValueError:
        pass
    raise Refusal("Use the UTC approval time in YYYY-MM-DDTHH:MM:SSZ form.")


def mirror(path: str) -> Record:
    """Allow only an explicit canonical directory with no registry fallback."""
    require(
        Path(path).is_dir()
        and str(Path(path).resolve()) == path
        and not re.search(r"[\x00-\x1f\x7f]", path),
        "Use a canonical directory path for the local provider mirror.",
    )
    return {
        "provider_installation": [{"filesystem_mirror": [{"path": path, "include": [PROVIDER]}]}]
    }


def variables(
    cluster: str, binding: str, profile: str, qualification: Record, audit: str
) -> Record:
    """Bind the profile-specific variables to the registration and plan."""
    result: Record = {"cluster_name": cluster, "plan_binding_sha256": binding}
    if qualification:
        result["https_port"] = qualification["httpsPort"]
    if profile == "kind-recovery-qualification":
        result["consumer"] = qualification["consumer"]
    if audit:
        result["audit_policy_path"] = audit
    return result


@dataclass(frozen=True)
class Selection:
    """One reviewed declaration and registration under the caller's target lock."""

    provider: Path
    row: Record
    revision: str
    inputs: Record

    @property
    def root(self) -> Path:
        """Return the private target plan root."""
        return Path(os.environ["KIND_REGISTRATIONS"]) / ".plans" / str(self.row["target"])

    @property
    def registration(self) -> Path:
        """Locate the original private registration."""
        return Path(os.environ["KIND_REGISTRATIONS"]) / (str(self.row["target"]) + ".json")

    @property
    def profile(self) -> str:
        """Return the reviewed root name."""
        return str(self.inputs["declaration"]["profile"])

    @property
    def audit(self) -> str:
        """Return the stable host mount when auditing was reviewed."""
        sha = self.inputs.get("qualification", {}).get("auditPolicySha256")
        return str(self.root / f"audit-policy.{sha}.json") if sha else ""

    def daemon(self) -> None:
        """Recheck the registered socket before using it."""
        require(
            observe_daemon(self.row["dockerHost"]) == self.row["daemonId"],
            "Docker daemon ID differs from the registration.",
        )

    def source(self, name: str) -> bytes:
        """Read a regular file from the pinned provider."""
        return _blob(self.provider, self.inputs["revision"], name)

    def database(self) -> bytes:
        """Run the existing capability validator only when identical to the pin."""
        path = "src/k8s_infrastructure_provider/database/_pins.py"
        contract = self.source(path)
        require(
            contract and contract == (self.provider / path).read_bytes(),
            "Use the checkout containing the reviewed database pin validator.",
        )
        network = "clusters/local-kind/isolated-network-local/"
        try:
            return checked_output(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    contract.decode() + "\nimport sys\nraise SystemExit(preview(sys.argv[1:]))",
                    self.source(f"clusters/local-kind/{self.profile}/database.json").decode(),
                    self.source(network + "database/releases.json").decode(),
                    self.source(network + "releases.json").decode(),
                    self.row["clusterName"],
                ],
                self.provider,
                env={"PATH": os.environ["PATH"]},
                timeout=15,
                limit=1048576,
            )
        except subprocess.SubprocessError:
            raise Refusal("The reviewed database capability pins are invalid.") from None

    def files(self) -> dict[str, bytes]:
        """Derive both staging and replay inputs from immutable blobs."""
        environment = Path(self.row["environment"])
        files = {
            name: self.source(f"clusters/local-kind/{self.profile}/{name}")
            for name in ("main.tf", ".terraform.lock.hcl")
        }
        files["declaration.json"] = _blob(environment, self.revision, self.row["declaration"])
        files["provider-pin.json"] = _blob(
            environment, self.revision, self.inputs["declaration"]["providerPin"]
        )
        if self.audit:
            files["audit-policy.json"] = encoded(self.inputs["policy"])
        if self.inputs["declaration"].get("databaseCapability"):
            files["database-capability.json"] = self.database()
        return files


def select(provider: Path, row: Record, revision: str) -> Selection:
    """Resolve the exact saved revision even when the checkout has moved on."""
    environment = Path(row["environment"])
    require(
        re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", revision)
        and _git(environment, "rev-parse", "--show-toplevel").decode().strip() == str(environment)
        and _git(environment, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
        == revision,
        "The exact saved environment revision is unavailable.",
    )
    inputs = reviewed(provider, environment, revision, row["declaration"], row["target"])
    require(
        inputs["declaration"]["clusterName"] == row["clusterName"],
        "The declaration changes the reserved cluster name.",
    )
    require(
        inputs.get("qualification") == row.get("qualification"),
        "The declaration differs from the reserved qualification profile, consumer, HTTPS port, audit policy, approved templates, or database capability.",
    )
    selection = Selection(provider, row, revision, inputs)
    selection.daemon()
    return selection


@dataclass(frozen=True)
class Plan:
    """A private saved plan bound to the exact selected inputs."""

    selected: Selection
    folder: Path
    intent: str = "create"

    @property
    def file(self) -> Path:
        """Return the one approvable file."""
        return self.folder / "saved.tfplan"

    def binding(self, prior: str = "") -> Record:
        """Derive all source digests from the private snapshots."""
        selection = self.selected
        result = {
            "schemaVersion": 1,
            "target": selection.row["target"],
            "profile": selection.profile,
            "intent": self.intent,
            "environmentRevision": selection.revision,
            "providerRevision": selection.inputs["revision"],
            "registrationSha256": digest(self.folder / "registration.json"),
            "declarationSha256": digest(self.folder / "declaration.json"),
            "providerPinSha256": digest(self.folder / "provider-pin.json"),
        }
        if self.intent == "destroy":
            require(re.fullmatch("[a-f0-9]{64}", prior), "Missing prior state digest.")
            result["priorStateSha256"] = prior
        return result

    def inputs(self) -> Record:
        """Use the exact binding bytes, including older formatted JSON."""
        s = self.selected
        return variables(
            s.row["clusterName"],
            digest(self.folder / "binding.json"),
            s.profile,
            s.row.get("qualification", {}),
            s.audit,
        )

    def stage(self, prior: str = "") -> None:
        """Write the reviewed snapshot before invoking OpenTofu."""
        config = mirror(os.environ.get("KIND_PROVIDER_MIRROR", ""))
        write_receipt(self.folder / "opentofu.tfrc", encoded(config))
        for name, data in self.selected.files().items():
            write_receipt(self.folder / name, data)
        write_receipt(self.folder / "registration.json", self.selected.registration.read_bytes())
        write_receipt(self.folder / "binding.json", encoded(self.binding(prior)))
        write_receipt(self.folder / "target.auto.tfvars.json", encoded(self.inputs()))

    def snapshot(self) -> None:
        """Reject changed configuration, additional overrides and redirected mirrors."""
        for name, data in self.selected.files().items():
            path = self.folder / name
            private(path)
            require(
                path.read_bytes() == data,
                {
                    "audit-policy.json": "The saved audit policy differs from the reviewed declaration.",
                    "database-capability.json": "The saved database capability preview differs from the reviewed provider pin.",
                }.get(
                    name,
                    "The staged module differs from the reviewed provider commit. Check the saved "
                    + name
                    + ".",
                ),
            )
        binding = read_receipt(self.folder / "binding.json")
        require(
            encoded(binding) == encoded(self.binding(binding.get("priorStateSha256", ""))),
            "The plan binding is invalid or differs from the registered target.",
        )
        current = self.selected.row.copy()
        if self.intent == "create":
            current.pop("kubeSystemUid", None)
        require(
            encoded(current) == encoded(read_receipt(self.folder / "registration.json")),
            "The current registration differs from the saved target binding or UID.",
        )
        for path in self.folder.iterdir():
            if path.name not in {"main.tf", "target.auto.tfvars.json"} and (
                path.name.endswith(
                    (".tf", ".tf.json", ".tofu", ".tofu.json", ".auto.tfvars", ".auto.tfvars.json")
                )
                or path.name in {"terraform.tfvars", "terraform.tfvars.json"}
            ):
                raise Refusal("Unexpected configuration in the saved plan directory.")
        require(
            read_receipt(self.folder / "target.auto.tfvars.json") == self.inputs(),
            "The staged inputs differ from the saved binding.",
        )
        config = read_receipt(self.folder / "opentofu.tfrc")
        require(
            config == mirror(config["provider_installation"][0]["filesystem_mirror"][0]["path"]),
            "The saved CLI configuration must install only the locked kind provider from its mirror.",
        )

    def checksum(self, sha: str) -> None:
        """Compare both the approved file and its original checksum record."""
        sums = self.folder / "SHA256SUMS"
        private(sums)
        require(
            self.file_digest() == sha and sums.read_text() == sha + "  saved.tfplan\n",
            "The saved plan SHA-256 does not match the exact approved file.",
        )

    def file_digest(self) -> str:
        """Keep encrypted intake separate from the create archive."""
        if self.intent == "destroy":
            return hashlib.sha256(destroy_bytes(self.file)).hexdigest()
        return digest(self.file)

    def publish(self, inspected: str | None = None) -> Path:
        """Publish the review last so incomplete attempts cannot be selected."""
        sha = self.file_digest()
        if self.intent == "destroy":
            require(sha == inspected, "The destroy plan changed during inspection.")
        write_receipt(self.folder / "SHA256SUMS", (sha + "  saved.tfplan\n").encode())
        s = self.selected
        lines = [
            "# Plan review\n",
            f"- Target {s.row['target']}",
            f"- Profile {s.profile}",
            f"- Intent {self.intent}",
            f"- Environment revision {s.revision}",
            f"- Provider revision {s.inputs['revision']}",
            f"- Binding SHA-256 {digest(self.folder / 'binding.json')}",
            f"- Plan {self.file}",
            f"- SHA-256 {sha}",
        ]
        if s.audit:
            lines.append(
                f"- Audit policy SHA-256 {digest(self.folder / 'audit-policy.json')} ({self.folder}/audit-policy.json)"
            )
        if "qualification" in s.row:
            lines.append(f"- HTTPS listener 127.0.0.1:{s.row['qualification']['httpsPort']}")
        if s.inputs["declaration"].get("databaseCapability"):
            lines.append(
                "- CloudNativePG database capability enabled. See database-capability.json for pinned assets, images, placement and storage."
            )
            lines.append(
                "- Whole-target removal permanently destroys kind node-local retained data."
                if self.intent == "destroy"
                else "- Bootstrap installs non-default local-retained storage with Retain and WaitForFirstConsumer and runs neutral PostgreSQL and PVC fixtures."
            )
        review = self.folder / "REVIEW.md"
        write_receipt(review, ("\n".join(lines) + "\n").encode())
        return review


def load(provider: Path, row: Record, file: str, sha: str | None, intent: str = "create") -> Plan:
    """Verify exact path and approval before loading any saved input."""
    folder = Path(file).parent
    root = Path(os.environ["KIND_REGISTRATIONS"]) / ".plans" / row["target"]
    prefix = "destroy." if intent == "destroy" else "plan."
    require(
        folder.parent == root
        and folder.name.startswith(prefix)
        and file == str(folder / "saved.tfplan"),
        "The absolute saved plan path must belong to the selected registered target.",
    )
    for directory in (root.parent.parent, root.parent, root, folder):
        private(directory, directory=True)
    private(folder / "REVIEW.md")
    if sha is None:
        require(
            occupied(folder / "applied.json"),
            "There is no confirmed apply. Inspect the attempt and use explicit Operations recovery.",
        )
        sha = read_receipt(folder / "applied.json")["planSha256"]
    selection = select(provider, row, read_receipt(folder / "binding.json")["environmentRevision"])
    plan = Plan(selection, folder, intent)
    plan.checksum(str(sha))
    plan.snapshot()
    return plan


def operation(plan: Plan, sha: str) -> Record:
    """Bind the approval to the plan, target and daemon."""
    row = plan.selected.row
    return {
        "schemaVersion": 1,
        "target": row["target"],
        "plan": str(plan.file),
        "planSha256": sha,
        "bindingSha256": digest(plan.folder / "binding.json"),
        "daemonId": row["daemonId"],
        "state": row["state"],
    }


def planning(provider: Path, row: Record, environment: Path) -> Selection:
    """Resolve a clean environment and refuse a pending apply before planning."""
    environment = environment.resolve(strict=True)
    require(
        str(environment) == row["environment"],
        "Use the environment checkout originally selected for this registration.",
    )
    selection = select(provider, row, clean_revision(environment))
    root = selection.root
    require(
        not occupied(root / "active-apply.json"),
        "An apply is pending. Resume verification or use explicit Operations recovery.",
    )

    return selection


def new_attempt(selection: Selection, intent: str) -> Plan:
    """Create a fresh private attempt after target-specific preconditions."""
    root = selection.root
    prepare_root(root)
    prefix = "destroy." if intent == "destroy" else "plan."
    return Plan(selection, Path(tempfile.mkdtemp(prefix=prefix, dir=root)), intent)


def prepare_root(root: Path) -> None:
    """Share directory privacy checks with bootstrap, audit and delegation."""
    for directory in (root.parent.parent, root.parent, root):
        directory.mkdir(mode=0o700, exist_ok=True)
        private(directory, directory=True)
