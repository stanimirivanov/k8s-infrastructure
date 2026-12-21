# Registered kind lifecycle walkthrough

## TL;DR

- Review the [operator runbook](../registered-kind-targets.md) for arguments,
  approvals, evidence, and recovery.
- Follow the public launcher into the private modules when changing a check.
  The operation owner keeps the target lock through final evidence and cleanup.
- Use `make kind-plan-check` to exercise direct, Just and installed commands and the
  original plan and receipt formats with local fixtures. The hosted job
  invokes the same check through the harness.

## Command and lock lifetime

The [launcher](../../clusters/local-kind/registered-kind/run.sh) locates the
provider checkout from its own path and resolves relative inputs from the
caller’s working directory. Root aliases and `just kind` use the same
[Bash adapter](../../clusters/local-kind/registered-kind/adapter.just).
The adapter restores the effective root Just working directory after Bash
startup, then sources the launcher with the operation arguments in that shell.

The installed `register`, `plan`, `apply`, `verify`, `bootstrap`, `plan-destroy` and `destroy` commands select the
same launcher with `--provider CHECKOUT`. The [registered package](../../src/k8s_infrastructure_provider/registered/__init__.py)
reserves targets under the registry lock. For create, verification and destroy operations the launcher
replaces itself with the selected checkout's Python worker. `locked_target`
rereads the binding under the target lock. The worker holds that lock until
native process groups have stopped, evidence is durable and the temporary
runtime has closed. UID publication briefly takes the registry lock too.
Remaining Bash operations use the compatible FD 9 lock in
[registration and identity checks](../../clusters/local-kind/registered-kind/lib/registration.sh).

## Follow an operation

These method names refer to the [command-level tests](../../tests/test_kind_just.py).
The [declaration suite](../../tests/test_kind_just_declarations.py) exercises
the published examples and validator without requiring Just.
The registration operation and the remaining `read_reviewed_inputs`
adapter share [reviewed Git inputs](../../src/k8s_infrastructure_provider/registered/_review.py)
and the selected checkout's declaration validator. The
[preflight test](../../tests/test_kind_just_declaration_preflight.py)
withholds sources and schema before Docker access. The
[registry tests](../../tests/test_kind_just_registry.py) cover Bash and
Python lock contention, changed registrations and interrupted publication.

The pilot's [state module](../../scripts/providers/local_kind/iac_pilot/state.py)
also uses flock and same-directory replacement. Its nonblocking lock,
fixed identity and file modes belong to the rehearsal. Registered targets
require registry-wide exclusion, a bounded wait, owner-specific paths
and exact permissions. Neither path authorizes the other's state.

| Operation | Code and evidence | Offline example |
|:--|:--|:--|
| `register` | `registered.register` reserves the daemon, cluster name, and paths, then prints the private registration path. [Registration](../../clusters/local-kind/registered-kind/lib/registration.sh) | `test_concurrent_reservations_for_one_daemon_and_name_publish_one_record` |
| `plan`, `plan-destroy` | The shared `Plan` stages the reviewed snapshots, writes `binding.json`, and prints `REVIEW.md` after recording the saved plan's SHA-256. [Plans](../../src/k8s_infrastructure_provider/registered/_plans.py) | `test_both_entry_points_save_independently_bound_plans_from_two_owners` |
| `apply`, `verify` | `saved_operation` checks the attempt and confirmed receipt before recording identity. Cilium targets stop after identity until explicit verification follows bootstrap. Final proof is `verified.json` with matching state and plan digests, the live UID, and a zero-change repeat plan. [Apply and verify](../../src/k8s_infrastructure_provider/registered/_create.py) | `test_resumes_exact_qualified_plan_and_original_receipts_across_versions` |
| `qualify-baseline` | The launcher checks the approved create attempt, unchanged state, registered UID and disposable declaration. The shared storage driver records the fixture UIDs and both Job outcomes, and the launcher publishes final evidence after rechecking the target. | [Baseline qualification tests](../../tests/test_kind_just_baseline_qualification.py) |
| `bootstrap` | The registered worker stages the overlay from the pinned provider commit, checks rendered resource ownership, and writes `bootstrapped.json` after rollout, empty diff, and final UID checks. [Argo CD](../../src/k8s_infrastructure_provider/registered/_bootstrap.py) | `test_bootstrap_refuses_an_unowned_rendered_cluster_resource_before_apply` |
| `destroy` | `destroy` checks a private copy of the approved ciphertext. `_confirmed` compares the original approval and journals before `_retire` checks empty state and node absence and archives the registration. [Teardown](../../src/k8s_infrastructure_provider/registered/_destroy.py) | `test_cross_interface_destroy_retires_registration_only_after_verified_removal` |

The [encrypted destroy tests](../../tests/test_kind_just_destroy.py) interrupt
the worker during saved apply and again during the post-confirmation node check.
The first leaves the reservation and journals for Operations recovery. In the
second case, retrying the original approval finishes retirement without another
apply. Both routes use the [same native runner](../../src/k8s_infrastructure_provider/registered/_tofu.py).
Destroy suppresses native output and records only the exit status. The
[encryption adapter](../../src/k8s_infrastructure_provider/registered/_encryption.py)
passes a file reference to OpenTofu and validates the versioned outer envelope.

For `bootstrap`, the launcher retains the target lock across pending-operation
checks, database apply evidence and any prerequisite CNI qualification.
The worker checks the inherited descriptor against the registered lock.
It extracts regular Git blobs at the provider pin and checks the complete
Kustomization digest before fetching the installer with `assets.fetch_assets`.
A release change requires reviewing both digests, the installer URL and the
[staged render test](../../tests/test_kind_baseline_argocd.py). The shared
`argo_cd.Controllers.targets()` feeds one native 240-second rollout command
with a 250-second outer deadline. The [bootstrap tests](../../tests/test_kind_just_bootstrap.py)
exercise the installed command with a competing package and a failed diff.

