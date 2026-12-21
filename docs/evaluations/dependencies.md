# Dependency comparisons

## TL;DR

- These are bounded comparisons recorded in December 2026. They do not measure current dependency counts or certify a release.
- Use [dependency policy](../development/dependency-policy.md) for admission, pin rotation and incident response.
- Retain negative results if a candidate is withdrawn. Recheck the same refusal cases before switching implementations.

## Release transport

Recorded 2026-12-16 in `df76700`. This was a tool comparison for bounded downloads.

The transport adds no binary or Python package prerequisite. Python's
blocking socket timeout requires subprocess supervision to enforce a
wall-clock budget. curl supplies a transfer deadline, but would add a
runtime binary and still need redirect-host and SHA-256 policy. Its
streaming cap for responses without a length requires curl 8.4.0 or newer.
vendir can verify pinned HTTP checksums, but would add a binary and another
staging configuration while leaving the redirect and transfer limits to the
caller. [Python HTTP client](https://docs.python.org/3.12/library/urllib.request.html)
· [curl options](https://curl.se/docs/manpage.html#--max-filesize)
· [vendir HTTP specification](https://carvel.dev/vendir/docs/v0.47.x/vendir-spec/)

## Kubernetes quantity decision

Recorded 2026-12-16 in `08f1a89`.

For [#257](https://github.com/stanimirivanov/k8s-infrastructure/issues/257),
keep the [shared Decimal parser](../../src/k8s_infrastructure_provider/_quantities.py)
for exact integer bytes and millicores. The installed `quantity` operation
and the checkout imports use the same conversion rules.
The [official Python client](https://pypi.org/project/kubernetes/37.0.3/)
converts a wider quantity language. Adopting it would remove the scale
factors but still require local type, length, syntax, unit, precision,
integrality, zero and signed 64-bit checks.

The [offline tests](../../tests/test_resource_quantities.py) check a
[shared corpus](../../tests/fixtures/resource_quantities.py) of 49
examples and 780 generated cases. An independent rational calculation
checks the 13 CPU and memory scales at and around five magnitudes and
four decimal positions. All 829 passed locally even at caller precision
six. The [candidate comparison](../../harness/tests/quantity_comparison.py)
uses `kubernetes.utils.quantity.parse_quantity`, converts cores to
millicores and enforces finite integral output, range and opt-in zero.
Every disagreement was an acceptance of a locally refused input.

| Decimal precision | Example disagreements | Generated disagreements |
| --- | ---: | ---: |
| 28 (default) | 21 | 8 |
| 80 (local scaling precision) | 19 | 0 |

For example, at precision 28, `9223372036854775807.000000000000001m`
rounds to the maximum allowed millicore count. At 80 the fractional
result is rejected, but `1Mi` as CPU, `1000m` as memory, `1e3` and an
overlength zero-padded one still pass. These are local accounting
constraints. The comparison makes no claim about API server validation.

### Cost and replay

On Linux amd64 with CPython 3.12.14 and uv 0.12.5, adding the client to a
copy of the `5fdc1b2` project increased the universal lock from 47 to 71
packages and 288,208 to 554,973 bytes. All existing versions stayed fixed.
The runtime-only environment installed 27 distributions including PyYAML,
up from one. The 26 additions accounted for 96,770,940 bytes summed over
installed distribution files excluding bytecode. The repository lock stays
unchanged.

To repeat, copy `pyproject.toml`, `uv.lock` and `.python-version` to an empty
temporary directory. There, resolve with `uv add --no-sync kubernetes==37.0.3`
and stage runtime wheels with
`uv sync --locked --no-install-project --no-dev --no-build`. This preparation
may need network access. The temporary resolution is disposable and
transitive versions can change. Return to the checkout root and use that
environment's Python for
`python -m unittest harness.tests.quantity_comparison tests.test_resource_quantities`.
Normal verification runs the local corpus without installing the client.

Offline, fresh isolated Python processes in the same trial environment
imported one implementation and converted `1750m` once. Each used
`python -I` with the checkout explicitly prepended to the import path.
After one warm-up per implementation, 11 alternating runs each measured
median wall times of 15.3 ms locally and 167.4 ms for the client, including
process startup and exit. These observations inform the dependency choice
and are not timing thresholds. Revisit if another capability already
requires the client and the same refusal cases can be preserved with less
code.

## Readiness waits

Recorded 2026-12-16 in `5a85aa6`.

For [#258](https://github.com/stanimirivanov/k8s-infrastructure/issues/258),
use the installed `k8s_infrastructure_provider.Readiness` with the selected
target's kubectl runner and deadline. Network health and delegated Argo
qualification forward to this operation until #282 and #284 migrate their
callers. Two rollout command builders become one. Two polling loops become
one for the predicates below. The package adds identity checks and bounds
the subprocess as well as the loop. No new runtime dependency or operator
step is required. The client cost measured above would also apply to a
Python watch, which would need its own target, reconnect and deadline handling.

With kubectl v1.35.0 staged, run
`python -m unittest harness.tests.readiness_comparison` from the checkout
in the locked environment. The [fixture](../../harness/tests/readiness_comparison.py)
serves synthetic responses on loopback with a private temporary config.
One run on Linux gave the following results. Calls count named resource
reads and watch streams, excluding discovery. Times include process startup
and the two-second interval for repeated reads. These are observations,
not performance thresholds.

| Transition | Operation | Processes | Calls | Seconds | Outcome |
| --- | --- | ---: | ---: | ---: | --- |
| Workflow running to succeeded | get phase and identity | 2 | 2 | 2.07 | success |
| Workflow running to succeeded | wait for Succeeded | 1 | 2 | 0.14 | success |
| Workflow running to failed | get phase and identity | 2 | 2 | 2.07 | failed on first terminal read |
| Workflow running to failed | wait for Succeeded | 1 | 2 | 1.03 | fixture timeout, failure reason lost |
| Deployment stale to ready | rollout status | 1 | 2 | 0.04 | success |
| Deployment interrupted watch | rollout status | 1 | 3 | 1.16 | success after reconnect |
| OnDelete stale to ready | get status | 2 | 2 | 2.07 | exact two-node evidence |
| OnDelete | rollout status | 1 | 2 | 0.03 | unsupported strategy |

Native replay shortens the timeout to one second, four for reconnection.
It also checks deletion, progress failure and stale-generation timeout.
The [adapter tests](../../tests/test_readiness.py) cover target binding,
deadline exhaustion and the independent HTTPRoute parent predicate.
A watch disconnect is handled inside the bounded rollout process. A
failed command is final. No watch is started by preview and no fixture
result qualifies live infrastructure.

## Python audit comparison

Recorded 2026-12-17 in `84c56f5`.

At the #270 review, the old lock had 50 third-party releases. Adding the
[PyPA pip-audit](https://github.com/pypa/pip-audit) CLI (Apache-2.0) and
its dependencies brought the export to 71 releases and 1,234 hashes.
It provides the maintained requirements parser used by Deploy, with
no addition to the provider wheel. Review its dependency closure with
`uv tree --locked --only-group audit` when refreshing the lock.

On Linux with CPython 3.12.14, a one-time comparison using
`pip-audit --strict --require-hashes --disable-pip` and the PyPI service
reported no known vulnerabilities in 69 releases. Markers skipped
`colorama` and `pyyaml-ft`. uv checked all 71 releases, including both
conditional pins, and reported no vulnerabilities or adverse project
statuses. Keep uv for that broader scope. The pip-audit dry run's
generic success text is suppressed to avoid presenting a parser check
as advisory evidence.
