# Kubernetes infrastructure engineering standards

## TL;DR

- Keep provider implementations explicit and share validation before
  abstraction.
- Separate offline validation, plan, apply, status and destroy.
- Treat state, target identity, credentials, network exposure and cost as
  security boundaries.
- Preserve cluster and resource identities during extraction and migration.
- Keep Argo CD installation separate from consumer Application ownership.
- Test success, refusal, timeout, partial failure and recovery behavior.

## Policy strength

Normative terms use the meanings in
[CONTRIBUTING.md](../../CONTRIBUTING.md#policy-language-and-sources-of-truth).
MUST and MUST NOT are requirements; SHOULD and SHOULD NOT are strong defaults
requiring a recorded reason to deviate; MAY is optional.

## Architecture and ownership

Organize code around provider profiles and independently operable capabilities:
substrate lifecycle, access delivery, Argo CD bootstrap, capability
qualification, cost policy and recovery.

- Provider networking, IAM, storage and Kubernetes resources remain explicit.
- Share parsing, validation and policy only when semantics are genuinely equal.
- Do not hide provider choices behind a lowest-common-denominator module.
- The infrastructure repository owns the substrate and Argo CD installation;
  consumers own Applications and workload desired state.
- State backend, credentials and kubeconfig are operator-controlled inputs, not
  repository artifacts or consumer handoff documents.

Use SOLID and patterns as reasoning tools, not quotas. Prefer composition,
precise names, small validators and direct provider configuration over generic
managers, inheritance hierarchies or speculative frameworks.

## Declarative cluster tree

All providers MUST keep `clusters/` declarative. Store cluster profiles,
Kubernetes resources, Kustomize overlays, values, schemas, release data,
OpenTofu configuration and native plan tests, locks and checksums here.
Container commands in probe Jobs describe workloads running in the cluster.
Host programs, executable files, symlinks, task recipes, embedded host
scripts, provisioners and external command data sources MUST stay outside
the tree. Renaming a script to a data extension violates the same rule.

Use native OpenTofu, kubectl and Kustomize operations first. Put remaining
host policy in the provider package, qualification verdicts in the
qualification package and engineering checks in `harness/`. Use the
[Python migration rules](#python-migration) for installed APIs and source
binding. Put optional task dispatch outside `clusters/`. Do not recreate
the removed implementation in `scripts/`, Just or runbook fences.

The [five frozen paths](../../harness/cluster_tree.py) under
`clusters/local-kind/registered-kind/` serve existing direct and Just
callers. Their contents must match the comparison base until retirement.
The schema remains declarative input.

| Temporary exception | Exit condition in the [#248 queue](https://github.com/stanimirivanov/k8s-infrastructure/issues/248) |
| --- | --- |
| `lib/registration.sh` | Remaining bootstrap, qualification and delegation callers hold FD 9. Retire their identity adapters by #326. |
| `lib/plans.sh` | Only private directory setup, evidence, pending-operation guards, runtime cleanup and qualification adapters remain. Retire them with their callers by #326. |
| `run.sh`, `adapter.just`, `mod.just` | #326 proves direct, alias, recipe and pinned caller parity, moves dispatch out and deletes remaining libraries. #327 removes the exception mechanism before #305. |

In each migration PR remove the replaced path and its inventory and guard
entries together. If a staged migration such as #266 needs to change a
surviving file, review that exact transition in the same PR. Bind any
temporary allowance to the path, reviewed before and after bytes, caller,
issue and removal condition. Test that another edit fails. Keep new policy
out of the adapter. Never change the comparison base to hide a change.

Run the [base comparison](harness.md#verify-a-python-migration) and
[registered gate](registered-kind-lifecycle.md#run-the-offline-gate) for
registered changes. Preserve locks through final evidence, old plans,
approvals, immutable revisions and receipt recovery. Report code deleted
separately from code moved. A consumer pin change needs its owner's approval.

## Python migration

For [#248](https://github.com/stanimirivanov/k8s-infrastructure/issues/248),
use the [Deploy Python layout](https://github.com/stanimirivanov/perfeng-deploy/blob/838b6de33f16fd0a3149d808642481bf68f8a20a/pyproject.toml)
as the reference. The following rules apply from the first change to a
capability, including work before its scheduled package migration.

1. Trace the public command, worker, imports, data, digest, failure handling
   and existing tests. Identify what a supported Kubernetes operation,
   standard library or locked dependency can remove. Explain any remaining
   local policy. Compare the old and new operator steps and implementation.
2. Keep reusable operations in `src/k8s_infrastructure_provider/` and evidence
   checks in `src/k8s_infrastructure_qualification/`. Use typed public APIs.
   Group related operations in a package such as
   `k8s_infrastructure_provider.assets`. Name implementation files
   `_module.py`. Re-export supported names in the owning `__init__.py`
   and declare them in `__all__`. Keep the implementation in one place.
   Callers outside the package, including legacy adapters, import from
   the package. Only package internals and focused tests of private
   boundaries may import private modules. Exercise public behavior
   through the exports in both editable and wheel installs.
   Keep tests, engineering checks and declarative assets in their own trees.
   For example, reuse the public Job completion assertion in qualification.
   Keep a provider operation independent of the qualification verdict.
3. Reduce existing `scripts/` and cluster-side Python to compatibility
   imports or dispatch for identified callers. No new helper modules,
   subprocess supervision, parsing, retries or policy there. Moving the
   download loop while leaving new worker control in a shim is incomplete.
   Do not copy the same rule into both trees or add another file-specific
   loader. Record the caller, reason and removal condition for each adapter.
4. Bind the required package sources and data to the reviewed revision,
   including archive selection and any affected digest. Prove a conflicting
   installed copy cannot win and a missing reviewed file fails. Keep prior
   pins executable. If source binding blocks the change, report the exact
   dependency on [#266](https://github.com/stanimirivanov/k8s-infrastructure/issues/266)
   before extending legacy code. Use [source selection](harness.md#source-selection-and-recovery)
   and native package discovery. Keep checkout adapters out of wheels.
5. Put new tests in focused modules. Exercise both public and compatibility
   routes with the same success and refusal cases. Mock external effects
   after the real import, argument and data boundaries under test. Report
   collected, passed and skipped cases separately. Keep tests for contracts
   until retirement is proven. Avoid unrelated suite rewrites.
   Follow [test design](#test-design) in both test trees. Register new
   [installed capability replays](harness.md#installed-package-checks)
   alongside their fixtures.

6. Treat each export as a contract. Identify its caller, required files,
   input and return guarantees, failure reasons and installation mode.
   Expose operations that complete a caller's task. Keep protocol helpers,
   constants and source inventories private unless a named compatibility
   caller still needs them. Review additions against the explicit export
   list in the package checks. Never derive that list from current imports.
7. Keep capability policy together. Share mechanisms such as bounded HTTP,
   document decoding and local rendering. Keep process adapters outside
   pure validation. Give each limit one owner, qualify inventories by
   capability and distinguish release declarations, individual artifacts,
   verified bytes, decoded resources and rendered output.
8. Validate declaration fields offline before external work. Run the same
   valid and refused inputs through preview, installed operations and staged
   adapters. Trap premature transfers and tool launches. Check limits below,
   at and above the boundary, including the extra byte in a bounded read.
   Test matching digests with invalid content separately from changed bytes
   and missing publisher evidence. Exercise real worker exits and timeouts
   through to safe receipts. Keep machine-readable reasons independent of
   display text and exclude raw output from evidence.

Run the [offline migration checks](harness.md#verify-a-python-migration).
For each acceptance criterion provide a command, observed result and remaining
limitation. Report deleted duplication separately from moved code. A smaller
diff alone cannot establish equivalence.

### Installed Python quality gate

Run `make package-check` for the maintained packages and `make verify` for
the full offline gate. Follow the [Deploy reference](https://github.com/stanimirivanov/perfeng-deploy/blob/838b6de33f16fd0a3149d808642481bf68f8a20a/pyproject.toml)
for Python 3.12 strict mypy, Ruff preview rules and formatting, McCabe
complexity at most 10, at most 30 statements and cognitive complexity at
most 15 per function. Keep this repository's 100-column formatter and
existing repository-wide lint rules so unmigrated code keeps its checks.
Use strict mypy once on both unpacked wheel packages. Keep ty scoped to
`harness/`, `scripts/` and `tests/`. Avoid placeholder exclusions, blanket
suppressions, ignored import edges and relaxed thresholds. A necessary
line-level exception must identify its rule and explain the safety boundary.

For each new package, declare its exports, protect the implementation in
`tool.importlinter.contracts` and add a forbidden import fixture. Classify
offline policy explicitly. Inject runners or use an adapter for external
work. Dispatch may compose adapters. Keep imports pointing from dispatch
to operations and from operations to policy. Add CLI contracts with the
first installed CLI in #271. See the [extension procedure](harness.md#verify-a-python-migration).

## Python and command design

- Use Python from `.python-version`, exact dependencies from `uv.lock`, Ruff
  formatting and the configured type checker.
- Keep import-time behavior side-effect-free.
- Separate parsing, identity/policy validation, process execution and CLI
  reporting so core behavior is testable without a live provider or cluster.
- Type public functions and operational boundaries. Normalize external data
  before core logic uses it.
- Build subprocess arguments as sequences, never interpolated shell strings.
- Capture text as UTF-8 with deliberate error behavior, bound execution and
  diagnostic size, preserve exit status and redact sensitive output.
- Use precise errors for invalid input, identity mismatch, missing prerequisite,
  timeout, dependency failure, partial operation and internal defect.
- Do not add lint-suppression comments merely to silence findings.

### Python docstrings and comments

- Use triple double quotes, an imperative summary that ends with a period, and
  a blank line between the summary and any additional detail.
  [PEP 257](https://peps.python.org/pep-0257/)
- Use Google-style `Args`, `Returns`, `Raises`, or `Attributes` sections when
  they help the reader. Put types in annotations. Use built-in generics such as
  `list[str]` and `dict[str, int]` where appropriate. Describe constraints,
  guarantees, side effects, and exceptions that callers need to handle.
  [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings)
  · [PEP 484](https://peps.python.org/pep-0484/)
  · [PEP 585](https://peps.python.org/pep-0585/)
- Wrap comment and docstring prose at 72 columns. Use complete sentences in
  block comments. Keep inline comments sparse and use them to explain the reason
  for a non-obvious constraint or workaround.
  [PEP 8](https://peps.python.org/pep-0008/#maximum-line-length)
- Document the purpose of public modules and the contracts of public entry
  points and callable interfaces. Document private helpers when callers need
  to know a non-obvious precondition or side effect. Use one sentence where it
  conveys the contract. Trivial helpers, getters, special methods, and
  overrides may rely on clear names, annotations, or inherited documentation.
  Treat documented operator commands and consumer imports as public entry
  points. Use the canonical docstrings for compatibility re-exports.
- Treat docstrings that feed command help as part of the CLI output. Preserve
  legacy help and diagnostics during documentation updates and verify parity
  when editing their source.

Start with the harness and compatibility code introduced by the first harness
pull request. Apply the standard to provider modules as their package moves
reach review.

### Python documentation checks

- On the Python files touched by the first harness pull request, run Ruff
  with `D205`, `D400`, `D401`, and `W505` and a 72-column documentation
  limit. Use the existing formatter for quote style. Review any expansion
  of the lint scope separately.
- Register deterministic, explanatory docstring examples with
  `doctest.DocTestSuite` and include the module in pytest discovery. Use tests with
  fixtures for filesystem, subprocess, Docker, and Kubernetes behavior.
- Review docstrings for useful caller contracts and apply the documented
  exemptions. Revisit `interrogate` if missing documentation becomes a
  recurring issue. Exercise public behavior under the [separate statement
  and branch floors](provider-coverage-qualification.md#offline-package-gate).

## Terraform and provider stacks

- Pin Terraform/OpenTofu and provider versions; commit the dependency lock.
- Keep state remote or in an explicitly protected local path outside Git.
- Never pass secrets with `-var` command arguments or commit secret tfvars.
- Format and validate every root. Run static/security checks selected by the
  implementation before a plan can be accepted.
- Plan and apply use the same reviewed variables, backend, provider account,
  region and locked dependencies.
- Persist a plan only when required for a reviewed apply; treat it as sensitive,
  exclude it from Git and delete it through an explicit cleanup path.
- Use stable resource addresses and `moved`/`import` blocks for reviewed state
  transitions. Do not disguise replacement as refactoring.
- Outputs expose only the non-secret capability handoff.

## Kubernetes and Argo CD

- Use a dedicated kubeconfig and exact context; never rely on the ambient
  default context.
- Verify provider, cluster name, server identity and ownership labels before
  mutation.
- Pin Kubernetes and controller releases according to the provider/profile
  contract. Mutable branches are not deployment inputs.
- Install Argo CD declaratively and prove each controller's rollout and
  readiness with bounded waits.
- Do not create consumer Projects, Applications, namespaces or workload
  credentials in the infrastructure bootstrap.
- Keep infrastructure controller ownership disjoint from consumer GitOps
  ownership; never run competing reconcilers for one resource.
- Destruction states retained resources and requires an exact confirmation
  distinct from apply.

## Identity, idempotency and recovery

- Define identity from stable provider/account/project/compartment, region,
  cluster, context, backend and state/workspace values.
- Refuse redirected state, an unexpected context or an unowned existing
  resource.
- Idempotency means the same reviewed input converges on the same owned target;
  it does not mean adopting or replacing arbitrary matching names.
- A partial operation records completed phase and safe inspection without
  leaking credentials.
- Recovery does not silently rotate credentials, replace state, delete retained
  data, widen a firewall or select a billable fallback.
- State migration and ownership cutover have explicit preconditions, backup,
  validation and rollback.

## Security, networking and cost

- Apply least privilege to provider identities, state backends, Kubernetes
  access and CI permissions.
- Administrative endpoints are source-restricted or private. Public
  `0.0.0.0/0` access is not a default.
- Bound resource counts, sizes, retries, concurrency and execution time.
- Fail closed when a free/low-cost profile selects an unapproved SKU, size,
  region, architecture or supporting resource.
- Quotas are enforcement where available. Budgets and anomaly alerts are
  delayed notification and MUST NOT be described as spending caps.
- Live changes include provider inventory and billing-eligibility verification.
- Never fall back from unavailable free capacity to paid capacity implicitly.

## Testing and validation

Use the lowest boundary that proves behavior:

- pure input, identity, capability and cost-policy tests;
- orchestration tests with process/provider boundaries replaced;
- Terraform format, validate, static analysis and reviewed plan assertions;
- Kustomize rendering and Kubernetes schema/policy checks;
- focused live acceptance only for behavior mocks cannot prove; and
- consumer acceptance after a separately reviewed ownership cutover.

Tests are deterministic, isolated and independent of network, credentials,
wall clock, locale, host paths and order unless one is the subject. Defect fixes
SHOULD begin with a failing regression test. Never weaken assertions or extend
timeouts without diagnosing the cause.

### Test design

- Tests in `tests/` and `harness/tests/` SHOULD each specify one observable
  behavior through a public interface. Name what the system accepts, refuses
  or recovers from. Parameterize equivalent cases. Explain when a private
  boundary is the only way to prove a contract.
- During review, identify which requirement would change each module.
  Keep behavior, its fixtures and related assertions easy to find. Share
  setup when it represents the same contract. Avoid dependencies on another
  test's execution or mutable state. Use churn and complexity together to
  prioritize review. File size alone never blocks a change.
- Production MUST remain independent of tests and the harness. Test helpers
  MUST remain independent of collected suites. Move shared setup to focused
  fixtures. Follow the [test import and complexity checks](harness.md#test-dependencies-and-complexity)
  for suite replays and existing functions above the limits.
- Substantial executable programs and structured test inputs MUST live in
  reviewable fixture files. Run Python fixtures through Ruff and ty and
  validate data with its native parser. Keep small examples inline when
  seeing the literal input helps explain the assertion.
- Use the [unit and integration selections](provider-coverage-qualification.md#offline-package-gate).
  Keep units offline and independent of elapsed time. Exercise real local
  process boundaries in integration tests. Record skips, runtime and any
  inconsistent outcomes. Follow the [unit timing and independence guide](provider-coverage-qualification.md#unit-timing-and-independence).
  Keep repeats and reordering opt-in. Preserve first failures and compare
  matching runs only. Check risky behavior with branch evidence and
  [targeted public API mutations](mutation-testing-qualification.md).

## Documentation and dependencies

- Document prerequisites, target identity, preview behavior, mutations,
  healthy signals, failure classes, cost assumptions, recovery and destroy.
- Operational behavior and troubleshooting change together.
- Long documents follow the TL;DR policy in CONTRIBUTING.
- Accepted ADRs remain historical and are superseded rather than rewritten.
- Dependencies and external tools need a current use, compatible license,
  maintained release, exact lock/checksum and proportionate replacement
  boundary.

## Required verification

Run `make validate`. Each provider or cluster implementation adds its exact
offline format, validation, policy and plan checks to the command surface and
CI. Live validation is required only when the issue explicitly authorizes a
named target.
