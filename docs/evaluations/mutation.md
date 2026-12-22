# Mutation experiments

## TL;DR

- The [optional replay](../development/mutation-testing.md) enforces its score only when selected.
- The two-module result was recorded on 2026-12-17 in `7f23bc8`.
- The earlier function trial was recorded on 2026-11-30 in `3825dee`. Its recommendation applies only to that trial.

## Registered refusal evaluation for #408

On Linux with Python 3.12 and Mutmut 3.10.0, the
[offline replay](../development/mutation-testing.md#local-replay) against
provider code at `b05a2d5` took 9.34 seconds. All seven pytest cases passed.
There were no skips, untested mutations, crashes or timeouts.

- Mutmut killed 204/216 (94.44%). Inspection of all 12 surviving diffs
  found six Job message decorations that preserved the required diagnostic,
  three runtime-neutral casts and three changes to strict zip after equal
  lengths were established. None changed the selected decisions.
- The [registered replay](../../harness/tests/mutation.py) killed 6/6
  deliberate changes. These have a separate all-pass requirement so the
  larger generated set cannot conceal a missed refusal. A targeted change
  isolates one decision without mutating unrelated native operations.

In a weak trial, removing the exact filename comparison still passed
`test_wrong_plan` with only `pytest.raises(registered.Refusal)`. The invalid
revision caused a later refusal. The replay rejected the survivor (0/1
targeted, one failed pytest case, no skips, 5.81 seconds including the
unchanged 204/216 run). Requiring the saved-path diagnostic killed it.

The [registered launcher](../../clusters/local-kind/registered-kind/run.sh)
forwards destroy to the [provider](../../src/k8s_infrastructure_provider/registered/__init__.py).
The [regressions](../../tests/test_registered_refusals.py) follow these contracts
through that public package even if the launcher is retired.

| Legacy risk | Surviving contract | Change detected |
| --- | --- | --- |
| Adopt another owner's record | `destroy` checks the registered target | Omit target equality |
| Substitute a sibling plan | `destroy` requires the exact saved filename | Accept another filename |
| Infer or misrecord approval | `destroy` requires a named reviewer and canonical UTC | Accept whitespace or a non-padded month |
| Lose attempted-destroy evidence | `write_receipt` preserves prior bytes and links on refusal | Accept blank bytes or replace a shared file |

Branch inspection of the package report identified the parseable but
noncanonical UTC fallthrough in `registered/_plans.py`, now exercised.
The `registered/_files.py` read-time inode race and over-64-MiB refusal
remain outside these fixtures. The `registered/_registry.py` missing
registration and redirected environment paths are distinct from an owner
mismatch. This sample does not qualify checksum replay, live identity,
durability after a crash or successful retirement. The independent 90%
statement and branch gates apply to each package. Legacy scripts have no
percentage floor.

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

```sh archived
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

```sh archived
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
[PR quality checks](../development/harness.md#pr-quality-verification). A blocking score
needs hosted runtime data and reviewed classifications across more changes.
