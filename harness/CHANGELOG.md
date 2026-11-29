# Harness changelog

## First release

- Added manifest discovery and lint, with guide and remediation references
  for the Markdown link and repository policy checks.
- Moved both checks and their tests into the harness.
- Preserved the legacy Python entry points and existing CI commands. Aggregate
  test discovery includes the harness suite, and native provider discovery
  can run in an archive with the harness removed.
- Clarified which harness commands validate the legacy adapter declarations.
- Documented the Python contracts and added a Markdown heading doctest to
  the existing unittest suite.
