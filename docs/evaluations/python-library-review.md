# Python library review

## TL;DR

Keep argparse. Prioritize predictable operator input and record handling.
Reuse Python's existing parsers and the repository's private-file checks.
No new runtime dependency earned adoption. This 2026-12-22 review proposes
changes only. It grants no implementation or live-operation approval.

## Evidence and limits

At [a3c22ec](https://github.com/stanimirivanov/k8s-infrastructure/tree/a3c22ec7dc75de400a79d6f11683523d12173823),
P means `src/k8s_infrastructure_provider/` and Q means
`src/k8s_infrastructure_qualification/`. Line numbers refer to that revision.
The earlier inventory at `3b3dc1d` has the same Git tree. Repeating the AST
scan after reversing the [Typer pilot](typer.md) produced an identical index.

| Tracked Python | Files | Physical lines | Function definitions |
| --- | ---: | ---: | ---: |
| src | 217 | 32,269 | 1,409 |
| scripts | 177 | 11,697 | 240 |
| harness including tests | 108 | 13,687 | 538 |

The scan parsed every tracked .py file in those trees, indexed process,
file, locking, serialization, validation, polling, redaction and CLI calls,
and checked annotations, broad handlers and cognitive complexity. Manual
review followed selected high-impact paths. No identical AST bodies with
at least two statements spanning six lines were found. That comparison
misses renamed variables and similar policies. Neither the scan nor the
71 passing restored CLI characterizations proves all paths safe. No
cluster access, memory exhaustion or power-loss simulation was performed.

## Acceptance priorities

These are review recommendations. Track implementation separately in the
[refactoring queue](https://github.com/stanimirivanov/k8s-infrastructure/issues/248).
Keep sensitive diagnostics and reproductions private under the
[security policy](../../SECURITY.md).

- Require one clear selection across installed and checkout commands.
  Compare full documented forms, intentional repeated lists and refusals
  against fixtures before changing compatibility.
- Preserve original valid declaration and receipt bytes. Validate owner
  records consistently and preserve recoverable state across interruption.
- Measure subprocess and saved-plan resource budgets with synthetic fixtures.
  Keep cancellation, lock lifetime and error categories observable.
- Check native audit projections with independent actors, partial windows
  and malformed input. Distinguish invalid evidence from a successful result.

## Ranked replacement decisions

Rank considers risk reduction first and removable lines second. Minus/plus
figures estimate physical implementation lines removed and added, excluding
tests and migration. Overlapping rows cannot be summed. Keep means zero
change. Small is a focused change, medium needs compatibility fixtures,
large crosses multiple process or ownership boundaries.

| Rank and source | Approach and behavior to preserve or change | Decision · effort · −/+ |
| --- | --- | --- |
| 1 · P/isolated/_arguments.py:17–64 and P/cli/_command.py:46–64 | Use argparse exact spelling and the existing single-occurrence pattern. Keep repeated list inputs and safe error text. | Align input contracts · medium · 15/30–50 |
| 2 · P/cold_start/_preparation.py:58–81, P/registered/_encryption.py:39–50, P/resource_metrics/_operations.py:26–40 | Share a JSON object_pairs_hook inside provider records. Map duplicate errors to each caller. Keep the existing Draft 2020-12 schema and original valid bytes. Pydantic after decoding cannot restore lost keys. | Replace duplicate construction and permissive reads · medium · 16–22/20–34 |
| 3 · P/runtime/_runner.py:87–156, P/runtime/_processes.py:30–118, harness/native.py:50–129 | Compare selectors and monotonic deadlines with the existing bounded readers. Keep process-group cleanup, stdin backpressure, UTF-8, denial classification and progress. Keep the harness independent. | Investigate · large · 25–45/65–105 |
| 4 · P/transition/_journal.py:28–55, P/registered/_files.py:58–84, P/isolated/_state.py:79–98 | Share tempfile, replace and fsync mechanics only after preserving O_NOFOLLOW, compare-before-replace, exact bytes and lock ownership. Sync failure must stop progress. | Investigate · medium · 35–47/25–38 |
| 5 · P/registered/_files.py:45–55, P/records/_private.py:26–37 | Reuse read_private with the 64 MiB receipt limit. It also checks the parent and rechecks the path. Replay old archives, translate Refusal and size destroy plans separately. | Investigate · medium · 9–13/8–18 |
| 6 · Q/registered_audit/_projection.py:23–52,184–210 | Keep explicit domain validation. Add stage and status checks. A general model library would still need actor and window logic. | Validate evidence · small · 2/7–14 |
| 7 · P/registered/_files.py:88–111, P/isolated/_profile.py:84–99, P/transition/_journal.py:132–160 | Keep fcntl. A filelock migration needs evidence for file and directory descriptors, Bash interoperability and immediate versus timed refusal. | Keep · no work · 0/0 |
| 8 · Q/registered_audit/_witness.py:194–209, P/_readiness.py:20–91 | Keep bounded polling and selected kubectl waits. Tenacity would still need the exact transient cases, identity, terminal states and remaining budget. | Keep · no work · 0/0 |
| 9 · P/runtime/_diagnostics.py:37–76, P/runtime/_runner.py:30–52 | Keep allowlisted diagnostics. A generic regex filter cannot guarantee arbitrary private output stays withheld. | Keep · no work · 0/0 |
| 10 · P/assets/_transport.py:81–214, P/_quantities.py:1–49 | Retain bounded urllib and Decimal. Preserve redirect and digest checks and exact byte and millicore refusals. No new Kubernetes client prerequisite. | Keep · no work · 0/0 |
| 11 · P/resource_metrics/_serving.py:24–54, P/network/_assets.py:258–263, P/assets/_manifests.py:19–46 | Keep PyYAML safe loaders and specialized string-key handling. A global swap risks merge-key and implicit-scalar changes. | Keep · no work · 0/0 |
| 12 · harness/manifest.py:45–169, harness/check_docs.py:44–53,91–131, harness/locked_export.py:14–59 | Keep stdlib doctor validation, MarkdownIt and the locked export parser. Adding jsonschema to doctor breaks the no-site-packages path. Preserve every platform hash. | Keep · no work · 0/0 |

### Dependencies and maintenance

All recommended changes use [supported CPython 3.12](https://devguide.python.org/versions/)
under the [PSF license](https://docs.python.org/3.12/license.html) or locally
maintained [Apache-2.0](../../LICENSE) helpers. No new packages. Existing
[PyYAML](https://pypi.org/project/PyYAML/6.0.3/),
[jsonschema](https://pypi.org/project/jsonschema/4.26.0/) and
[markdown-it-py](https://pypi.org/project/markdown-it-py/) are maintained
MIT projects. Retain their scopes in [pyproject.toml](../../pyproject.toml).
The [earlier comparisons](dependencies.md) still govern transport, quantity,
readiness and the slower-release MIT requirements parser. No quantity
revisit condition was met.

Screened alternatives [Pydantic](https://pypi.org/project/pydantic/) and
[filelock](https://pypi.org/project/filelock/) are maintained MIT projects,
[Tenacity](https://pypi.org/project/tenacity/) is maintained under Apache-2.0.
Each would add a direct dependency. Pydantic also introduces a native core.
These were design comparisons only. No new resolution, transitive cost
estimate or compatibility qualification is claimed for them.

### Complexity and typing

The locked cognitive-complexity engine scored withdrawal at 88 and
configuration at 41 in scripts/providers/local_kind/minimal_demo/delegation/cli.py:1073,401.
The largest harness scores were 61 at harness/provider_independence.py:45
and 56 at harness/manifest.py:122. The maximum in src was 15. These are
prioritization signals, not ratchet failures. Separate lifecycle transitions
or manifest sections when next changing those owners. Parser replacement
would leave the transition logic intact.

The annotation heuristic flagged 1 definition in src, 2 in scripts and
95 in harness, including 91 in harness tests. It checks ordinary and
keyword-only parameters plus return annotations. It does not infer types.
P/pilot/_lifecycle.py:48 is an initializer. The forwarding functions at
scripts/capabilities/delegated_argo/qualification.py:27 and
scripts/capabilities/network/qualification.py:28 need historical keyword
compatibility if typed. No suppression or code change was made.
