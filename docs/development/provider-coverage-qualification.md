# Provider Python coverage qualification

## TL;DR

- Run `make test` after `make bootstrap`. The same check runs in
  `make verify` and the PR quality job.
- Each maintained package needs 90% executed statements and 90% covered
  branch exits. The gate uses integer counts for each ratio.
- The [historical measurement](#historical-measurement-boundary) for
  #121 covered a different source tree and remains advisory.

## Offline package gate

Run `uv run --locked --offline --no-sync python -m pytest -q -m "not integration" --disable-socket`
for unit tests, Hypothesis properties and doctests, or
`uv run --locked --offline --no-sync python -m pytest -q -rs -m integration`
for local programs and loopback fixtures. The latter requires the
[verification tools](harness.md#pr-quality-verification).
Neither selection alone qualifies coverage. Keep network asset checks,
pinned Just and Argo overlay qualifications and live operations separate.

Use `@pytest.mark.integration` for new local process or loopback cases.
The [suite plugin](../../harness/tests/suite.py) marks mixed legacy
modules together so native unittest discovery still works. Other cases
run with sockets disabled. The socket guard applies to the pytest process.
External commands need their own offline fixture boundaries.

`make test` erases old coverage data, measures the two selections with
distinct contexts and combines Python child data. The
[gate](../../harness/coverage_gate.py) compares the JSON inventory to all
Python files under `src/k8s_infrastructure_provider` and
`src/k8s_infrastructure_qualification`. It requires measured branches,
both contexts and a child executing the public Job assertion. No lines
are excluded. Inspect `.local/coverage/report.json` for missing lines and
branch exits. Children that clear their environment or skip interpreter
startup can still escape measurement. The install gate checks editable
and wheel behavior separately. The archive gate uses native discovery.

## Unit timing and independence

`make test` runs each selection once. The unit line reports elapsed time from
pytest configuration through session finish, including collection. The
60-second reference is advisory. A slow pass stays green. A failure stops
Make before integration, with no retry. The full PR timeout still applies.

For a separate observation run
`uv run --locked --offline --no-sync python -m pytest -q -rs --disable-socket --unit-feedback -m "not integration"`.
Repeat explicitly in a fresh process. Add `--unit-order-seed=395` to shuffle
the selected cases with a local random generator. This changes only order,
leaving test data generation alone. Reuse the same seed and selection to
reproduce the order. Append a single pytest node ID to investigate in
isolation. Keep the original failure output before any follow-up.

[Unit feedback](../../harness/tests/feedback.py) appends one run to
`.local/unit-feedback/history.sqlite3`. The `runs` table records order seed,
seconds, exit code, completeness and comparison context. Join `results.run`
to `runs.id` for the node ID, outcome and phase. The first failing phase
wins, including a failed subtest or teardown. No captured logs, exception
text or environment dump enter this database. Use non-sensitive test IDs.
Keep the database local and preserve it with the original failure log when
investigating an inconsistent result.

Compare only complete runs with identical selected IDs, Git revision
(or archive), Python source and lock/configuration fingerprints, Python,
pytest, OS/kernel, architecture, coverage mode and explicit Hypothesis seed.
Keep other inputs such as data fixtures and local tools unchanged. The
summary reports cases with both passes and failures, the first failure run
and failures divided by executions. Skips are separate. A partial selection
or interrupted run cannot clear a previous failure. A clean pair of runs
does not establish that a test will always pass.

### Local observation for #395

On a Linux x86-64 laptop with an i7-12800H, 20 logical CPUs and about
30.5 GiB RAM, Python 3.12.14 and pytest 9.2.0 ran the 529 units without
coverage in 15.42 seconds in collection order and 17.05 seconds with seed
395. Both passed with no skips or inconsistent outcomes. Measure coverage
runs separately. Host load affects both measurements.

Against `da24bfa`, the full collection grew from 1,330 to 1,335 cases.
Four subprocess cases moved from unit to integration (registered bootstrap
and stalled kubectl). Five new integration cases exercise feedback.
The 529 unit and 806 integration IDs were disjoint and retained all prior
IDs, including all 1,067 native cases. Native discovery ran 956 passes and
111 skips with optional staged fixtures absent.

## Collection and baseline

At `dab845a`, native `python -m unittest harness.tests.suite` collected
827 cases including the registered doctest. With the default local tools
717 passed and 110 skipped (96 Just, 13 Linux UID and one staged Argo
case). Pytest retained every one of those case IDs and collected 40 new
cases for 867 total. Use `python -m pytest --collect-only -q` for the
inventory. Pytest lists unittest subtests separately from collected cases.
Keep the native count visible when changing discovery.

The initial coverage trial on the legacy cases reached 887/978 statements
and 272/338 branch exits with Coverage.py's default exclusions. It missed
the qualification package entirely. The gate now counts type-checking
lines too. Compare current results using the same two-package scope and
zero exclusions.

## Historical measurement boundary

The qualification uses provider discovery with
`python -m unittest discover -s tests -v`. The scope is the exact checkout's
`scripts/` tree, including nested capabilities and unexecuted modules. It omits the harness forwarding modules
`scripts/check_docs.py` and `scripts/repository_policy.py`. The resulting source
inventory has 80 files. Harness suites, harness code, and the test code itself
are outside the measurement.
[Issue #121](https://github.com/stanimirivanov/k8s-infrastructure/issues/121)
· [Approved test boundaries](https://github.com/stanimirivanov/k8s-infrastructure/issues/108)

Coverage.py records code run in the test runner and Python children that load
its startup hook, inherit its configuration, and write their data. Children
using another interpreter, stripping that configuration, bypassing startup,
or stopping before writing data fall outside collection. Code in temporary
provider checkouts or embedded strings also falls outside the source scope.
In the focused storage test, enabling subprocess collection raised
`minimal_delegation_storage_worker.py` from 64 to 77 covered statements and
from 16 to 20 covered branch exits. The test passed in both runs using the
original subprocess calls.
[Storage test](../../tests/test_minimal_delegation_storage.py)
· [Coverage.py process collection](https://coverage.readthedocs.io/en/7.17.5/subprocess.html)

## Results

The profiles used commit `13ecd196c4b552ee3129c4ffc3685567b7627bb9`,
Python 3.12.14, uv 0.12.5, and Coverage.py 7.17.5 with its C extension on
Linux x86-64. Execution had loopback access for the local TLS fixture.
Each trial wrote independent data. The percentages divide covered executable
statements and branch exits by their respective totals, using the JSON report.
Coverage.py's combined percentage uses both denominators and was 66.79%. Test
seconds are unittest's wall times for one run per profile on a shared host.

| Fixture profile | Passed / skipped | Statements reached | Branch exits reached | Test seconds |
|:--|--:|--:|--:|--:|
| Neither | 396 / 70 | 6,645 / 9,426 (70.50%) | 2,011 / 3,534 (56.90%) | 41.925 |
| Just only | 465 / 1 | 6,645 / 9,426 (70.50%) | 2,011 / 3,534 (56.90%) | 197.948 |
| Argo CD only | 397 / 69 | 6,645 / 9,426 (70.50%) | 2,011 / 3,534 (56.90%) | 68.916 |
| Both | 466 / 0 | 6,645 / 9,426 (70.50%) | 2,011 / 3,534 (56.90%) | 206.729 |

The Just fixture enabled 69 cases and the Argo CD overlay enabled one, all
of which were skipped in the plain run. Across all 80 files, the four
reports have identical sets of executed lines and branch exits. The Just
fixtures exercise shell commands, including the reviewed Git revisions. The
Argo CD fixture validates the pinned manifest and local `kubectl kustomize` output.
Those assertions add regression evidence outside the measured Python files.

A prospective PR gate would assert Python statement or branch reach in a
specific offline fixture profile on a pinned toolchain. Imports and mocked
calls contribute to the percentage. Operational assertions, shell recipes,
rendered Kubernetes manifests, and live provider behavior need their existing
evidence. The standalone configuration check and release asset gates also
run outside this discovery command. Before proposing a threshold, repeat
the selected profile on the intended runners and decide how to handle fixture
skips and instrumentation failures. To withdraw the qualification, remove this
record and its references.

## Reproduce

Prepare a scratch checkout at `13ecd196c4b552ee3129c4ffc3685567b7627bb9`
under an absolute private directory named by `trial`, at `$trial/baseline`.
Set `fixtures` to a private absolute directory with the reviewed inputs below.
Use Linux x86-64 with util-linux `unshare`, `ip`, Git, the repository's pinned
uv and Python, and Helm v4.1.4 available as `$fixtures/tools/helm`. Stage the
fixture files and bootstrap before disconnecting.

| Fixture path under `$fixtures` | Reviewed input |
|:--|:--|
| `tools/just` | Just 1.59.0 staged with `python3 -m harness hosted-stage just "$fixtures/tools"`. |
| `legacy/justfile` | From Git commit `86ddee734de4903136459f7c6369d3610c1f7242`. |
| `qualified` | Local Git checkout containing `4366ea8bafea40fb61ef585da5da012c54ef407e`. |
| `pre-extraction` | Local Git checkout containing `192d18d457fb898fdd47a5ac5463f90aadb89d4b`. |
| `tools/kubectl` | kubectl v1.35.0 staged with `python3 -m harness hosted-stage kubectl "$fixtures/tools"`. |
| `argocd-install.yaml` | `install.yaml` from `python3 -m harness hosted-stage baseline-argocd "$fixtures"`, renamed inside scratch. |

Follow the [dedicated kind workflow](../../.github/workflows/kind-plan.yml)
for the Git fixture revisions and the
[fixture stager](../../harness/hosted_fixtures.py) for asset checksums.
The qualified and pre-extraction fixtures need accessible local Git objects
for the tests' offline fetches. The staged release assets are immutable inputs.

Coverage.py is Apache-2.0 licensed. Stage the exact CPython 3.12 Linux x86-64
wheel and verify its SHA-256 before installation. The tool and reports live
beside the scratch checkout.
[Upstream license](https://github.com/coveragepy/coveragepy/blob/7.17.5/LICENSE.txt)
· [PyPI release](https://pypi.org/project/coverage/7.17.5/#files)

```bash
set -euo pipefail
umask 077
mkdir "$trial/home" "$trial/tmp"
export UV_PROJECT_ENVIRONMENT="$trial/env" UV_PYTHON=3.12.14 UV_PYTHON_DOWNLOADS=never
export UV_CACHE_DIR="$trial/uv-cache" TMPDIR="$trial/tmp"
cd "$trial/baseline"
make bootstrap
wheel=coverage-7.17.5-cp312-cp312-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl
curl -qfsSL --connect-timeout 5 --max-time 25 --max-filesize 2000000 \
    -o "$trial/$wheel" \
    "https://files.pythonhosted.org/packages/3c/a6/cb2e35022af7f3ffc37c0cdaae660e6468bf1e598f9e0c7810e15afe6dc9/$wheel"
printf '%s  %s\n' f3c892bf8861acd9e8fe18060672ad736d0ec983ad1f64c12eb0abd6cf17b02e \
    "$trial/$wheel" | sha256sum --check
uv pip install --offline --no-deps --python "$trial/env/bin/python" "$trial/$wheel"
"$trial/env/bin/python" -m coverage --version
```

Run from the scratch checkout with the same environment for each profile.
Enabling a fixture changes only its listed inputs. The network namespace
allows the TLS test to listen on loopback and keeps the run offline.

```bash
cat > "$trial/coveragerc" <<EOF_CONFIG
[run]
source = $trial/baseline/scripts
omit =
    $trial/baseline/scripts/check_docs.py
    $trial/baseline/scripts/repository_policy.py
branch = True
parallel = True
patch = subprocess

[report]
precision = 2
EOF_CONFIG
unshare --map-root-user --net env -i \
    HOME="$trial/home" PATH="$trial/env/bin:$fixtures/tools:/usr/bin:/bin" LC_ALL=C.UTF-8 \
    TMPDIR="$trial/tmp" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 \
    DOCKER_HOST="unix://$trial/no-docker.sock" KUBECONFIG="$trial/no-kubeconfig" \
    bash -s -- "$trial" "$fixtures" <<'EOF_RUN'
set -euo pipefail
trial=$1
fixtures=$2
ip link set lo up
cd "$trial/baseline"
export COVERAGE_RCFILE="$trial/coveragerc"
for case_name in plain staged just argo; do
    unset KIND_TEST_JUST KIND_TEST_LEGACY_JUSTFILE KIND_TEST_QUALIFIED_CHECKOUT
    unset KIND_TEST_PRE_EXTRACTION_CHECKOUT KIND_BASELINE_KUBECTL KIND_BASELINE_ARGO_INSTALL
    if [[ $case_name == just || $case_name == staged ]]; then
        export KIND_TEST_JUST="$fixtures/tools/just"
        export KIND_TEST_LEGACY_JUSTFILE="$fixtures/legacy/justfile"
        export KIND_TEST_QUALIFIED_CHECKOUT="$fixtures/qualified"
        export KIND_TEST_PRE_EXTRACTION_CHECKOUT="$fixtures/pre-extraction"
    fi
    if [[ $case_name == argo || $case_name == staged ]]; then
        export KIND_BASELINE_KUBECTL="$fixtures/tools/kubectl"
        export KIND_BASELINE_ARGO_INSTALL="$fixtures/argocd-install.yaml"
    fi
    mkdir "$trial/$case_name"
    export COVERAGE_FILE="$trial/$case_name/.coverage"
    timeout --kill-after=10s 10m python -m coverage run -m unittest discover -s tests -v \
        > "$trial/$case_name/tests.log" 2>&1
    python -m coverage combine --keep > "$trial/$case_name/combine.log"
    python -m coverage report > "$trial/$case_name/report.txt"
    python -m coverage json -o "$trial/$case_name/report.json"
done
EOF_RUN
```

For the subprocess control, select `-p test_minimal_delegation_storage.py -k
competing_writer` in the same unittest discovery command. Compare independent
reports with and without `patch = subprocess` in the configuration.
