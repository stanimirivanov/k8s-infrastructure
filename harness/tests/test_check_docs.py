from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from harness.check_docs import (
    ShellFence,
    ShellFenceRole,
    heading_anchors,
    shell_fences,
    validate_links,
    visible_lines,
)


class DocumentationLinkTests(TestCase):
    def test_accepts_existing_local_anchor_and_external_links(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            docs = root / "docs"
            docs.mkdir()
            (root / "README.md").write_text(
                "# Local\n[guide](docs/guide.md#usage) [site](https://example.com) "
                "[section](#local)\n",
                encoding="utf-8",
            )
            (docs / "guide.md").write_text("# Guide\n## Usage\n", encoding="utf-8")

            self.assertEqual(validate_links(root), [])

    def test_reports_missing_local_target(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text("[missing](docs/missing.md)\n", encoding="utf-8")

            self.assertEqual(
                validate_links(root),
                ["README.md: missing link target 'docs/missing.md'"],
            )

    def test_rejects_link_escaping_repository(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text("[outside](../outside.md)\n", encoding="utf-8")

            self.assertEqual(
                validate_links(root),
                ["README.md: link escapes repository '../outside.md'"],
            )

    def test_reference_link_checks_heading_and_ignores_fenced_examples(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "# Guide\n[details][target]\n\n[target]: <README.md#missing>\n"
                "```md\n[example](missing.md)\n```\n",
                encoding="utf-8",
            )

            self.assertEqual(
                validate_links(root),
                ["README.md: missing heading anchor 'README.md#missing'"],
            )

    def test_duplicate_heading_anchor_is_valid(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "# Guide\n## Repeat\n## Repeat\n[second](#repeat-1)\n",
                encoding="utf-8",
            )

            self.assertEqual(validate_links(root), [])

    def test_parser_handles_multiline_links_with_balanced_destinations(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "guide(v2).md").write_text("# Usage\n", encoding="utf-8")
            (root / "README.md").write_text(
                '[balanced [label]](guide(v2).md#usage "Guide title")\n'
                "[reference][guide]\n\n"
                "[guide]:\n  <guide(v2).md#usage>\n\n"
                "[missing](guide(v2).md#missing)\n",
                encoding="utf-8",
            )

            self.assertEqual(
                validate_links(root),
                ["README.md: missing heading anchor 'guide(v2).md#missing'"],
            )

    def test_only_checks_prose_and_preserves_reference_diagnostics(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "README.md").write_text(
                "# Start\n"
                "`[inline](inline.md)` [real](#start)\n\n"
                "   ````markdown\n"
                "   ```\n"
                "   [outer fence](ignored.md)\n"
                "   ````\n\n"
                "    [indented code](ignored.md)\n\n"
                "![image](ignored.png)\n\n"
                "[ref][target] [target] [ref][]\n\n"
                "[target]: missing.md\n[ref]: #absent\n",
                encoding="utf-8",
            )

            self.assertEqual(
                validate_links(root),
                [
                    "README.md: missing link target 'missing.md'",
                    "README.md: missing heading anchor '#absent'",
                ],
            )

    def test_checks_parsed_targets_against_offline_link_policy(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary) / "repo"
            root.mkdir()
            outside = root.parent / "outside.md"
            outside.write_text("# Outside\n", encoding="utf-8")
            (root / "alias.md").symlink_to(outside)
            (root / "README.md").write_text(
                "[web](https://example.invalid/path) <mailto:person@example.invalid>\n"
                "[absolute](/outside.md) [share](//host/path)\n"
                "[traversal](%2e%2e/outside.md) [symlink](alias.md)\n"
                "[unsupported](file:///outside.md)\n",
                encoding="utf-8",
            )

            self.assertEqual(
                validate_links(root),
                [
                    "README.md: unsupported link '/outside.md'",
                    "README.md: unsupported link '//host/path'",
                    "README.md: link escapes repository '%2e%2e/outside.md'",
                    "README.md: link escapes repository 'alias.md'",
                    "README.md: unsupported link 'file:///outside.md'",
                ],
            )

    def test_headings_use_parsed_inline_text_and_setext_headings(self) -> None:
        self.assertEqual(
            heading_anchors(
                "# Read [the guide](guide.md) &amp; `CLI`\n"
                "# Read the guide & CLI\n"
                "Useful Setext\n-------------\n\n"
                "   ~~~ markdown\n# Hidden\n   ~~~\n"
            ),
            {"read-the-guide-cli", "read-the-guide-cli-1", "useful-setext"},
        )

    def test_visible_lines_keep_source_offsets_and_respect_fence_length(self) -> None:
        text = "start\n  ~~~~sh\n  ~~~\n  echo hidden\n  ~~~~\nend\n"

        self.assertEqual(visible_lines(text), ["start", "", "", "", "", "end"])

    def test_shell_fences_supply_inventory_content_roles_and_source_lines(self) -> None:
        text = (
            "Prose\n\n"
            "> ```bash\n> echo active\n> ```\n\n"
            "   ~~~ sh example\n   echo example\n   ~~~\n\n"
            "```shell archived\necho archived\n```\n\n"
            "```markdown\nignored\n```\n"
        )

        self.assertEqual(
            shell_fences(text, default_role=ShellFenceRole.OPERATION),
            [
                ShellFence("bash", ShellFenceRole.OPERATION, 3, 5, "echo active\n"),
                ShellFence("sh", ShellFenceRole.EXAMPLE, 7, 9, "echo example\n"),
                ShellFence("shell", ShellFenceRole.ARCHIVED, 11, 13, "echo archived\n"),
            ],
        )
