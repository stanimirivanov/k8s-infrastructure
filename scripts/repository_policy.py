"""Compatibility entry point for the harness repository policy check."""

from harness.repository_policy import (
    ADR_HEADING,
    ADR_NAME,
    ISSUE_HEADINGS,
    METADATA,
    PR_HEADINGS,
    ROOT,
    check_adrs,
    check_documentation,
    check_pr_event,
    check_repository,
    check_templates,
    main,
    markdown_files,
    validate_links,
    visible_lines,
)

__all__ = [
    "ADR_HEADING",
    "ADR_NAME",
    "ISSUE_HEADINGS",
    "METADATA",
    "PR_HEADINGS",
    "ROOT",
    "check_adrs",
    "check_documentation",
    "check_pr_event",
    "check_repository",
    "check_templates",
    "main",
    "markdown_files",
    "validate_links",
    "visible_lines",
]

if __name__ == "__main__":
    raise SystemExit(main())
