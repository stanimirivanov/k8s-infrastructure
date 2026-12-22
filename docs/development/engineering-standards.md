# Kubernetes infrastructure engineering standards

## TL;DR

- Use this checkout for engineering requirements and the
  [local check map](#required-verification) for evidence.
- Keep provider choices explicit and consumer workload ownership separate.
- Protect target identity, state, credentials, network exposure and cost.
- Test observable behavior across supported routes, including refusal,
  timeout, partial failure and recovery.
- Record deviations using the [contribution policy](../../CONTRIBUTING.md#policy-language-and-sources-of-truth).

## Policy strength

[CONTRIBUTING.md](../../CONTRIBUTING.md#policy-language-and-sources-of-truth)
defines the policy terms and exception process. This document states the
engineering rules. The [harness guide](harness.md#verification-tiers)
explains how to run and troubleshoot checks. A rule still applies when
its evidence needs human review.

## Architecture and ownership

Infrastructure owns substrate lifecycle and Argo CD installation.
Consumers own Applications and workload desired state. Providers MUST keep
networking, IAM, storage and Kubernetes choices visible. Backend selection,
credentials and kubeconfig MUST remain operator-controlled and outside Git
and consumer handoff documents.

Code SHOULD group independently operable capabilities by provider profile,
including access delivery, qualification, cost policy and recovery. Share
parsing, validation or policy only where semantics agree. Prefer composition,
precise names and small validators. Contributors MAY use design patterns
to explain a choice. Review the provider behavior a shared abstraction
preserves and the decisions it might hide.

## Declarative cluster tree

All providers MUST keep `clusters/` declarative. It holds profiles, Kubernetes
resources, Kustomize overlays, values, schemas, release data, OpenTofu
configuration, native plan tests, locks and checksums. Container commands
in probe Jobs describe in-cluster workloads. Host programs, executable files,
links, task recipes, embedded host scripts, provisioners and external command
data sources MUST stay outside this tree, regardless of filename.

Contributors SHOULD use native OpenTofu, kubectl and Kustomize operations
first. Remaining host logic MUST follow the [Python migration](#python-migration)
rules. Task dispatch MAY live outside `clusters/`. Removed implementations
MUST NOT reappear in adapters, Just recipes or runbook fences.

The [five frozen paths](../../harness/cluster_tree.py) under
`clusters/local-kind/registered-kind/` MUST match the reviewed base until
retired. The schema remains declarative input.

| Temporary exception | Retirement condition |
| --- | --- |
| `lib/registration.sh` | Migrate the bootstrap, qualification and delegation identity callers while preserving the lock on file descriptor 9. |
| `lib/plans.sh` | Migrate private directory setup, evidence, pending-operation guards, runtime cleanup and qualification callers. |
| `run.sh`, `adapter.just`, `mod.just` | Prove direct, alias, recipe and pinned caller parity. Move dispatch out, delete both libraries and remove the exception mechanism before final archive and wheel review. |

A migration MUST remove the retired path, guard and inventory entries
together. Any temporary transition MUST bind the exact path, before and
after bytes, caller, issue and removal condition in the same PR, with a
test refusing another edit. Contributors MUST NOT change the comparison
base to hide a change.

Registered changes MUST pass the [base comparison](testing.md#verify-a-python-migration)
and [registered gate](registered-kind-lifecycle.md#run-the-offline-gate).
They MUST preserve locks through final evidence, old plans, approvals,
immutable revisions and receipt recovery. Consumer pin changes MUST have
the consumer owner's approval.

## Python migration

These rules apply from the first capability change. The
[Deploy layout](https://github.com/stanimirivanov/perfeng-deploy/blob/838b6de33f16fd0a3149d808642481bf68f8a20a/pyproject.toml)
records the design's provenance. All applicable settings and checks are
local. No Deploy clone, external issue or installed agent skill is needed
to interpret them.

### Required boundaries

1. Contributors MUST trace the public command, worker, imports, inputs,
   digests, failure handling and tests. Compare old and new operator steps.
   Identify what Kubernetes, the standard library or a locked dependency
   can replace. Explain each remaining provider rule.
2. Reusable operations MUST live in `src/k8s_infrastructure_provider/`,
   evidence checks in `src/k8s_infrastructure_qualification/` and engineering
   checks in `harness/`. Provider operations MUST remain independent of
   qualification verdicts. Keep policy together by capability. Share
   mechanisms such as bounded HTTP, document decoding and local rendering.
3. Packages MUST define typed operations in private `_module.py` files and
   expose supported names through `__init__.py` and explicit `__all__`.
   Callers MUST import through the package. Only package internals and
   focused tests of private boundaries MAY import private modules.
   Reviewers MUST check each export's caller, required files, inputs,
   results, failures and installation mode against an independent list.
   Helpers, constants and source inventories MUST stay private unless
   a named compatibility caller needs them.
4. Checkout adapters MUST be limited to forwarding imports and dispatch for
   named callers. Record why each survives and when it can be removed.
   Contributors MUST NOT add helpers, subprocess supervision, parsing,
   retries, duplicate policy or file-specific loaders in `scripts/` or
   cluster-side Python. Checkout adapters MUST stay out of wheels.
   Changes to [frozen boundaries](testing.md#python-adapter-contracts) MUST
   identify the caller, owner, replacement, removal condition and rollback.
   Review the old and new success and refusal cases against the same base.
5. The selected revision MUST supply all required code and data. Update
   source inventories and digests together. Prove that missing reviewed
   files fail, a conflicting installation cannot win and prior pins still
   work. Report the exact [source selection](harness.md#source-selection-and-recovery)
   blocker before considering any legacy extension.
6. Each new package MUST declare exports, protect implementation imports
   in `tool.importlinter.contracts` and add a forbidden import fixture.
   Command dispatch MAY compose process adapters. Dependencies MUST flow
   from dispatch to operations to policy. Offline policy MUST use injected
   I/O and remain independent of native adapters. The installed `k8s-infrastructure`
   command and corresponding checkout routes MUST pass equivalent success
   and refusal tests.

### Migration evidence

A migration MUST exercise public exports in editable and wheel installs
and compare supported compatibility routes with the same accepted and
refused inputs. Test the actual import, argument and data boundaries
before substituting external effects. Register [installed replays](testing.md#installed-package-checks)
alongside their fixtures. Preserve contract tests until retirement is proven.

Each limit MUST have one owner. Distinguish release declarations, artifacts,
verified bytes, decoded resources and rendered output. Asset checks MUST
reject invalid declarations offline before any transfer or native launch.
Exercise values below, at and above each boundary, including the extra byte
in a bounded read. Distinguish matching digests with invalid content from
changed bytes and missing publisher evidence. Test worker exits and timeouts
through to safe receipts. Machine-readable reasons MUST remain independent
of display text and exclude raw output.

PR evidence MUST map each acceptance criterion to a command, observed
result and limitation. Report removed duplication separately from moved
code. Use the [migration procedure](testing.md#verify-a-python-migration)
and [test design rules](#test-design).

### Installed Python quality gate

The [project configuration](../../pyproject.toml), [Python selection](../../.python-version)
and [Makefile](../../Makefile) define the following distinct environments.
Changes MUST preserve each mode and its checks.

| Mode | Local contract and evidence |
| --- | --- |
| Checkout | `make bootstrap` uses `uv sync --locked --no-install-project`. The development group stages tools and dependencies, including TLS and registered declarations. Checkout commands use `uv run --locked --offline --no-sync`. |
| Staged runtime | `make package-check` checks the dependency-only environment against staged Python, project and lock metadata before installing the project. |
| Editable | In temporary sources, locked sync installs the project. The installed tests exercise public operations and uninstall from outside the source tree. |
| Wheel | The same gate builds an sdist and wheel, checks exact members and types on unpacked code, installs the wheel without dependency resolution into a locked no-dev environment, tests core transfers, then exercises TLS, registered declarations and host admission extras and uninstall. |

The distribution accepts Python `>=3.12`. Repository checks target Python
3.12 and uv 0.12.5. The wheel contains the two maintained package trees,
their type markers and reviewed package data. See the [installation tests](../../harness/tests/installable_package.py)
and [local installation procedure](harness.md#install-the-library-slice).

## Python and command design

- Imports MUST be side-effect-free. Public functions and operational
  boundaries MUST be typed. Normalize external data before core processing.
- Parsing, identity checks, policy, execution and reporting SHOULD be
  separate so behavior can be tested without provider access.
- Subprocesses MUST use argument sequences without shell interpolation.
  Bound execution and diagnostics, handle UTF-8 decoding deliberately,
  preserve exit status and redact sensitive output.
- Errors MUST distinguish invalid input, identity mismatch, missing
  prerequisite, timeout, dependency failure, partial operation and defect.
- Blanket suppressions, ignored import edges, placeholder exclusions and
  relaxed limits MUST NOT hide findings. A necessary line exception MUST
  name the rule and explain the safety boundary.

### Python docstrings and comments

Public modules, operator commands, consumer imports and callable interfaces
MUST document the constraints, guarantees, effects and exceptions callers
need. Compatibility re-exports SHOULD reuse canonical documentation.
Help generated from docstrings MUST retain CLI behavior and diagnostics.

Docstrings SHOULD use triple double quotes, an imperative summary ending
in a period and a blank line before detail. Comment and docstring prose SHOULD wrap
at 72 columns. Use complete block comments and reserve inline comments for
non-obvious constraints. Put types in annotations using built-in generics.
Authors MAY add Google-style argument, result, exception or attribute
sections. Trivial helpers, getters, special methods and overrides MAY rely
on clear names, annotations or inherited documentation. Explain private
preconditions and effects when they are surprising.

### Python documentation checks

`make package-check` selects Ruff's D1 rules for `src/`. Reviewers MUST
check contract accuracy, exemptions and help parity manually. For the scoped
documentation review, run `ruff check --select D205,D400,D401,W505 --config 'lint.pycodestyle.max-doc-length=72'`
with the affected paths below as arguments. This manual invocation is
separate from the Make gates.

- Under `harness/` review `__init__.py`, `__main__.py`, `check_docs.py`,
  `manifest.py` and `repository_policy.py`.
- Under `harness/tests/` review `__init__.py`, `suite.py`, `test_check_docs.py`,
  `test_cli.py` and `test_repository_policy.py`.
- Under `scripts/` review `check_docs.py` and `repository_policy.py`.

Review any expansion separately. Deterministic executable examples MUST
be registered with `doctest.DocTestSuite` and included in pytest discovery.
Use fixtures for filesystem, subprocess, Docker and Kubernetes behavior.

## Terraform and provider stacks

- Stacks MUST pin Terraform or OpenTofu and provider versions, commit the
  dependency lock and protect remote or local state outside Git.
  Secrets MUST NOT travel through `-var` arguments or committed tfvars.
- Each root MUST pass formatting, validation and its selected static and
  security checks before accepting a plan. Apply MUST use the reviewed
  variables, backend, account, region and locked dependencies.
- Persisted plans MUST be necessary for a reviewed apply, protected as
  sensitive and removed through explicit cleanup. Outputs MUST expose
  only the non-secret capability handoff.
- Transitions MUST preserve stable resource addresses and disclose
  replacement. Use reviewed `moved` or `import` blocks where applicable.

## Kubernetes and Argo CD

- Operations MUST use a dedicated kubeconfig and exact context. Before
  mutation, verify the provider, cluster name, server and ownership labels.
- Profiles MUST pin Kubernetes and controller releases. Mutable branches
  MUST NOT serve as deployment inputs.
- Argo CD installation MUST be declarative and prove each controller's
  rollout and readiness with bounded waits. Bootstrap MUST NOT create
  consumer Projects, Applications, namespaces or workload credentials.
  Reconcilers MUST have disjoint ownership.
- Destruction MUST identify retained resources and require exact
  confirmation separate from apply.

## Identity, idempotency and recovery

Operations MUST bind the applicable provider, account, project or compartment,
region, cluster, context, backend and workspace. Identical reviewed inputs
MUST converge on the same owned target. Refuse redirected state, unexpected
contexts and unowned resources even when names match.

Partial operations MUST record the completed phase and safe inspection
steps. Recovery MUST NOT silently rotate credentials, replace state, delete
retained data, widen access or select a billable fallback. State migration
and ownership cutover MUST specify preconditions, backup, validation and
rollback.

## Security, networking and cost

Identities, state access, Kubernetes permissions and CI permissions MUST
follow least privilege. Administrative endpoints MUST be private or
source-restricted. Operations MUST bound counts, sizes, retries,
concurrency and time.

For billable providers, operators MUST verify cost eligibility before
apply and check provider inventory and billing afterward. A constrained profile MUST refuse unapproved SKUs, sizes,
regions, architectures and supporting resources. Unavailable free capacity
MUST NOT trigger implicit paid fallback. Use quotas where available.
Delayed budgets and anomaly alerts MUST NOT be described as spending caps.

## Testing and validation

Tests MUST be deterministic, isolated and independent of credentials,
external networks, wall clock, locale, host paths and order unless the
dependency is the subject under test. Defect fixes SHOULD start with a
failing regression. Contributors MUST diagnose a failure before changing
an assertion or timeout and MUST preserve equivalent coverage.

Use the lowest boundary that proves the claim. Start with pure validation,
then exercise orchestration with substituted external effects, native plan
assertions, rendering and schema or policy checks as applicable. A live
claim MUST have separate [authorization](../../CONTRIBUTING.md#external-operations-and-destructive-actions)
and evidence for the named target. Consumers own acceptance after their
separately reviewed cutover.

### Evidence for operator outcomes

Start with the [agreed outcome](../../CONTRIBUTING.md#agree-on-the-outcome).
Review the same starting conditions and failure case on both revisions.
Explain differences in inputs or tools. Report these claims separately
and only where relevant.

| Claim | What the reviewer can verify |
| --- | --- |
| Engineering check | Name the tested boundary and result. A [runbook parser test](../../harness/tests/test_runbook_commands.py) accepts argument spelling without dispatch. Even a pass leaves installation unqualified. |
| Operator outcome | Exercise the documented entry point. Record what the actor read, decided and ran, the observed result, refusal and side effects. Mark simulations. A repeatable preview proves only preview behavior. |
| Live qualification | Require separate authority and observations for the named target, profile, revision and operation. For installation, check identity and actual base and controller readiness. Record omissions and retain evidence privately. |
| Adoption | Link the consumer owner's independent decision and acceptance for its selected revision. Provider qualification alone cannot establish adoption. |

For [milestone 8 checkpoints](https://github.com/stanimirivanov/k8s-infrastructure/issues/248), compare the affected
[pilot measures](../quality-requirements.md#measures) with the
[starting point](../quality-requirements.md#starting-point) at each boundary.
Link results and gaps in the tracking issue. Keep routine PRs scoped to
their affected outcomes.

| Steps | Review at the end of the group |
| --- | --- |
| P01–04 | Repeat setup, custody, recovery and refusal before effects |
| P05–09 | Version decision, profile choice, reconnect identity and installed commands |
| P10–14 | Reading, commands, headroom, transfers, effects and readiness across shells |
| P15–18 | Diagnosis, safe stops and independent usability results |
| P19–22 | Ownership, support limits and outstanding qualification evidence |

At P18 follow the [independent evaluation](../quality-requirements.md#independent-evaluation).
Give an unfamiliar engineer and a fresh-context agent only the task and
public entry point. Source inspection, coaching or private review notes
cannot count as unaided completion. Record help and wrong turns. The
owner decides whether to revise and repeat or extend the pilot.

### Test design

| Behavior under review | Owner and location |
| --- | --- |
| Provider operations, qualification verdicts, adapters, commands and manifests | The capability change owns regression cases in `tests/` and deterministic inputs in `tests/fixtures/`. |
| Engineering checks, package contents, installed and pinned archive replays | The harness change owns `harness/tests/` and its fixtures. Reuse capability cases where the behavior is identical. |
| Public executable examples | The module owner keeps deterministic doctests with the API. |
| Real consumer lock, adoption and workload behavior | The consumer owns acceptance. Infrastructure tests the handoff contract against reviewed inputs. |

A test SHOULD describe one observable behavior at a public boundary.
Parameterize equivalent cases. Explain when only a private boundary can
prove the contract. Reviewers SHOULD group cases by the requirement that
would change them and use churn and complexity to prioritize work.
Reviewers MUST NOT reject a file on length alone. For example, a restart
test can show which receipt survives a failed resume and whether retry is refused.
Counting helper calls cannot establish that behavior.

Production MUST remain independent of tests and the harness. Shared helpers
MUST remain independent of collected suites. Only [registered replays and the discovery probe](testing.md#test-dependencies-and-complexity)
MAY load suites as fixtures. Substantial programs and structured inputs
MUST live in reviewable fixture files. Check Python fixtures with Ruff and
ty and parse data with its native parser. Small examples MAY stay inline.

Units MUST run offline without depending on elapsed time. Real local
process and loopback tests MUST run in the integration lane. Record
collection, passes, skips, duration and inconsistent outcomes. The 60-second unit timing reference is
advisory. Preserve
first failures and compare matching runs. Contributors MAY opt into
[reordering or repeats](testing.md#unit-timing-and-independence)
and [targeted public API mutations](mutation-testing.md).
For risky behavior, reviewers SHOULD examine missed branches and demonstrate
a meaningful failure when the protection is removed.

## Documentation and dependencies

Changes MUST document applicable prerequisites, identity, previews,
mutations, health, failure modes, cost, recovery and destruction. Follow the
[summary, troubleshooting and ADR rules](../../CONTRIBUTING.md#documentation).
Dependencies and tools MUST have a current use, compatible license,
maintained release, exact lock or checksum and proportionate replacement
boundary. See the [dependency policy](dependency-policy.md).

## Required verification

Contributors MUST follow the [verification procedure](../../CONTRIBUTING.md#verification-and-constrained-environments).
Each provider or cluster implementation MUST add its applicable format,
validation, security and plan checks to local targets and the associated CI
job in the same PR. Hosted checks do not replace offline laptop evidence.

### Local check map

| Check | Machine-enforced scope |
| --- | --- |
| `make doctor` and `make bootstrap` | [Tool discovery](../../harness/doctor.py) and locked dependency setup. Bootstrap may need downloads. |
| `make docs-check` | [Repository policy](../../harness/repository_policy.py) checks local links and anchors, summary placement by size, headings and path, template structure and ADR index consistency. Focused tests cover capacity, quickstart and runbook commands. |
| `make check` | Includes docs and Ruff formatting with a 100-column target. Checks the locked environment, Ruff E4/E7/E9/F/I/UP/B, ty on `harness/`, `scripts/` and `tests/`, and [checkout import boundaries](../../harness/checkout.toml). |
| `make check` in Git | Script-sprawl compares executable inventory, workflow wiring, [adapter contracts](testing.md#python-adapter-contracts) and cluster inputs with the reviewed base. [Complexity comparison](../../harness/complexity.py) checks changed Python under both `tests/` and `harness/`, including fixtures. |
| `make package-check` | Ruff preview on `src/` and private import checks on `scripts/` and `clusters/`. Flake8 checks cognitive complexity on `src/`. [Install tests](../../harness/tests/installable_package.py) check private filenames, contents, exports, source selection, CLI behavior, uninstall, package imports and one strict mypy run across both unpacked packages. |
| `make test` | Unit and integration pytest runs include doctests. [Coverage gate](../../harness/coverage_gate.py) requires at least 90% statements and 90% branch exits independently for each maintained package, both measurement contexts and the qualification Job child context. It rejects excluded lines and incomplete source inventories. Includes [Perfeng archive replay](provider-consumer-pin-qualification.md#automated-offline-gate) in a full clone. |
| `make verify` | Combines check, test and package-check with `make configuration-check` for selected profiles and releases and `make metrics-check` for Helm lint and rendering. |
| `make validate` | Includes verify plus `make supply-chain` for lock consistency, hashed export preflight and `uv audit --locked`. Advisory access can require a network connection. |

In [pyproject.toml](../../pyproject.toml), Ruff sets McCabe and statement
limits under `tool.ruff.lint.mccabe` and `tool.ruff.lint.pylint`.
The [Makefile](../../Makefile) selects C901, PLR0915 and Flake8 CCR001
for packages. The [comparison](../../harness/complexity.py) uses the same
Ruff settings and computes cognitive complexity for test and harness code.

The per-function ceilings are **10 McCabe complexity**, **30 statements**
and **15 cognitive complexity**. They apply to `src/` through package-check.
In the Git comparison for harness and test code, an existing excess MAY
remain only at the same path and qualified name with no increase for that
rule. A moved or renamed function MUST meet the limits. The formatter's
100-column target is separate from the 72-column documentation review.

### Dedicated checks and human review

Use the [verification tiers](harness.md#verification-tiers) to select
additional evidence. The following checks are outside the default verify
target.

| Affected surface | Dedicated evidence |
| --- | --- |
| Registered lifecycle and legacy routes | `make kind-plan-check` with pinned Just and reviewed Git fixtures. |
| OpenTofu roots | `make iac-pilot-check`, `make kind-baseline-check`, `make kind-recovery-qualification-check` or `make kind-perfeng-checkout-check` for format, validation and native tests of the corresponding initialized root. |
| Baseline Argo CD and upstream assets | `make kind-baseline-argo-check` uses staged inputs. `make workflows-asset-check` includes delegated Argo, network and database checks and fetches pinned assets. |
| Provider independence | `python -m harness check provider-independence` in the locked environment exercises an archive without the harness. |
| PR metadata | `make pr-event-check` checks the supplied event for issue linkage. Reviewers inspect the protected-path list and before/after evidence. |

Reviewers MUST assess ownership, authorization, compatibility, semantic
equivalence, failure recovery, security and cost for the affected surface.
Check that tests would detect a changed outcome, that defaults have
deviation evidence where needed and that any accepted decision remains
intact. Automation samples commands and validates structure. It cannot
establish operator intent, documentation quality, complete policy coverage
or live readiness.
