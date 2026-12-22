# Installed CLI comparison

## TL;DR

Keep argparse. On 2026-12-22 the owner declined rollout after the Typer pilot.
The new command list was easier to scan, but the pilot added 71 lines of CLI
implementation, made some errors less useful and roughly doubled the median
offline rehearsal time. It removed no installation or operator step.

## Scope and method

The [baseline](https://github.com/stanimirivanov/k8s-infrastructure/tree/a3c22ec7dc75de400a79d6f11683523d12173823)
has the same tree as the initial inventory at `3b3dc1d`. The unmerged experiment
converted only the [installed CLI](../../src/k8s_infrastructure_provider/cli/_command.py)
and its shared [rehearsal helper](../../src/k8s_infrastructure_provider/cli/_rehearsal.py).
The other edits were the dependency declaration, lock and three test files.
The pilot was reversed, including its test changes. All 71 original CLI
characterizations passed after restoring the old lock. These are historical
measurements. The experimental implementation is absent from this tree.

The comparison used Python 3.12.14, uv 0.12.5 and
[Typer 0.29.3](https://pypi.org/project/typer/0.29.3/) under the
[dependency policy](../development/dependency-policy.md). Newer releases at
review time missed the 14-day cutoff. Completion, pretty exceptions, local
values and rich markup were disabled. No direct Click dependency was added.
The [checkout adapter](../../scripts/providers/local_kind/iac_pilot/cli.py)
kept its argparse Namespace contract. The first attempt broke PyYAML-only
callers by importing Typer eagerly. Deferring the import restored them.

## Results

| Measure | argparse | Typer pilot |
| --- | ---: | ---: |
| Locked distributions including the project | 55 | 62 |
| Lock bytes | 318,096 | 355,614 |
| Linux runtime dependencies | 1 | 13 |
| Installed bytes excluding project and bytecode | 2,903,798 | 17,224,698 |
| No arguments, median / p95 in ms | 91.05 / 99.68 | 106.55 / 117.79 |
| Offline preview observe, median / p95 in ms | 97.30 / 98.10 | 202.05 / 204.20 |

Both editable runtime-only environments used locked dependencies. The seven
new lock entries were Typer, annotated-doc, annotated-types, Pydantic,
pydantic-core, Shellingham and typing-inspection. Five already locked tools
also became runtime requirements. The pilot introduced a compiled extension.

For each invocation, alternate the two console scripts on one CPU from a
private temporary directory with a temporary home, no tools on PATH, closed
input and captured output. Discard one warmup each. Time 31 fresh processes
per build with warm filesystem caches and take the median and 30th sorted
sample. A concurrent run gave noisier preview medians of 219 and 466 ms.
These observations set no performance threshold. No live installation,
cluster or reader study was part of the trial.

## Compatibility and misses

- Discovery still returned zero. The pilot grouped nine commands under
  Commands. All nine frozen child-help assertions failed on capitalized
  Usage. The other 62 characterization cases passed. A separate check
  found every expected argument or choice. Help incorrectly suggested
  variable arity for fixed registered routes.
- Offline preview, retained retirement refusal and disposable JSON matched
  byte for byte. All 28 tested provider option positions preserved the
  seven mocked Bash argument vectors. Bare negative positional strings
  previously forwarded now needed an option separator.
- Some usage errors became generic. Matching the original option-value
  rules required additional validation. See the [input review](python-library-review.md).
- The pilot changed seven files (+453/−117), including +184/−113 in the
  CLI. Repository verification and validation passed with 738 unit and
  865 integration tests, 111 conditional skips, both installation checks,
  216 strictly typed files and 47 import contracts. The 141-second unit
  run exceeded the 60-second advisory. The lock audit reported no known
  vulnerabilities in 61 packages. It did not independently verify vendored code.

Revisit only with evidence of a concrete user task simplified by a framework
or a material reduction in dispatch and dependency cost. Repeat the refusal,
plain-output, archive and forwarding checks before considering adoption.
