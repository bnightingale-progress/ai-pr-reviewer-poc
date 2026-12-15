import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import run_review_lane as runner


def test_parse_review_output_extracts_verdict_and_summary():
    raw = "VERDICT: BLOCK\n\nSUMMARY: Missing None guard causes crash.\n\n### Findings\n- src/app/tasks.py:12"
    verdict, summary, details = runner.parse_review_output(raw)
    assert verdict == "BLOCK"
    assert summary == "Missing None guard causes crash."
    assert "src/app/tasks.py:12" in details


def test_format_sticky_comment_renders_pass_block_skipped_and_loaded_rules():
    skipped = runner.format_sticky_comment(
        lane="ux",
        title="UX Review",
        model="gpt-6-luna",
        head_sha="abcdef1234567890",
        verdict="SKIPPED",
        summary="touches no files matching `frontend/**`.",
    )
    assert "<!-- ai-review:ux -->" in skipped
    assert "<!-- ai-review-meta: lane=ux sha=abcdef1234567890 verdict=SKIPPED -->" in skipped
    assert "skipped" in skipped

    blocked = runner.format_sticky_comment(
        lane="design",
        title="Design Review",
        model="claude-haiku-5.5",
        head_sha="abcdef1234567890",
        verdict="BLOCK",
        summary="Race condition on concurrent writes.",
        details="VERDICT: BLOCK\n\n### Findings\n- detail",
        loaded_rules=["python-safety.instructions.md"],
    )
    assert "<!-- ai-review:design -->" in blocked
    assert "python-safety.instructions.md" in blocked
    assert "<details>" in blocked
