"""CLI entrypoint for pr-review-comment-synthesizer."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import PrSynthesisError, ReviewFinding, synthesize_pr_comments


DEMO_DIFF = """--- a/src/auth.py
+++ b/src/auth.py
@@ -10,4 +10,6 @@ def verify_token(token: str) -> dict:
     if not token:
         raise ValueError("missing token")
+    import subprocess
+    subprocess.run("echo " + token, shell=True)
     return {"ok": True}
"""

DEMO_FINDINGS: List[Dict[str, Any]] = [
    {
        "source": "bandit",
        "rule_id": "B602",
        "severity": "high",
        "file_path": "src/auth.py",
        "line": 13,
        "message": "subprocess call with shell=True identified, security issue",
    },
    {
        "source": "ai-reviewer",
        "rule_id": "SEC-SHELL",
        "severity": "critical",
        "file_path": "src/auth.py",
        "line": 13,
        "message": "subprocess shell=True command injection security risk",
        "suggestion": "Pass argument list with shell=False.",
    },
    {
        "source": "ruff",
        "rule_id": "E501",
        "severity": "low",
        "file_path": "src/auth.py",
        "line": 2,
        "message": "Line too long outside diff",
    },
]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pr-review-comment-synthesizer",
        description="Deduplicate, rank, and anchor multi-reviewer findings onto unified diff hunk positions.",
    )
    parser.add_argument("--diff-file", default=None, help="Path to unified diff file")
    parser.add_argument("--findings-file", default=None, help="Path to JSON list of ReviewFinding objects")
    parser.add_argument("--max-comments", type=int, default=15, help="Max inline comments to emit")
    parser.add_argument("--demo", action="store_true", help="Run built-in PR review synthesis demo")
    args = parser.parse_args(argv)

    try:
        diff_text = Path(args.diff_file).read_text(encoding="utf-8") if args.diff_file else DEMO_DIFF
        raw_findings = (
            json.loads(Path(args.findings_file).read_text(encoding="utf-8"))
            if args.findings_file
            else DEMO_FINDINGS
        )
        findings = [ReviewFinding(**f) for f in raw_findings]
        report = synthesize_pr_comments(diff_text, findings, max_comments=args.max_comments)
        print(json.dumps({"status": "ok", "report": report.to_dict()}, indent=2))
        return 0
    except (PrSynthesisError, KeyError, TypeError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "CLI_ERROR")
        print(json.dumps({"status": "error", "code": code, "message": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
