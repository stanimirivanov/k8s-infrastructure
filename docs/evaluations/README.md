# Evaluation index

## TL;DR

- Use the [development map](../development/README.md) for active checks. Dates identify recorded observations, not validity periods.
- Keep the measured scope, revision, misses and limitations when withdrawing a recommendation. Append the reason and point to the successor.
- Only a durable architecture decision belongs in the [ADR index](../decisions/README.md).

| Evidence | Scope and current use |
| --- | --- |
| [Kubernetes candidates](kubernetes-candidates.md) | Offline patch and successor comparison. Both held for storage and runtime review. |
| [Coverage profiles and timing](coverage.md) | Historical provider-only numbers cannot satisfy the [two-package gate](../development/testing.md#offline-package-gate). |
| [Mutation comparisons](mutation.md) | Generated score, registered refusal checks and earlier trials. |
| [Staged secrets comparison](staged-secrets.md) | Neither scanner qualified. Preserve the [original Git-mode failure](secrets.md) and review staged changes locally. |
| [Model review](model-review.md) | Retired, unqualified. No inference check remains. |
| [Consumer pins](consumer-pins.md) | Original archive and preview observations. No consumer adoption claim. |
| [Dependabot uv compatibility](dependabot-uv.md) | Hosted proposals unqualified. Local locked update comparison and recheck criteria. |
| [Dependency alternatives](dependencies.md) | Quantity, readiness, transport and audit trade-offs. |
| [Installed CLI comparison](typer.md) | Keep argparse after the measured Typer pilot. |
| [Python library review](python-library-review.md) | Offline findings, compatibility costs and ranked alternatives. No implementation approval. |
| [Registered plans](registered-plans.md) | Negative checks for private OpenTofu formats. |
| [Checkout migration](scripts-refactor.md) | Superseded Q1–Q21 decisions, caller evidence and original counts. |
