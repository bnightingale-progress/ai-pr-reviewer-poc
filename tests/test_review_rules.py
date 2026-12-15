import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import review_rules


def test_glob_match_handles_double_star_and_nested_paths():
    assert review_rules.glob_match("src/app/tasks.py", "src/**/*.py") is True
    assert review_rules.glob_match("src/tasks.py", "src/**/*.py") is True
    assert review_rules.glob_match("src/app/auth.py", "**/auth.py") is True
    assert review_rules.glob_match("auth.py", "**/auth.py") is True
    assert review_rules.glob_match(".github/workflows/ai-pr-review.yaml", ".github/workflows/**") is True
    assert review_rules.glob_match("docs/guide.md", "frontend/**") is False


def test_tier_classification_strictest_wins_and_instruction_min_tier():
    rules = review_rules.load_review_rules(ROOT / ".github" / "review-rules.yaml")
    instructions_dir = ROOT / ".github" / "instructions"

    t1_files = ["docs/guide.md"]
    t1_rules = review_rules.load_matching_instructions(instructions_dir, t1_files)
    t1 = review_rules.classify_pr_tier(rules, t1_files, t1_rules)
    assert t1.tier == "tier1"
    assert t1.action == "merge"

    t2_files = ["docs/guide.md", "src/app/tasks.py"]
    t2_rules = review_rules.load_matching_instructions(instructions_dir, t2_files)
    t2 = review_rules.classify_pr_tier(rules, t2_files, t2_rules)
    assert t2.tier == "tier2"
    assert t2.action == "approve"
    assert [r.path for r in t2_rules] == ["python-safety.instructions.md"]

    t3_files = ["docs/guide.md", "src/app/auth.py"]
    t3_rules = review_rules.load_matching_instructions(instructions_dir, t3_files)
    t3 = review_rules.classify_pr_tier(rules, t3_files, t3_rules)
    assert t3.tier == "tier3"
    assert t3.action == "escalate"
    assert "auth-security.instructions.md" in [r.path for r in t3_rules]


def test_lane_routing_skips_unrelated_lanes_for_docs_only_pr():
    rules = review_rules.load_review_rules(ROOT / ".github" / "review-rules.yaml")
    assert review_rules.lane_should_run(rules, "first-principles", ["docs/guide.md"])[0] is True
    assert review_rules.lane_should_run(rules, "ux", ["docs/guide.md"])[0] is False
    assert review_rules.lane_should_run(rules, "design", ["docs/guide.md"])[0] is False
    assert review_rules.lane_should_run(rules, "ux", ["frontend/index.html"])[0] is True
