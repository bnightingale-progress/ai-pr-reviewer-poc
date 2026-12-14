import importlib.util
import sys
from pathlib import Path
from typing import Any

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "run_captain.py"
_SPEC = importlib.util.spec_from_file_location("run_captain", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
captain = importlib.util.module_from_spec(_SPEC)
sys.modules["run_captain"] = captain
_SPEC.loader.exec_module(captain)

SHA = "a" * 40


def _make_pr(**overrides: Any) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": 1,
        "title": "fix: safe bug fix",
        "state": "open",
        "draft": False,
        "mergeable": True,
        "mergeable_state": "clean",
        "additions": 20,
        "deletions": 5,
        "labels": [],
        "head": {"sha": SHA, "repo": {"full_name": "bnightingale-progress/ai-pr-reviewer-poc"}},
        "base": {"ref": "main", "repo": {"full_name": "bnightingale-progress/ai-pr-reviewer-poc"}},
    }
    pr.update(overrides)
    return pr


def _lane_comment(lane: str, verdict: str = "PASS", sha: str = SHA, author: str = "github-actions[bot]") -> dict[str, Any]:
    return {
        "user": {"login": author},
        "body": f"<!-- ai-review:{lane} -->\n<!-- ai-review-meta: lane={lane} sha={sha} verdict={verdict} -->\n## {lane}",
    }


def _all_passing_comments(sha: str = SHA) -> list[dict[str, Any]]:
    return [
        _lane_comment("first-principles", "PASS", sha),
        _lane_comment("design", "PASS", sha),
        _lane_comment("ux", "SKIPPED", sha),
        _lane_comment("code-review-luna", "PASS", sha),
        _lane_comment("code-review-haiku", "PASS", sha),
    ]


def test_all_hard_gates_pass_for_clean_pr():
    gates, _ = captain.evaluate_hard_gates(
        pr=_make_pr(),
        changed_files=["src/app/tasks.py", "tests/test_tasks.py"],
        comments=_all_passing_comments(),
        reviews=[],
        head_sha=SHA,
        tests_result="success",
    )
    assert all(g.passed for g in gates)


def test_protected_paths_and_spoofed_comments_and_stale_sha_fail_gates():
    gates, _ = captain.evaluate_hard_gates(
        pr=_make_pr(),
        changed_files=[".github/workflows/ai-pr-review.yaml"],
        comments=[
            _lane_comment("first-principles", "PASS", SHA, author="random-user"),
            _lane_comment("design", "PASS", "b" * 40),
            _lane_comment("ux", "PASS", SHA),
            _lane_comment("code-review-luna", "BLOCK", SHA),
            _lane_comment("code-review-haiku", "PASS", SHA),
        ],
        reviews=[{"user": {"login": "alice", "type": "User"}, "state": "CHANGES_REQUESTED"}],
        head_sha=SHA,
        tests_result="failure",
    )
    by_name = {g.name: g for g in gates}
    assert by_name["No protected paths"].passed is False
    assert by_name["No human change request"].passed is False
    assert by_name["Unit tests (CI)"].passed is False
    assert by_name["All 5 review lanes"].passed is False
    assert "first-principles: missing" in by_name["All 5 review lanes"].detail
    assert "design: stale SHA" in by_name["All 5 review lanes"].detail
    assert "code-review-luna: BLOCK" in by_name["All 5 review lanes"].detail


def test_parse_captain_output_extracts_decision_and_risk():
    raw = "DECISION: APPROVE\n\nRISK_PERCENT: 8\n\nSUMMARY: Clean, bounded fix.\n\n### Rationale\nLooks great."
    decision, risk, summary, _details = captain.parse_captain_output(raw)
    assert decision == "APPROVE"
    assert risk == 8
    assert summary == "Clean, bounded fix."
