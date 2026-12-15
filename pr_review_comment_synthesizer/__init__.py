"""PR Review Comment Synthesizer: multi-reviewer deduplication, ranking, and diff-hunk anchoring."""
from .core import (
    SEVERITY_WEIGHTS,
    AnchoredComment,
    DiffLinePosition,
    PrSynthesisError,
    PrSynthesisReport,
    ReviewFinding,
    index_unified_diff_positions,
    synthesize_pr_comments,
)

__version__ = "0.1.0"
__all__ = [
    "SEVERITY_WEIGHTS",
    "AnchoredComment",
    "DiffLinePosition",
    "PrSynthesisError",
    "PrSynthesisReport",
    "ReviewFinding",
    "index_unified_diff_positions",
    "synthesize_pr_comments",
]
