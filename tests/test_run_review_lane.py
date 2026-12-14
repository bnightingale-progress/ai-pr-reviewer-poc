import importlib.util
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "run_review_lane.py"
_SPEC = importlib.util.spec_from_file_location("run_review_lane", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runner)


def test_parse_review_output_extracts_verdict_and_summary():
    raw = "VERDICT: BLOCK\n\nSUMMARY: Missing None guard causes crash.\n\n### Findings\n- src/app/tasks.py:12"
    verdict, summary, details = runner.parse_review_output(raw)
    assert verdict == "BLOCK"
    assert summary == "Missing None guard causes crash."
    assert "src/app/tasks.py:12" in details


def test_matches_scope_filters_by_prefix():
    assert runner.matches_scope(["src/app/tasks.py"], []) is True
    assert runner.matches_scope(["src/app/tasks.py"], ["frontend/"]) is False
    assert runner.matches_scope(["src/app/tasks.py", "frontend/index.html"], ["frontend/"]) is True


def test_format_sticky_comment_renders_pass_block_and_skipped():
    skipped = runner.format_sticky_comment(
        lane="ux",
        title="UX Review",
        model="gpt-6-luna",
        head_sha="abcdef1234567890",
        verdict="SKIPPED",
        summary="touches no files under `frontend/`.",
    )
    assert "<!-- ai-review:ux -->" in skipped
    assert "skipped" in skipped
    assert "abcdef123456" in skipped

    blocked = runner.format_sticky_comment(
        lane="design",
        title="Design Review",
        model="claude-haiku-5.5",
        head_sha="abcdef1234567890",
        verdict="BLOCK",
        summary="Race condition on concurrent writes.",
        details="VERDICT: BLOCK\n\n### Findings\n- detail",
    )
    assert "<!-- ai-review:design -->" in blocked
    assert "BLOCK" in blocked
    assert "<details>" in blocked
