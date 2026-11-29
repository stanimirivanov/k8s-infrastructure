# Repository checks

Run these commands from the checkout root with Python 3.12 or newer. Discovery,
manifest lint, Markdown links, and repository policy use the standard library.

```sh
python -m harness list
python -m harness explain repository-policy
python -m harness lint
python -m harness check markdown-links
python -m harness check repository-policy
GITHUB_EVENT_PATH=/absolute/path/to/event.json python -m harness check repository-policy --pr-event
uv run --locked --offline python -m harness check script-sprawl
uv run --locked --offline python -m harness stage edit
uv run --locked --offline python -m harness stage commit
```

Use `list` and `explain` to read check stages, prerequisites, guides, and
remediation. Run checks individually by ID. `check` validates the required
legacy adapter declarations before dispatch. `lint` validates those
declarations and verifies that the guide and remediation references resolve.

The [engineering harness guide](../docs/development/harness.md) describes the
full verification suite and its native prerequisites. `make test` runs the
provider and harness suites. Run `python -m unittest discover -s tests -v`
from the checkout root when verifying the provider alone, including in a
source archive with the harness removed.

The legacy `python -m scripts.check_docs` and
`python -m scripts.repository_policy` commands remain available.
Run `python /absolute/path/to/scripts/check_docs.py` to check the repository
containing the script from any working directory.

## Repair Markdown links

Use the path in the diagnostic to find the link. Repair its destination
relative to the document, or match its fragment to the destination heading.
Keep local destinations within the checkout. Rerun
`python -m harness check markdown-links`.

## Repair repository policy violations

Address the reported path and rule. Restore missing guidance, template
sections, or ADR index entries as needed. For an event failure, set
`GITHUB_EVENT_PATH` to the local GitHub event file and ensure the human pull
request body places a closing issue reference in visible prose. Rerun the
original check, including `--pr-event` when verifying PR metadata.

## Repair script-sprawl violations

Use the reported path and entry name to review the executable surface. Register
each approved entry individually in `harness/manifest.toml`. Python commands
using `__main__.py`, a `__main__` guard, a Python shebang, or a top-level dispatch
such as `raise SystemExit(main())` go in `inventory.python`. Also use
`inventory.executable` for files with executable mode in the index or working
tree. Register named Make rules and Just recipes and aliases by file and name.
The two legacy Python adapters are already registered in `compatibility`.

Register each workflow step by file, job, and step ID or name. For an unnamed
step the inventory uses the action name or first command line. Register a new
verification step as `harness` and use a single `python -m harness` invocation.
Exact legacy verification steps retain their approved fingerprints until their
hosted migration. The [PR metadata rollback](../docs/development/harness.md#check-contracts)
allows restoring `python -m scripts.repository_policy --pr-event` in the
`Validate pull request event` step together with its original inventory entry
and exact approved fingerprint
`53ca35903ca04e8ace236a2419435961a61f70b9d3dc97f98fe550b4e14a1223`.
For an approved workflow change, review the step and update its `command` and
`sha256` using the first command line in the workflow and the fingerprint
reported by the check.
The fingerprint binds the command or action and its step inputs, including
multiline shell.
The hosted kind rehearsal steps are registered individually as operational.

## Repair manual stage failures

Follow the named check's remediation and native output. Ruff and unittest
preserve their native exit statuses. A stage returns the highest status among
its blocking checks. An `incomplete` diagnostic means required evidence was
unavailable or timed out and contributes status `2`. Use `make bootstrap` to
stage the locked Python environment and rerun the stage with Git available.
Once bootstrapped, the stages run without downloading tools or reaching a cluster.

## Repair provider independence failures

Run the provider-independence check from a Git checkout with the locked Python
dependencies and Helm v4.1.4 staged. It checks the committed source archive, so
commit the changes you intend to verify first. Keep all committed provider and
test Python files in the archive, and move imports of the harness and its
compatibility adapters out of provider operations and provider tests. Use the
reported digest and unittest diagnostics to reproduce archive failures. See the
[provider independence guide](../docs/development/harness.md#provider-independence)
for the optional dedicated test fixtures.

See the [harness changelog](CHANGELOG.md) for changes to guides and checks.