## Trace a refusal and a retry

For a wrong digest, follow `apply` from the launcher to `locked_target` and
`load`. The loader checks that the absolute path belongs to
the selected attempt, then `Plan.checksum` compares the approved SHA-256 with
both `saved.tfplan` bytes and `SHA256SUMS`. A mismatch exits with code 1 and
prints a diagnostic to stderr before an apply journal exists. Both entry
points exercise this in `test_refuses_wrong_approval_or_backend_before_apply`.

For an interrupted `apply`, follow `saved_operation` to
`_execute`.
Before OpenTofu starts, it writes `active-apply.json` and
`apply-attempted.json` with the exact approval. OpenTofu success and a readable
private state file let it record `applied.json` with the state digest. If
identity recording or readiness then stops, `verify` reads the original
approved digest from that receipt. `_confirmed` matches the attempt,
receipt, and current state before continuing identity and readiness checks.
The cross-version test forces a kubeconfig mismatch after OpenTofu success.
It preserves the original receipt and asserts one apply in each direction.

If OpenTofu's outcome is ambiguous, `load` refuses `verify`
without `applied.json`. `_execute` refuses another apply while the
active journal remains, including a different saved plan. See
`test_refuses_to_replay_an_ambiguous_apply_even_with_another_saved_plan`.

## Saved plan compatibility

The registered launcher checks OpenTofu 1.13.10 and the staged kind 0.0.4
selection with `version -json` before using private formats. Read-only
`init -lockfile=readonly` installs the provider from the reviewed mirror.
Neither operation compares bytes inside an approved plan.

| Evidence | What it establishes | What still needs a local check |
| --- | --- | --- |
| `show -json` format 1.2 | One shared filter checks binding, inputs, provider configuration, root resource, drift, action and topology. It selects the create after-image or delete before-image. | Appending a comment to either embedded file passed the same 1.13.10 show filter and failed the archive check. For create, keep the exact ZIP inventory, root manifest, reviewed source and serialized lock comparison including the generated header. |
| Native enforced plan encryption and `show` | OpenTofu decrypts with the target key and rejects plaintext. | In a disposable 1.13.10 fixture, adding an extra top-level field to valid ciphertext still passed `show`. Keep the strict v0 envelope and metadata checks. Never unpack destroy state. |
| `graph -plan` | A failed graph stops execution, including a stale plan. | Graph success alone does not identify the embedded backend. Reduce the private trace stream to local-type and exact default-workspace read, write and backup matches. Discard the stream. |
| Dedicated state and operation receipts | The approved digest, target lock, daemon, live UID and state checks remain independent of plan shape. | A confirmed apply resumes verification against its receipt. Replaying a pre-apply freshness check after a successful write would reject that recovery. |

The first incompatible CLI fixture reports 1.14.0 against an otherwise
valid approved create plan. This synthetic version tests refusal, without
claiming a result for a future release. The
[contract fixtures](../../tests/test_kind_just_plan_contract.py) also change
the show format, remove backend evidence, change only embedded lock bytes,
and submit plaintext and an extended envelope with matching checksums.
Before changing a pin, rerun the gates below and the
[OpenTofu root checks](harness.md) with the proposed tools in isolation.
Record only verdicts. Keep trace, state, keys and JSON plan output private.

## Run the offline gate

Set `KIND_TEST_JUST` to the absolute path of the
[pinned Just binary](../local-kind-opentofu.md#install-just-on-linux-amd64)
and run `make bootstrap` followed by `python3 -m harness check kind-plan` from
the checkout root. The harness delegates to `make kind-plan-check`, which you
can also run directly. The gate runs the fixtures in the locked Python
environment and checks each Bash source with
`bash -n` and uses disposable fixture executables without Docker, kind, or
Kubernetes access. The test PATH excludes Just. Just tests invoke the binary
by absolute path.

The [workflow](../../.github/workflows/kind-plan.yml) stages the #102 qualified
provider commit `4366ea8bafea40fb61ef585da5da012c54ef407e` and the
reviewed #106 pre-extraction commit `192d18d457fb898fdd47a5ac5463f90aadb89d4b`.
Tests fetch those Git objects locally. For local runs those objects can live
in this checkout or in directories selected by `KIND_TEST_QUALIFIED_CHECKOUT`
and `KIND_TEST_PRE_EXTRACTION_CHECKOUT`. The separate legacy fixture uses
`KIND_TEST_LEGACY_JUSTFILE` or the legacy revision in the local repository.

The 300-second Make watchdog starts after staging. The production-optional
[hosted budget](harness.md#hosted-verification-time-budgets) allows 21 minutes
including 13 minutes of bounded setup and separate reserves for runner
overhead, cancellation and diagnostic publication. A local timeout exits 2.
Keep the partial log and follow the reported repair link.

The gate uses two local pytest workers for the registered and legacy
fixtures and disables worker restarts. The serial replay exceeded the
300-second budget. Compare collection with unittest discovery when
changing the test selection. The workflow also watches the registered,
CLI, declaration, Argo CD, asset and runtime package paths.
For a harness-only change, use the local command or dispatch the workflow
manually. After the [budget rollback](harness.md#hosted-verification-time-budgets), restore `run: make kind-plan-check`
in the final step and restore its [matching inventory entry](../../harness/README.md#repair-script-sprawl-violations).
Replay `make kind-plan-check` with the same staged inputs.
