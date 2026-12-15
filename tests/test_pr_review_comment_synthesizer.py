"""Unit tests for pr_review_comment_synthesizer."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from pr_review_comment_synthesizer import (
    PrSynthesisError,
    ReviewFinding,
    index_unified_diff_positions,
    synthesize_pr_comments,
)
from pr_review_comment_synthesizer.cli import main


SAMPLE_DIFF = """--- a/app.py
+++ b/app.py
@@ -4,3 +4,5 @@ def calc(x):
     y = x + 1
+    eval(y)
+    z = y * 2
     return z
"""


class TestPrReviewCommentSynthesizer(unittest.TestCase):
    def test_dedupes_merges_and_anchors_to_hunk_position(self) -> None:
        positions = index_unified_diff_positions(SAMPLE_DIFF)
        self.assertIn(("app.py", 6), positions)
        self.assertEqual(positions[("app.py", 6)].line_kind, "added")

        findings = [
            ReviewFinding("bandit", "B307", "high", "app.py", 6, "Use of eval detected"),
            ReviewFinding("ai-sec", "SEC-01", "critical", "app.py", 6, "Dynamic eval execution detected"),
            ReviewFinding("ruff", "F401", "low", "app.py", 7, "Unused variable z"),
            ReviewFinding("mypy", "E10", "medium", "app.py", 99, "Out of diff finding"),
        ]
        rep = synthesize_pr_comments(SAMPLE_DIFF, findings, max_comments=1)
        self.assertEqual(rep.raw_findings_count, 4)
        self.assertEqual(rep.deduped_count, 2)
        self.assertEqual(len(rep.suppressed_out_of_diff), 1)
        self.assertEqual(len(rep.overflow_findings), 1)
        self.assertEqual(len(rep.anchored_comments), 1)
        top = rep.anchored_comments[0]
        self.assertEqual(top.sources, ("ai-sec", "bandit"))
        self.assertEqual(top.diff_position, positions[("app.py", 6)].diff_position)

    def test_invalid_inputs_raise(self) -> None:
        with self.assertRaises(PrSynthesisError):
            ReviewFinding("ruff", "E1", "blocker", "a.py", 1, "bad sev")
        with self.assertRaises(PrSynthesisError):
            synthesize_pr_comments("", [])
        with self.assertRaises(PrSynthesisError):
            synthesize_pr_comments(SAMPLE_DIFF, [], max_comments=0)

    def test_cli_demo_and_error(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--demo"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["report"]["suppressed_out_of_diff_count"], 1)
        self.assertEqual(len(data["report"]["anchored_comments"]), 1)

        err = io.StringIO()
        with redirect_stderr(err):
            fail_code = main(["--demo", "--max-comments", "0"])
        self.assertEqual(fail_code, 1)


if __name__ == "__main__":
    unittest.main()
