# Optional mutation testing

## TL;DR

- Run this check explicitly for Kubernetes object rules and Job evidence,
  plus registered destroy and receipt safeguards.
  It is independent of bootstrap, preview, PR checks and normal verification.
- Require a complete, nonempty run with at least 90% killed. See the
  [measured survivors and earlier trial](../evaluations/mutation.md).
- Keep generated code in pytest's private temporary directory. Never run
  `mutmut apply` on the checkout.

## Local replay

From the repository root on Linux with Python 3.12 and uv 0.12.5, stage
the locked mutation group once with registry access. Then run the second
command offline. Neither command installs the project or updates its
development environment.

```sh operation
uv run --isolated --locked --only-group mutation python -I -m mutmut --version
uv run --isolated --locked --offline --only-group mutation python -B -m pytest -o addopts= -p no:cacheprovider -q -s harness/tests/mutation.py
```

For the generated mutations, the [pytest replay](../../harness/tests/mutation.py) stages the source,
project configuration and only the [public API cases](../../harness/mutation_cases.py)
under the temporary project’s `tests/` directory. It clears inherited
credentials and plugin settings for Mutmut, disables pytest sockets and
uses a private home. The explicit pytest options avoid loading the
checkout's discovery plugin in that temporary project. No cluster, external
program fixtures or integration suite are needed. Mutmut runs with
`--max-children 2` and a 90-second deadline. Each report command also
has a 90-second deadline.

The [selection](../../pyproject.toml) mutates every generated case in
`k8s_infrastructure_provider/_objects.py` and
`k8s_infrastructure_qualification/_jobs.py` through the public package
exports. It excludes other modules, adapters, launchers and live operations.
There are no equivalent-mutant waivers or coverage filters. The denominator
is Mutmut's full `total` across both files. Survivors, unmatched tests and
skips all count against the score. Timeouts, suspicious outcomes, crashes,
interruptions, incomplete counts and empty selections fail regardless of
score. The check compares integer counts before rounding.

## Registered refusal checks

The same optional command runs six explicit guard changes separately from
the generated score. Every one must be detected. The
[public refusal tests](../../tests/test_registered_refusals.py) also run
unchanged in the ordinary offline unit suite. Only the explicit replay
copies the provider and tests to fresh temporary directories and changes
one unique expression per case. It runs each selected test twice in
isolated Python processes with sockets disabled and a 30-second limit each.
The original must pass. The change must produce the named test's missing
or wrong refusal. A skip, setup failure or missing mutation site fails the
replay. Review changed sites against the public contract before updating them.

The synthetic registration has no usable revision or daemon. The invalid
revision stops even a bypassed plan check before external discovery.
Keep temporary fixtures and both package coverage gates independent of
the mutation score.

## Investigate a failure

For a registered failure, inspect the named test and guard in the pytest failure.
For a generated failure, read the printed replay directory and mutant names. While that directory
is retained, inspect `mutants/mutmut-cicd-stats.json` there. For a diff,
run `uv run --isolated --locked --offline --only-group mutation mutmut show NAME`
from that directory, replacing `NAME` with a reported identifier. Improve
the public cases and repeat the original offline command in a fresh
directory. Restage the tools if the cache is missing. A failed baseline
or unavailable report provides no passing score.
