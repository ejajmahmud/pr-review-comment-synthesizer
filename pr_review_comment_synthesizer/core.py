"""Core unified-diff position indexer, multi-source finding deduplicator, and comment ranker."""
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SEVERITY_WEIGHTS: Dict[str, int] = {
    "critical": 50,
    "high": 40,
    "medium": 25,
    "low": 10,
    "info": 5,
}
STOPWORDS = frozenset({"the", "a", "an", "in", "on", "of", "to", "for", "with", "is", "are", "via", "and"})


class PrSynthesisError(Exception):
    """Raised when diff text or review findings are invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ReviewFinding:
    """Single linter, SAST, or AI reviewer finding."""

    source: str
    rule_id: str
    severity: str
    file_path: str
    line: int
    message: str
    suggestion: str = ""

    def __post_init__(self) -> None:
        sev = self.severity.lower().strip()
        if sev not in SEVERITY_WEIGHTS:
            raise PrSynthesisError("INVALID_SEVERITY", f"Unknown severity '{self.severity}'.")
        if self.line < 1:
            raise PrSynthesisError("INVALID_LINE", f"Finding line must be >= 1, got {self.line}.")
        object.__setattr__(self, "severity", sev)
        object.__setattr__(self, "file_path", _norm_path(self.file_path))


@dataclass(frozen=True)
class DiffLinePosition:
    """Exact diff hunk position for a target file line."""

    file_path: str
    new_line: int
    hunk_index: int
    diff_position: int
    line_kind: str  # added | context


@dataclass(frozen=True)
class AnchoredComment:
    """Synthesized inline PR comment anchored to a diff hunk line."""

    file_path: str
    line: int
    diff_position: int
    hunk_index: int
    severity: str
    rank_score: float
    sources: Tuple[str, ...]
    rule_ids: Tuple[str, ...]
    title: str
    body: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "file_path": self.file_path,
            "line": self.line,
            "diff_position": self.diff_position,
            "hunk_index": self.hunk_index,
            "severity": self.severity,
            "rank_score": round(self.rank_score, 2),
            "sources": list(self.sources),
            "rule_ids": list(self.rule_ids),
            "title": self.title,
            "body": self.body,
        }


@dataclass(frozen=True)
class PrSynthesisReport:
    """Complete PR comment synthesis result."""

    anchored_comments: Tuple[AnchoredComment, ...]
    suppressed_out_of_diff: Tuple[ReviewFinding, ...]
    overflow_findings: Tuple[ReviewFinding, ...]
    raw_findings_count: int
    deduped_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "anchored_comments": [c.to_dict() for c in self.anchored_comments],
            "suppressed_out_of_diff_count": len(self.suppressed_out_of_diff),
            "overflow_count": len(self.overflow_findings),
            "raw_findings_count": self.raw_findings_count,
            "deduped_count": self.deduped_count,
        }


def _norm_path(raw: str) -> str:
    p = raw.strip().split("\t")[0].strip().replace("\\", "/")
    if p.startswith("a/") or p.startswith("b/"):
        p = p[2:]
    return re.sub(r"^(?:\./)+", "", p)


def _tokenize_msg(text: str) -> Set[str]:
    tokens = set(re.findall(r"[a-z0-9_]+", text.lower()))
    return tokens - STOPWORDS


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def index_unified_diff_positions(diff_text: str) -> Dict[Tuple[str, int], DiffLinePosition]:
    """Index (file_path, new_line_number) -> GitHub-style 1-based diff position per file."""
    if not diff_text or not diff_text.strip():
        raise PrSynthesisError("EMPTY_DIFF", "Unified diff text cannot be empty.")

    positions: Dict[Tuple[str, int], DiffLinePosition] = {}
    current_file: Optional[str] = None
    hunk_idx = 0
    diff_pos = 0
    new_line = 0
    in_hunk = False

    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            current_file = None if target == "/dev/null" else _norm_path(target)
            hunk_idx = 0
            diff_pos = 0
            in_hunk = False
            continue
        if raw.startswith("--- ") or raw.startswith("diff --git "):
            in_hunk = False
            continue
        m = HUNK_RE.match(raw)
        if m and current_file is not None:
            hunk_idx += 1
            diff_pos += 1  # Hunk header counts as a position step in GitHub PR diffs
            new_line = int(m.group(3))
            in_hunk = True
            continue
        if not in_hunk or current_file is None:
            continue
        if raw.startswith("\\ No newline"):
            continue
        if raw.startswith("+"):
            diff_pos += 1
            positions[(current_file, new_line)] = DiffLinePosition(
                file_path=current_file,
                new_line=new_line,
                hunk_index=hunk_idx,
                diff_position=diff_pos,
                line_kind="added",
            )
            new_line += 1
        elif raw.startswith("-"):
            diff_pos += 1
        elif raw.startswith(" "):
            diff_pos += 1
            positions[(current_file, new_line)] = DiffLinePosition(
                file_path=current_file,
                new_line=new_line,
                hunk_index=hunk_idx,
                diff_position=diff_pos,
                line_kind="context",
            )
            new_line += 1

    return positions


def synthesize_pr_comments(
    diff_text: str,
    findings: Iterable[ReviewFinding],
    max_comments: int = 15,
    line_proximity_window: int = 2,
    similarity_threshold: float = 0.25,
) -> PrSynthesisReport:
    """Filter findings to PR diff hunks, deduplicate multi-tool overlaps, and rank inline comments."""
    if max_comments < 1:
        raise PrSynthesisError("INVALID_MAX_COMMENTS", "max_comments must be >= 1.")

    pos_index = index_unified_diff_positions(diff_text)
    raw_list = list(findings)

    in_diff: List[Tuple[ReviewFinding, DiffLinePosition]] = []
    out_of_diff: List[ReviewFinding] = []
    for f in raw_list:
        pos = pos_index.get((f.file_path, f.line))
        if pos is None:
            out_of_diff.append(f)
        else:
            in_diff.append((f, pos))

    # Cluster findings on same file within line_proximity_window & matching rule or message similarity
    clusters: List[List[Tuple[ReviewFinding, DiffLinePosition]]] = []
    for item in sorted(in_diff, key=lambda x: (x[0].file_path, x[0].line, -SEVERITY_WEIGHTS[x[0].severity])):
        f, pos = item
        f_tokens = _tokenize_msg(f.message)
        placed = False
        for cl in clusters:
            rep_f, _ = cl[0]
            if rep_f.file_path != f.file_path:
                continue
            if abs(rep_f.line - f.line) > line_proximity_window:
                continue
            same_rule = rep_f.rule_id == f.rule_id
            sim = _jaccard(_tokenize_msg(rep_f.message), f_tokens)
            if same_rule or sim >= similarity_threshold:
                cl.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])

    synthesized: List[Tuple[AnchoredComment, ReviewFinding]] = []
    for cl in clusters:
        # Pick highest-severity finding (prefer added line anchor) as primary
        cl_sorted = sorted(
            cl,
            key=lambda x: (
                -SEVERITY_WEIGHTS[x[0].severity],
                0 if x[1].line_kind == "added" else 1,
                x[0].line,
            ),
        )
        primary_f, primary_pos = cl_sorted[0]
        sources = tuple(sorted({x[0].source for x in cl}))
        rules = tuple(sorted({x[0].rule_id for x in cl}))
        # Rank score = max severity + bonus per confirming tool + added-line bonus
        base_sev = max(SEVERITY_WEIGHTS[x[0].severity] for x in cl)
        multi_bonus = 8.0 * (len(sources) - 1)
        added_bonus = 5.0 if primary_pos.line_kind == "added" else 0.0
        rank_score = float(base_sev) + multi_bonus + added_bonus

        msgs = []
        seen_msgs: Set[str] = set()
        for cf, _ in cl_sorted:
            if cf.message not in seen_msgs:
                seen_msgs.add(cf.message)
                msgs.append(f"[{cf.source}:{cf.rule_id}] {cf.message}")
        body = " | ".join(msgs)
        if primary_f.suggestion:
            body += f"\nSuggestion: {primary_f.suggestion}"

        comment = AnchoredComment(
            file_path=primary_f.file_path,
            line=primary_f.line,
            diff_position=primary_pos.diff_position,
            hunk_index=primary_pos.hunk_index,
            severity=primary_f.severity,
            rank_score=rank_score,
            sources=sources,
            rule_ids=rules,
            title=f"[{primary_f.severity.upper()}] {primary_f.message}",
            body=body,
        )
        synthesized.append((comment, primary_f))

    synthesized.sort(key=lambda pair: (-pair[0].rank_score, pair[0].file_path, pair[0].line))
    kept = tuple(pair[0] for pair in synthesized[:max_comments])
    overflow = tuple(pair[1] for pair in synthesized[max_comments:])

    return PrSynthesisReport(
        anchored_comments=kept,
        suppressed_out_of_diff=tuple(out_of_diff),
        overflow_findings=overflow,
        raw_findings_count=len(raw_list),
        deduped_count=len(synthesized),
    )
