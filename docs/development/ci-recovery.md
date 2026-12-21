# Hosted verification recovery

## TL;DR

- Preserve the first failure, check name, run ID and bounded logs. Distinguish tool setup failures from failed checks.
- Use the [local tiers](harness.md#verification-tiers) and [repair instructions](../../harness/README.md) to reproduce an individual result.
- Only restore a workflow through a reviewed change with the matching inventory. A timeout is incomplete evidence.

## Hosted verification time budgets

The hosted margins are **production-optional**. On a laptop, stage the
prerequisites and use the same local harness checks. The local harness bounds the Make subprocess.
Invoking Make directly skips that watchdog. No runner environment or hosted credentials are required.

| Check | Staging caps combined | Harness watchdog | Job limit |
| --- | ---: | ---: | ---: |
| `kind-plan` | 13 min | 300 s | 21 min |
| `supply-chain` | 5 min | 600 s | 18 min |
| `workflows-asset` | 12 min | 600 s | 25 min |

Each job allows another minute for runner overhead, one for cancellation
and child cleanup, and one for publishing diagnostics to the log. These
are reserves, not sleeps. The staging total is the sum of step limits.
A staging timeout fails that step before Make starts. The final step uses
`exec` so signals reach Python. An explicit check step limit must cover
the watchdog and both cleanup and publication. A runner outage or forced
cancellation can still interrupt log delivery.

Run `REFACTOR_BASE=origin/main python -m harness check script-sprawl`
in the locked environment after changing a limit. The inventory compares
workflow budgets with the [local watchdogs](../../harness/manifest.py).
Preserve the check name, failing step and bounded log before replay.
On timeout the harness kills the Make process group and reports incomplete
evidence with exit 2 and a repair link. SIGTERM forwards partial streams
and exits 143. Each stream retains up to 64 KiB with a truncation marker.

## Hosted fixture staging

From the checkout root, run `python3 -m harness hosted-stage FIXTURE DESTINATION`
to fetch a reviewed Linux AMD64 artifact over HTTPS. Supply an existing private
directory owned by the current user. The command limits download size and time
for each artifact and verifies the pinned input before publishing it. Use curl
8.4.0 or later to limit response sizes even when a server omits the length.
A failed download preserves curl's exit status. An unavailable tool reports
incomplete with exit status 127. Create a fresh scratch directory before
retrying setup.

| Fixture | Files and prerequisites |
|:--|:--|
| `just` | Just 1.59.0 from the reviewed archive. Uses curl, the checked-in checksum, GNU sha256sum, and tar. Runs `just --version` after extraction. |
| `kind` | kind v0.31.0 as a private executable. |
| `kubectl` | kubectl v1.35.0 as a private executable. The rehearsal sets `--download-timeout 60` within its setup budget. |
| `kind-provider` | Read-only packed kind provider 0.0.4 in `mirror/` and a filesystem-only `opentofu.tfrc`. |
| `baseline-argocd` | Verified upstream `install.yaml` from the commit pinned by the baseline overlay. A digest mismatch fails staging before the native render check. |

The validate and rehearsal jobs both use the
[OpenTofu setup action](../../.github/actions/setup-pinned-opentofu/action.yml)
with its reviewed action SHA, OpenTofu 1.13.10, and installer checksum.
The validation workflow runs `python3 -m harness hosted-check kind-tofu "$RUNNER_TEMP"`
and `python3 -m harness hosted-check baseline-argocd "$RUNNER_TEMP"` to stage the
inputs and invoke the native checks. The substrate check uses distinct module
data directories, a disabled backend, an isolated kubeconfig and an unused
Docker socket. The baseline overlay gate independently verifies the staged
manifest digest and renders locally. The live rehearsal directly uses the
staging command and retains its own backend, module data, kubeconfig, target
checks and cleanup.

For local offline verification, provide the staged inputs explicitly and run
the native commands in the [verification tiers](harness.md#verification-tiers). The standard PR validation
suite exercises the shared staging command offline with a local substitute
for curl. Use the original path filters or manual dispatch to run the
dedicated workflows with the pinned upstream inputs.

## Scheduled drift

The [Deterministic drift workflow](../../.github/workflows/drift.yml) runs
daily at 22:17 UTC on the default branch. Use **Actions → Deterministic
drift → Run workflow** to replay it on demand. A PR changing the workflow
file also runs the same hosted stage so maintainers can verify its wiring.

The stage runs the existing Markdown links, repository policy, and Python
supply-chain checks. Read each check's diagnostics in the run log.

- Status 0 means all three checks passed.
- Status 1 means a check completed and reported a problem. Repair the
  reported file or lock, or review the advisory and resolve the affected
  dependency.
- Status 2 means some evidence is incomplete. Check the prerequisite or
  advisory-service diagnostic and rerun. The stage still reports other
  results, including documentation findings.

After `make bootstrap`, replay from a checkout with Python 3.12.14, Make, and
uv 0.12.5 using `uv run --locked --offline python -m harness stage drift`. The
audit queries OSV when advisory data is missing from the local cache. A checkout
or tool-install failure appears in the hosted setup step before the stage starts.

## PR metadata

The metadata workflow checks repository policy at the exact trusted base SHA
and validates a visible closing issue link in human PR bodies. Titles and
branches follow the selected skill without a repository-specific syntax.
Dependabot is exempt from the issue link requirement.

To replay the job, check out its exact trusted base SHA and set
`GITHUB_EVENT_PATH` to a local event JSON file. Follow the setup steps at that
revision and run the `Validate pull request event` step of
[`.github/workflows/pr-metadata.yml`](../../.github/workflows/pr-metadata.yml)
at that SHA. The pre-migration workflow uses
`python -m scripts.repository_policy --pr-event`, and the migrated workflow uses
`python -m harness check repository-policy --pr-event`. The two commands can
format stderr differently.

## Restore a workflow step

Keep the failing revision and its staged inputs. Restore the exact step
and its `harness` inventory entry together. Use the job and step keys and
approved SHA-256 values in [the legacy step allowlist](../../harness/sprawl.py)
to check [the manifest](../../harness/manifest.toml). A newly computed
fingerprint alone cannot authorize a different inline command.

| Workflow and job | Historical invocation | Replay boundary |
| --- | --- | --- |
| [PR metadata](../../.github/workflows/pr-metadata.yml), issue-linked-pr-metadata | `python -m scripts.repository_policy --pr-event` | Same event and trusted base if the base lacks the harness. Use `make pr-event-check` locally. |
| [Validation](../../.github/workflows/validate.yml), validate | `make verify` | Repeat the dedicated OpenTofu and overlay checks with the same staged inputs. |
| Validation, supply-chain | `make supply-chain` | Same uv and advisory access. |
| Validation, workflows-asset | `make workflows-asset-check` | Same reviewed tool and release pins. |
| [Registered kind](../../.github/workflows/kind-plan.yml), offline-plan | `make kind-plan-check` | Same [Just and Git fixtures](registered-kind-lifecycle.md#run-the-offline-gate). |

For supply-chain, workflows-asset and offline-plan, first revert the
matching budget guard and workflow wiring together. Direct Make lacks
the watchdog and diagnostic handling. Check staging and final step limits
before adjusting a job budget. Run the base-aware inventory check above
and compare the native result before handoff.

### Fixture preparation

For rollback, restore the original setup steps from revision `1cafb95` in
[validate.yml](../../.github/workflows/validate.yml),
[kind-plan.yml](../../.github/workflows/kind-plan.yml) and
[kind-rehearsal.yml](../../.github/workflows/kind-rehearsal.yml) with the
matching entries in [the harness inventory](../../harness/manifest.toml).
Replay the restored preparation with the same verified fixtures and the native
offline gates. Rehearsal setup can be replayed through scratch backend
initialization on a disposable runner before any cluster operation.

### Drift trigger

To roll back the trigger, disable **Deterministic drift** in Actions or
remove its schedule and dispatch through a PR. The individual
`python -m harness check supply-chain`, `make docs-check`, and existing
PR jobs are still available.
