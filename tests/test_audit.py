import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from markdown_link_audit.audit import _anchors, _destinations, audit, main  # noqa: E402


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def put(self, relative, text=""):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid_relative_links_and_assets(self):
        self.put("index.md", "[guide](guide.md) ![image](img/pic.svg)\n")
        self.put("guide.md", "# Guide\n")
        self.put("img/pic.svg", "<svg/>")
        issues, checked = audit(self.root)
        self.assertEqual([], issues)
        self.assertEqual(2, checked)

    def test_reports_missing_target_with_source_line(self):
        self.put("index.md", "# Home\n\n[missing](nope.md)\n")
        issues, _ = audit(self.root)
        self.assertEqual(1, len(issues))
        self.assertEqual(("index.md", 3, "target does not exist"),
                         (issues[0].source.relative_to(self.root).as_posix(), issues[0].line, issues[0].reason))

    def test_heading_anchors_duplicates_and_explicit_ids(self):
        self.put("index.md", "[ok](guide.md#hello-world-1) [html](guide.md#custom) [bad](guide.md#missing)\n")
        self.put("guide.md", "# Hello, World!\n# Hello, World!\n<div id=\"custom\">x</div>\n")
        issues, _ = audit(self.root)
        self.assertEqual(1, len(issues))
        self.assertEqual("anchor #missing not found", issues[0].reason)
        self.assertIn("hello-world-1", _anchors("# Hello, World!\n# Hello, World!\n"))

    def test_fragment_only_self_link_and_encoded_path_fragment(self):
        self.put("space here.md", "# Hello World\n[up](#hello-world)\n")
        self.put("index.md", "[doc](space%20here.md#hello-world)\n")
        self.assertEqual([], audit(self.root)[0])

    def test_code_and_html_comments_are_ignored_but_line_count_is_preserved(self):
        self.put("index.md", "`[fake](no.md)`\n\n<!-- [hidden](no.md) -->\n[real](no.md)\n")
        issues, _ = audit(self.root)
        self.assertEqual(1, len(issues))
        self.assertEqual(4, issues[0].line)

    def test_fenced_code_ignored(self):
        self.put("index.md", "```md\n[no](bad.md)\n````\n[yes](bad.md)\n")
        issues, _ = audit(self.root)
        self.assertEqual([4], [issue.line for issue in issues])

    def test_unquoted_html_anchor_is_supported(self):
        self.put("index.md", "[target](page.md#chapter)\n")
        self.put("page.md", "<section id=chapter>Text</section>\n")
        self.assertEqual([], audit(self.root)[0])

    def test_angle_destination_and_parenthesized_filename(self):
        self.put("index.md", "[a](<folder/my file.md>) [b](folder/file(one).md)\n")
        self.put("folder/my file.md", "")
        self.put("folder/file(one).md", "")
        self.assertEqual([], audit(self.root)[0])

    def test_query_is_ignored_for_existence(self):
        self.put("index.md", "[asset](file.txt?raw=1#ignored)\n")
        self.put("file.txt", "x")
        self.assertEqual([], audit(self.root)[0])

    def test_path_traversal_is_rejected(self):
        outside = self.root.parent / (self.root.name + "-outside.md")
        outside.write_text("# Outside", encoding="utf-8")
        try:
            self.put("index.md", f"[escape](../{outside.name})\n")
            issues, _ = audit(self.root)
            self.assertEqual("path escapes documentation root", issues[0].reason)
        finally:
            outside.unlink(missing_ok=True)

    def test_symlink_escape_is_rejected(self):
        outside = self.root.parent / (self.root.name + "-secret.txt")
        outside.write_text("not secret", encoding="utf-8")
        try:
            (self.root / "leak.txt").symlink_to(outside)
            self.put("index.md", "[leak](leak.txt)\n")
            self.assertEqual("path escapes documentation root", audit(self.root)[0][0].reason)
        finally:
            outside.unlink(missing_ok=True)

    def test_absolute_and_windows_paths_are_rejected(self):
        self.put("index.md", "[abs](/etc/passwd) [drive](C:/temp/file) [back](..\\outside)\n")
        issues, _ = audit(self.root)
        self.assertEqual(3, len(issues))
        self.assertTrue(all("not allowed" in issue.reason for issue in issues))

    def test_external_and_protocol_relative_urls_are_skipped(self):
        self.put("index.md", "[web](https://example.invalid/x) [mail](mailto:a@example.invalid) [cdn](//cdn.example/x)\n")
        self.assertEqual([], audit(self.root)[0])

    def test_destination_scanner_balances_parentheses_and_tracks_offset(self):
        text = "line one\n[x](a(b).md)\n"
        got = list(_destinations(text))
        self.assertEqual(1, len(got))
        self.assertEqual("a(b).md", got[0][1])
        self.assertEqual(2, text.count("\n", 0, got[0][0]) + 1)

    def test_cli_exit_codes(self):
        self.put("index.md", "[bad](missing.md)\n")
        self.assertEqual(1, main([str(self.root)]))
        with tempfile.TemporaryDirectory() as elsewhere:
            self.assertEqual(2, main([str(Path(elsewhere) / "absent")]))

    def test_command_module_runs_from_project(self):
        self.put("index.md", "[ok](guide.md)\n")
        self.put("guide.md", "# Guide\n")
        env = dict(os.environ, PYTHONPATH=str(PROJECT))
        result = subprocess.run(
            [sys.executable, "-m", "markdown_link_audit", str(self.root)],
            cwd=PROJECT, env=env, text=True, capture_output=True, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("checked 2 Markdown file(s)", result.stdout)


if __name__ == "__main__":
    unittest.main()
