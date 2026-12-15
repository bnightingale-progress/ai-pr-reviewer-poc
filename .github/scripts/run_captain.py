#!/usr/bin/env python3
"""Captain gatekeeper: computes PR risk tier, enforces hard gates, runs decider, and approves/auto-merges."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_rules

DEFAULT_API_URL = "https://api.github.com"
DEFAULT_REQUIRED_LANES = (
    "first-principles",
    "design",
    "ux",
    "code-review-luna",
    "code-review-haiku",
)
HOLD_LABELS = {"hold", "do-not-merge", "wip", "manual-review"}
MAX_DIFF_CHARS = 30_000

_META_RE = re.compile(
    r"<!--\s*ai-review-meta:\s*lane=([a-z0-9-]+)\s+sha=([0-9a-fA-F]+)\s+verdict=(PASS|BLOCK|SKIPPED)\s*-->"
)
_DECISION_RE = re.compile(r"^\s*DECISION:\s*(APPROVE|ESCALATE)\b", re.IGNORECASE | re.MULTILINE)
_RISK_RE = re.compile(r"^\s*RISK_PERCENT:\s*(\d{1,3})\b", re.IGNORECASE | re.MULTILINE)
_SUMMARY_RE = re.compile(r"^\s*SUMMARY:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class GateResult:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class LaneVerdict:
    lane: str
    sha: str
    verdict: str
    body: str


def parse_lane_verdicts(comments: list[dict[str, Any]]) -> dict[str, LaneVerdict]:
    verdicts: dict[str, LaneVerdict] = {}
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        author = str((comment.get("user") or {}).get("login") or "")
        if author != "github-actions[bot]":
            continue
        body = str(comment.get("body") or "")
        match = _META_RE.search(body)
        if not match:
            continue
        lane, sha, verdict = match.group(1), match.group(2), match.group(3)
        verdicts[lane] = LaneVerdict(lane=lane, sha=sha, verdict=verdict, body=body)
    return verdicts


def has_human_change_request(reviews: list[dict[str, Any]]) -> list[str]:
    decisions: dict[str, str] = {}
    for review in reviews:
        if not isinstance(review, dict):
            continue
        user = review.get("user") or {}
        login = str(user.get("login") or "")
        if not login or user.get("type") != "User" or login.endswith("[bot]"):
            continue
        state = str(review.get("state") or "").upper()
        if state in {"APPROVED", "CHANGES_REQUESTED"}:
            decisions[login] = state
    return [user for user, state in decisions.items() if state == "CHANGES_REQUESTED"]


def find_active_bot_approvals(reviews: list[dict[str, Any]]) -> list[int]:
    """Return review IDs of active APPROVED reviews previously submitted by github-actions[bot]."""
    active: list[int] = []
    for review in reviews:
        if not isinstance(review, dict):
            continue
        login = str((review.get("user") or {}).get("login") or "")
        state = str(review.get("state") or "").upper()
        if login == "github-actions[bot]" and state == "APPROVED" and review.get("id"):
            active.append(int(review["id"]))
    return active


def evaluate_hard_gates(
    *,
    pr: dict[str, Any],
    tier_decision: review_rules.TierDecision,
    comments: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    head_sha: str,
    tests_result: str,
    required_lanes: tuple[str, ...] = DEFAULT_REQUIRED_LANES,
) -> tuple[list[GateResult], dict[str, LaneVerdict]]:
    gates: list[GateResult] = []

    is_open = str(pr.get("state") or "").lower() == "open"
    is_draft = bool(pr.get("draft"))
    base_ref = str((pr.get("base") or {}).get("ref") or "")
    same_repo = (pr.get("head") or {}).get("repo", {}).get("full_name") == (pr.get("base") or {}).get(
        "repo", {}
    ).get("full_name")
    gates.append(
        GateResult(
            name="PR readiness",
            passed=is_open and not is_draft and base_ref == "main" and same_repo,
            detail=f"state={pr.get('state')}, draft={is_draft}, base={base_ref}, same_repo={same_repo}",
        )
    )

    mergeable = pr.get("mergeable")
    mergeable_state = str(pr.get("mergeable_state") or "")
    no_conflicts = mergeable is not False and mergeable_state.lower() != "dirty"
    gates.append(
        GateResult(
            name="No merge conflicts",
            passed=no_conflicts,
            detail=f"mergeable={mergeable}, state={mergeable_state or 'unknown'}",
        )
    )

    labels = [
        str(lbl.get("name") or "")
        for lbl in (pr.get("labels") or [])
        if isinstance(lbl, dict) and lbl.get("name")
    ]
    blocking_labels = [lbl for lbl in labels if lbl.casefold() in HOLD_LABELS]
    gates.append(
        GateResult(
            name="No hold label",
            passed=not blocking_labels,
            detail="none" if not blocking_labels else f"blocked by {', '.join(blocking_labels)}",
        )
    )

    human_blockers = has_human_change_request(reviews)
    gates.append(
        GateResult(
            name="No human change request",
            passed=not human_blockers,
            detail="none" if not human_blockers else f"changes requested by {', '.join(human_blockers)}",
        )
    )

    tier_allows_bot = tier_decision.action in {"approve", "merge"}
    tier_reason_text = "; ".join(tier_decision.reasons) if tier_decision.reasons else tier_decision.label
    gates.append(
        GateResult(
            name="Risk tier eligibility",
            passed=tier_allows_bot,
            detail=f"{tier_decision.label} -> action=`{tier_decision.action}` ({tier_reason_text})",
        )
    )

    gates.append(
        GateResult(
            name="Unit tests (CI)",
            passed=tests_result == "success",
            detail=f"result={tests_result}",
        )
    )

    verdicts = parse_lane_verdicts(comments)
    lane_problems: list[str] = []
    for lane in required_lanes:
        lane_verdict = verdicts.get(lane)
        if lane_verdict is None:
            lane_problems.append(f"{lane}: missing")
        elif lane_verdict.sha != head_sha:
            lane_problems.append(f"{lane}: stale SHA")
        elif lane_verdict.verdict not in {"PASS", "SKIPPED"}:
            lane_problems.append(f"{lane}: {lane_verdict.verdict}")

    gates.append(
        GateResult(
            name="All 5 review lanes",
            passed=not lane_problems,
            detail="all PASS/SKIPPED for current SHA" if not lane_problems else "; ".join(lane_problems),
        )
    )

    return gates, verdicts


def parse_captain_output(raw_output: str) -> tuple[str, int, str, str]:
    text = raw_output.strip()
    decision_match = _DECISION_RE.search(text)
    decision = decision_match.group(1).upper() if decision_match else "ESCALATE"

    risk_match = _RISK_RE.search(text)
    risk = int(risk_match.group(1)) if risk_match else 100

    summary_match = _SUMMARY_RE.search(text)
    summary = summary_match.group(1).strip() if summary_match else "Captain review completed."
    return decision, risk, summary, text


def format_captain_comment(
    *,
    head_sha: str,
    model: str,
    tier_decision: review_rules.TierDecision,
    gates: list[GateResult],
    decision: str,
    risk_percent: int | None,
    summary: str,
    merge_outcome: str,
    details: str | None = None,
) -> str:
    short_sha = head_sha[:12]
    if decision == "APPROVE" and merge_outcome == "merged":
        heading = f"## Captain ({model}) - ✅ APPROVED & MERGED ({tier_decision.tier.upper()})"
    elif decision == "APPROVE" and merge_outcome == "auto-merge-armed":
        heading = f"## Captain ({model}) - ✅ APPROVED & AUTO-MERGE ARMED ({tier_decision.tier.upper()})"
    elif decision == "APPROVE":
        heading = f"## Captain ({model}) - ✅ APPROVED FOR HUMAN MERGE ({tier_decision.tier.upper()})"
    else:
        heading = f"## Captain ({model}) - 🛑 ESCALATED TO HUMAN ({tier_decision.tier.upper()})"

    gate_lines = [f"- {'✅' if g.passed else '❌'} **{g.name}:** {g.detail}" for g in gates]
    lines = [
        "<!-- ai-review:captain -->",
        f"<!-- ai-review-meta: lane=captain sha={head_sha} verdict={'PASS' if decision == 'APPROVE' else 'BLOCK'} -->",
        heading,
        "",
        f"_Evaluated `{short_sha}` - {tier_decision.label} (configured action: `{tier_decision.action}`)._",
        "",
        f"**{summary}**",
    ]
    if risk_percent is not None:
        lines.append(
            f"\n**Estimated defect risk:** {risk_percent}% (limit: {tier_decision.max_risk_percent}%)"
        )
    lines.extend(["", "### Hard Gates", *gate_lines])
    if details:
        lines.extend(
            [
                "",
                "<details>",
                "<summary>Captain rationale</summary>",
                "",
                details,
                "",
                "</details>",
            ]
        )
    return "\n".join(lines) + "\n"


def _github_request(
    method: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
) -> Any:
    if not url.startswith("https://"):
        raise ValueError("GitHub API URL must use https://")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ai-pr-reviewer-poc-captain",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"GitHub API {method} {url} failed with HTTP {exc.code}: {body}") from exc


def upsert_captain_comment(repo: str, pr_number: int, body: str, token: str, api_url: str = DEFAULT_API_URL) -> int:
    base = api_url.rstrip("/")
    comments = _github_request("GET", f"{base}/repos/{repo}/issues/{pr_number}/comments?per_page=100", token)
    existing_id: int | None = None
    if isinstance(comments, list):
        for comment in comments:
            if isinstance(comment, dict) and "<!-- ai-review:captain -->" in str(comment.get("body") or ""):
                existing_id = int(comment["id"])
                break
    if existing_id is not None:
        updated = _github_request("PATCH", f"{base}/repos/{repo}/issues/comments/{existing_id}", token, {"body": body})
        return int(updated["id"])
    created = _github_request("POST", f"{base}/repos/{repo}/issues/{pr_number}/comments", token, {"body": body})
    return int(created["id"])


def submit_approval(
    repo: str,
    pr_number: int,
    head_sha: str,
    body: str,
    token: str,
    api_url: str = DEFAULT_API_URL,
) -> None:
    base = api_url.rstrip("/")
    _github_request(
        "POST",
        f"{base}/repos/{repo}/pulls/{pr_number}/reviews",
        token,
        {"commit_id": head_sha, "event": "APPROVE", "body": body},
    )


def dismiss_stale_bot_approvals(
    repo: str,
    pr_number: int,
    reviews: list[dict[str, Any]],
    reason: str,
    token: str,
    api_url: str = DEFAULT_API_URL,
) -> int:
    base = api_url.rstrip("/")
    dismissed = 0
    for review_id in find_active_bot_approvals(reviews):
        _github_request(
            "PUT",
            f"{base}/repos/{repo}/pulls/{pr_number}/reviews/{review_id}/dismissals",
            token,
            {"message": reason},
        )
        dismissed += 1
    return dismissed


def merge_or_arm_auto_merge(repo: str, pr_number: int, head_sha: str, token: str) -> str:
    """Arm GitHub native Auto-Merge (safe with required status checks), falling back to direct squash merge if already clean."""
    env = os.environ.copy()
    env["GH_TOKEN"] = token
    auto_cmd = [
        "gh",
        "pr",
        "merge",
        str(pr_number),
        "--repo",
        repo,
        "--squash",
        "--auto",
        "--match-head-commit",
        head_sha,
    ]
    auto_res = subprocess.run(auto_cmd, check=False, capture_output=True, text=True, env=env)
    if auto_res.returncode == 0:
        return "auto-merge-armed"

    combined = f"{auto_res.stdout}\n{auto_res.stderr}".lower()
    if "clean status" in combined or "not in a state" in combined or "auto-merge is not allowed" in combined:
        direct_cmd = [
            "gh",
            "pr",
            "merge",
            str(pr_number),
            "--repo",
            repo,
            "--squash",
            "--match-head-commit",
            head_sha,
        ]
        direct_res = subprocess.run(direct_cmd, check=False, capture_output=True, text=True, env=env)
        if direct_res.returncode == 0:
            return "merged"
        raise RuntimeError(
            f"Direct squash merge failed (exit {direct_res.returncode}): "
            f"{(direct_res.stderr or direct_res.stdout).strip()[:500]}"
        )

    raise RuntimeError(
        f"Arming auto-merge failed (exit {auto_res.returncode}): "
        f"{(auto_res.stderr or auto_res.stdout).strip()[:500]}"
    )


def run_captain_decider(prompt: str, model: str) -> str:
    env = os.environ.copy()
    token = env.get("COPILOT_GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("COPILOT_GITHUB_TOKEN is required to run the Captain decider.")
    env["COPILOT_GITHUB_TOKEN"] = token
    env.pop("GITHUB_TOKEN", None)
    env.pop("GH_TOKEN", None)
    cmd = [
        "copilot",
        "-p",
        prompt,
        "--model",
        model,
        "-s",
        "--no-ask-user",
        "--disable-builtin-mcps",
        "--allow-tool=read",
        "--allow-tool=shell(git diff:*)",
        "--allow-tool=shell(git show:*)",
        "--deny-tool=write",
    ]
    result = subprocess.run(cmd, check=False, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"Captain copilot CLI failed (exit {result.returncode}): {err[:1000]}")
    return result.stdout.strip()


def _git_output(args: list[str]) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--base-ref", default="main")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--tests-result", default="success")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--prompt-file", type=Path, default=Path(".github/reviewers/captain.md"))
    parser.add_argument("--rules-file", type=Path, default=Path(".github/review-rules.yaml"))
    parser.add_argument("--instructions-dir", type=Path, default=Path(".github/instructions"))
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.repo:
        print("GITHUB_REPOSITORY or --repo is required.", file=sys.stderr)
        return 1
    gh_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not gh_token:
        print("GITHUB_TOKEN or GH_TOKEN is required.", file=sys.stderr)
        return 1

    base = DEFAULT_API_URL
    pr = _github_request("GET", f"{base}/repos/{args.repo}/pulls/{args.pr_number}", gh_token)
    comments = _github_request("GET", f"{base}/repos/{args.repo}/issues/{args.pr_number}/comments?per_page=100", gh_token)
    reviews = _github_request("GET", f"{base}/repos/{args.repo}/pulls/{args.pr_number}/reviews?per_page=100", gh_token)
    comments_list = comments if isinstance(comments, list) else []
    reviews_list = reviews if isinstance(reviews, list) else []

    head_sha = args.head_sha or str((pr.get("head") or {}).get("sha") or "")
    changed_files = [
        line.strip()
        for line in _git_output(["diff", "--name-only", f"origin/{args.base_ref}...HEAD"]).splitlines()
        if line.strip()
    ]

    rules = review_rules.load_review_rules(args.rules_file)
    matched_instructions = review_rules.load_matching_instructions(args.instructions_dir, changed_files)
    tier_decision = review_rules.classify_pr_tier(rules, changed_files, matched_instructions)

    gates, verdicts = evaluate_hard_gates(
        pr=pr,
        tier_decision=tier_decision,
        comments=comments_list,
        reviews=reviews_list,
        head_sha=head_sha,
        tests_result=args.tests_result,
    )

    failed_gates = [g for g in gates if not g.passed]
    if failed_gates:
        names = ", ".join(g.name for g in failed_gates)
        if not args.dry_run:
            dismiss_stale_bot_approvals(
                args.repo,
                args.pr_number,
                reviews_list,
                f"Dismissed previous bot approval for commit {head_sha[:12]}: failed gates ({names}).",
                gh_token,
            )
        comment = format_captain_comment(
            head_sha=head_sha,
            model=args.model,
            tier_decision=tier_decision,
            gates=gates,
            decision="ESCALATE",
            risk_percent=None,
            summary=f"Escalated to human review ({names}). No approval or merge performed.",
            merge_outcome="none",
        )
        if args.dry_run:
            print(comment)
        else:
            upsert_captain_comment(args.repo, args.pr_number, comment, gh_token)
        print(f"Captain escalated PR #{args.pr_number} ({tier_decision.tier}): failed gates = {names}")
        return 0

    diff = _git_output(["diff", f"origin/{args.base_ref}...HEAD"])
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n... [truncated]\n"

    lane_digest = "\n\n".join(f"### Lane: {v.lane} ({v.verdict})\n{v.body}" for v in verdicts.values())
    prompt = (
        f"{args.prompt_file.read_text(encoding='utf-8').strip()}\n\n"
        f"## PR #{args.pr_number}: {pr.get('title')}\n"
        f"- Classified tier: {tier_decision.label} (action=`{tier_decision.action}`)\n\n"
        f"### Description\n{pr.get('body') or '(empty)'}\n\n"
        f"### Specialist Lane Reports\n{lane_digest}\n\n"
        f"### Git Diff\n```diff\n{diff}\n```\n"
    )
    raw = run_captain_decider(prompt, model=args.model)
    decision, risk_percent, summary, details = parse_captain_output(raw)
    approved = decision == "APPROVE" and risk_percent <= tier_decision.max_risk_percent
    effective_decision = "APPROVE" if approved else "ESCALATE"

    if decision == "APPROVE" and not approved:
        summary = (
            f"Risk estimate ({risk_percent}%) exceeds limit ({tier_decision.max_risk_percent}%). "
            f"Escalated to human review."
        )

    merge_outcome = "none"
    if not approved and not args.dry_run:
        dismiss_stale_bot_approvals(
            args.repo,
            args.pr_number,
            reviews_list,
            f"Dismissed previous bot approval for commit {head_sha[:12]}: Captain escalated (risk={risk_percent}%).",
            gh_token,
        )
    elif approved and not args.dry_run:
        approval_body = (
            f"<!-- code-change-approver sha={head_sha} tier={tier_decision.tier} risk={risk_percent} -->\n"
            f"Approved automatically by the PoC Captain ({args.model}) under **{tier_decision.label}**, "
            f"not by a person. Estimated defect risk: {risk_percent}% (limit: {tier_decision.max_risk_percent}%).\n\n"
            f"{summary}"
        )
        submit_approval(args.repo, args.pr_number, head_sha, approval_body, gh_token)
        if tier_decision.action == "merge":
            merge_outcome = merge_or_arm_auto_merge(args.repo, args.pr_number, head_sha, gh_token)
        else:
            merge_outcome = "approved-only"

    comment = format_captain_comment(
        head_sha=head_sha,
        model=args.model,
        tier_decision=tier_decision,
        gates=gates,
        decision=effective_decision,
        risk_percent=risk_percent,
        summary=summary,
        merge_outcome=merge_outcome,
        details=details,
    )
    if args.dry_run:
        print(comment)
    else:
        upsert_captain_comment(args.repo, args.pr_number, comment, gh_token)

    print(
        f"Captain finished PR #{args.pr_number}: tier={tier_decision.tier}, "
        f"decision={effective_decision}, risk={risk_percent}%, outcome={merge_outcome}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
