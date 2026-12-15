import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import review_rules
import run_captain as captain

SHA = "a" * 40


def _make_pr(**overrides: Any) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": 1,
        "title": "fix: safe bug fix",
        "state": "open",
        "draft": False,
        "mergeable": True,
        "mergeable_state": "clean",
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
        _lane_comment("design", "SKIPPED", sha),
        _lane_comment("ux", "SKIPPED", sha),
        _lane_comment("code-review-luna", "PASS", sha),
        _lane_comment("code-review-haiku", "PASS", sha),
    ]


def test_tier1_and_tier2_pass_hard_gates_while_tier3_escalates():
    rules = review_rules.load_review_rules(ROOT / ".github" / "review-rules.yaml")
    instructions_dir = ROOT / ".github" / "instructions"

    for files, expected_passed in [
        (["docs/guide.md"], True),
        (["src/app/tasks.py"], True),
        (["src/app/auth.py"], False),
        ([".github/workflows/ai-pr-review.yaml"], False),
    ]:
        matched = review_rules.load_matching_instructions(instructions_dir, files)
        tier = review_rules.classify_pr_tier(rules, files, matched)
        gates, _ = captain.evaluate_hard_gates(
            pr=_make_pr(),
            tier_decision=tier,
            comments=_all_passing_comments(),
            reviews=[],
            head_sha=SHA,
            tests_result="success",
        )
        assert all(g.passed for g in gates) is expected_passed


def test_spoofed_comments_stale_sha_and_bot_approval_lookup():
    tier2 = review_rules.TierDecision("tier2", "Tier 2", "approve", ("src/app/tasks.py -> tier2",), 15)
    gates, _ = captain.evaluate_hard_gates(
        pr=_make_pr(),
        tier_decision=tier2,
        comments=[
            _lane_comment("first-principles", "PASS", SHA, author="random-user"),
            _lane_comment("design", "PASS", "b" * 40),
            _lane_comment("ux", "PASS", SHA),
            _lane_comment("code-review-luna", "BLOCK", SHA),
            _lane_comment("code-review-haiku", "PASS", SHA),
        ],
        reviews=[
            {"id": 99, "user": {"login": "github-actions[bot]", "type": "Bot"}, "state": "APPROVED"},
            {"id": 100, "user": {"login": "alice", "type": "User"}, "state": "CHANGES_REQUESTED"},
        ],
        head_sha=SHA,
        tests_result="failure",
    )
    by_name = {g.name: g for g in gates}
    assert by_name["No human change request"].passed is False
    assert by_name["Unit tests (CI)"].passed is False
    assert by_name["All 5 review lanes"].passed is False
    assert "first-principles: missing" in by_name["All 5 review lanes"].detail
    assert "design: stale SHA" in by_name["All 5 review lanes"].detail
    assert "code-review-luna: BLOCK" in by_name["All 5 review lanes"].detail

    assert captain.find_active_bot_approvals(
        [
            {"id": 99, "user": {"login": "github-actions[bot]", "type": "Bot"}, "state": "APPROVED"},
            {"id": 101, "user": {"login": "alice", "type": "User"}, "state": "APPROVED"},
        ]
    ) == [99]
