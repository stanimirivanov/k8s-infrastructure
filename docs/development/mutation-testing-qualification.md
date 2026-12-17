# Optional mutation testing

## TL;DR

- Run this check explicitly for Kubernetes object rules and Job evidence.
  It is independent of bootstrap, preview, PR checks and normal verification.
- Require a complete, nonempty run with at least 90% killed. The sample
  killed 204 of 216 mutants in 4.65 seconds with two workers.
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

The [pytest replay](../../harness/tests/mutation.py) stages the source,
project configuration and only the [public API cases](../../harness/mutation_cases.py)
as `tests/mutation_cases.py` in a fresh directory. It clears inherited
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

## Investigate a failure

Read the printed replay directory and mutant names. While that directory
is retained, inspect `mutants/mutmut-cicd-stats.json` there. For a diff,
run `uv run --isolated --locked --offline --only-group mutation mutmut show NAME`
from that directory, replacing `NAME` with a reported identifier. Improve
the public cases and repeat the original offline command in a fresh
directory. Restage the tools if the cache is missing. A failed baseline
or unavailable report provides no passing score.

## Qualification for #269

On Linux AMD64, Python 3.12.14 and Mutmut 3.10.0, a weak fixture killed
61 of 216, with 121 survivors and 34 untested. The score check rejected
that report and a zero-total report. Adding identity, defaults, nested
containment, malformed observation and failure-precedence cases killed
204 of 216 (94.44%). The remaining 12 survivors changed message formatting,
casts or strict zip after a length check. None were untested or failed.
The offline pytest run took 4.65 seconds. Sampling worker process titles
every 50 ms observed a peak of two. This qualifies only the two selected
modules.

## Historical #122 trial

The following inputs and results apply only to the earlier revision.
The original experiment detected 158 of 248 executed mutants and identified
a missing assertion in Markdown tests.

## Inputs

The trial used Linux AMD64, Python 3.12.14, uv 0.12.5, Mutmut 3.8.0 and
pytest 9.0.3. The source and existing tests came from
[revision 8b76bb1](https://github.com/stanimirivanov/k8s-infrastructure/commit/8b76bb17f42d77cecedcf349037f4273d92b3941).
The [Mutmut wheel](https://pypi.org/project/mutmut/3.8.0/#files) SHA-256
was `4c0abcef6b8d1116f2adfaad19df12e1c621e4a402d4367ef15bf8cba497b91d`.
The experiment installed dependencies from the public PyPI index in a
separate virtual environment with hash validation enabled.

Use the following inputs to resolve the same tool environment with
`uv pip compile --generate-hashes` and install it with
`uv pip sync --require-hashes`. Record the resolved hashes when replaying.

```text
click==8.5.1
coverage==7.18.0
iniconfig==2.3.1
libcst==1.9.0
linkify-it-py==2.2.0
markdown-it-py==4.3.0
mdit-py-plugins==0.7.0
mdurl==0.1.2
mutmut==3.8.0
packaging==26.4
platformdirs==4.14.9
pluggy==1.7.0
pygments==2.21.0
pytest==9.0.3
pyyaml==6.0.4
rich==15.0.0
setproctitle==1.3.8
textual==8.2.8
typing-extensions==4.16.0
```

## Offline replay

Start each sample in a fresh private scratch directory so cached mutation
results and modified tests from earlier runs cannot affect it. Use the
trial virtual environment on `PATH` and set
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. Neither sample needs a cluster,
provider credential, or network request during test execution.

For Markdown, copy the unchanged `harness/__init__.py`,
`harness/check_docs.py`, `harness/tests/__init__.py` and
`harness/tests/test_check_docs.py` from the pinned revision. Put this
configuration in the scratch `pyproject.toml`.

```toml
[tool.mutmut]
source_paths = ["harness/"]
only_mutate = ["harness/check_docs.py"]
pytest_add_cli_args_test_selection = ["harness/tests/test_check_docs.py"]
```

```sh
python -m pytest -q harness/tests/test_check_docs.py
/usr/bin/time -f 'wall_seconds=%e' timeout --kill-after=5s 90s \
  mutmut run --max-children 2 \
  'harness.check_docs.x_heading_anchors*' 'harness.check_docs.x_validate_links*'
mutmut results --all true
```

For capacity policy, extract a fresh `git archive` of the pinned
revision. Put the locked repository environment's `site-packages` on
`PYTHONPATH` for provider dependencies used by the existing fixture.
Append this configuration to the scratch `pyproject.toml`.

```toml
[tool.mutmut]
source_paths = ["scripts/"]
only_mutate = ["scripts/node_capacity.py"]
pytest_add_cli_args = ["-k", "CapacityPolicyTests"]
pytest_add_cli_args_test_selection = ["tests/test_node_capacity.py"]
```

```sh
python -m pytest -q tests/test_node_capacity.py -k CapacityPolicyTests
/usr/bin/time -f 'wall_seconds=%e' timeout --kill-after=5s 90s \
  mutmut run --max-children 2 \
  'scripts.node_capacity.x_quantity*' 'scripts.node_capacity.x_envelope*'
mutmut results --all true
```

The [Mutmut selection guide](https://mutmut.readthedocs.io/en/latest/index.html#wildcards-for-testing-mutants)
describes globbing. In 3.8.0 the report exposes the exact mangled names,
including the `x_` prefix. Select functions after reviewing the changed
diff, then confirm which mutants actually ran in the results.

## Results

| Sample | Existing tests passed | Mutants killed | Survived | Skipped by scope | Local wall time |
|:--|--:|--:|--:|--:|--:|
| Markdown `heading_anchors` and `validate_links` | 5 | 74 | 22 | 53 | 3.06 s |
| Node `quantity` and `envelope` | 5 | 84 | 68 | 419 | 4.00 s |

Selected mutants returned a killed or survived result without a timeout,
test collection failure or incomplete classification. The Mutmut run
exited zero despite surviving mutants. A reviewer needs the statuses
from `mutmut results` alongside the exit code. Generation still visited
the other functions in each selected file.

The tool changed boolean defaults, numbers and string literals, replaced
assignment values, and changed loop flow. The node fixtures detected a
mutation that allowed zero by default. The Markdown fixtures missed a
`continue`-to-`break` change that suppressed later diagnostics after an
escaping link. `mutmut show harness.check_docs.x_validate_links__mutmut_31`
identified the change. In the scratch copy, adding one fixture with an
escaping link followed by a missing link passed on clean code and killed
that mutant when rerun by name.

The existing hosted validation for [PR #154](https://github.com/stanimirivanov/k8s-infrastructure/actions/runs/46314092972/job/141506868957)
took 62 seconds and the local mutation work took about seven seconds
across both samples. This comparison uses different machines and
excludes environment installation for the mutation tool.

## Original recommendation

Consider a separate advisory trial for changed functions with existing
offline tests. Start with at most two workers and a 90-second bound.
Record killed, survived, skipped, and incomplete outcomes separately. A
survivor may be equivalent, incidental to the supported contract, or a
genuine test gap. Subprocess-based checks, module-level changes and
cross-file effects need separate coverage. If a trial runs long or its
mutation scope cannot be determined, stop the trial and use the existing
[PR quality checks](harness.md#pr-quality-verification). A blocking score
needs hosted runtime data and reviewed classifications across more changes.
