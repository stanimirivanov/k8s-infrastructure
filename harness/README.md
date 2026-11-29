# Repository checks

Run these commands from the checkout root with Python 3.12 or newer. The
entry point and both checks use the standard library.

```sh
python -m harness list
python -m harness explain repository-policy
python -m harness lint
python -m harness check markdown-links
python -m harness check repository-policy
GITHUB_EVENT_PATH=/absolute/path/to/event.json python -m harness check repository-policy --pr-event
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

See the [harness changelog](CHANGELOG.md) for changes to guides and checks.
