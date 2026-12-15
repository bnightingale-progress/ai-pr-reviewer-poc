#!/usr/bin/env python3
"""Run one specialist AI PR review lane via GitHub Copilot CLI and upsert a sticky PR comment."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_rules

DEFAULT_API_URL = "https://api.github.com"
MAX_DIFF_CHARS = 40_000
_VERDICT_RE = re.compile(r"^\s*VERDICT:\s*(PASS|BLOCK)\b", re.IGNORECASE | re.MULTILINE)
_SUMMARY_RE = re.compile(r"^\s*SUMMARY:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


def marker_for_lane(lane: str) -> str:
    return f"<!-- ai-review:{lane} -->"


def parse_review_output(raw_output: str) -> tuple[str, str, str]:
    text = raw_output.strip()
    verdict_match = _VERDICT_RE.search(text)
    verdict = verdict_match.group(1).upper() if verdict_match else "PASS"

    summary_match = _SUMMARY_RE.search(text)
    if summary_match:
        summary = summary_match.group(1).strip()
    else:
        summary = "Review completed. Expand details below for findings."

    return verdict, summary, text


def format_sticky_comment(
    *,
    lane: str,
    title: str,
    model: str,
    head_sha: str,
    verdict: str,
    summary: str,
    details: str | None = None,
    loaded_rules: list[str] | None = None,
) -> str:
    marker = marker_for_lane(lane)
    meta = f"<!-- ai-review-meta: lane={lane} sha={head_sha} verdict={verdict} -->"
    short_sha = head_sha[:12]

    if verdict == "SKIPPED":
        return (
            f"{marker}\n"
            f"{meta}\n"
            f"## {title} ({model}) - ⏭️ skipped\n\n"
            f"_Revision `{short_sha}`: {summary} Does not block merge._\n"
        )

    badge = "🛑 BLOCK" if verdict == "BLOCK" else "✅ PASS"
    rules_note = f" | Rules loaded: {', '.join(f'`{r}`' for r in loaded_rules)}" if loaded_rules else ""
    body = [
        marker,
        meta,
        f"## {title} ({model}) - {badge}",
        "",
        f"_Reviewed `{short_sha}` - updated in place on each push.{rules_note}_",
        "",
        f"**{summary}**",
    ]
    if details:
        body.extend(
            [
                "",
                "<details>",
                "<summary>Review details</summary>",
                "",
                details,
                "",
                "</details>",
            ]
        )
    return "\n".join(body) + "\n"


def _git_output(args: list[str]) -> str:
    result = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return result.stdout


def get_changed_files(base_ref: str) -> list[str]:
    output = _git_output(["diff", "--name-only", f"origin/{base_ref}...HEAD"])
    return [line.strip() for line in output.splitlines() if line.strip()]


def get_diff_excerpt(base_ref: str, max_chars: int = MAX_DIFF_CHARS) -> str:
    diff = _git_output(["diff", f"origin/{base_ref}...HEAD"])
    if len(diff) <= max_chars:
        return diff
    return diff[:max_chars] + "\n\n... [diff truncated; use read or git diff for remaining files]\n"


def build_agent_prompt(
    *,
    instructions: str,
    pr_number: int,
    pr_title: str,
    pr_body: str,
    base_ref: str,
    changed_files: list[str],
    diff_excerpt: str,
    matched_rules: list[review_rules.InstructionRule] | None = None,
) -> str:
    files_list = "\n".join(f"- {path}" for path in changed_files) or "- (none)"
    rules_block = ""
    if matched_rules:
        rendered_rules = "\n\n".join(
            f"#### Rule file: `{rule.path}` (severity={rule.severity}, applyTo={', '.join(rule.apply_to)})\n{rule.body}"
            for rule in matched_rules
        )
        rules_block = (
            "\n\n### Applicable Declarative Repository Rules\n"
            "Enforce every rule below that applies to the changed files. Cite the rule filename in any finding.\n\n"
            f"{rendered_rules}\n"
        )

    return (
        f"{instructions.strip()}"
        f"{rules_block}\n\n"
        f"## Pull Request Context\n"
        f"- PR: #{pr_number}\n"
        f"- Title: {pr_title}\n"
        f"- Base branch: `{base_ref}`\n\n"
        f"### PR Description\n"
        f"{pr_body.strip() or '(empty)'}\n\n"
        f"### Changed Files\n"
        f"{files_list}\n\n"
        f"### Git Diff (`origin/{base_ref}...HEAD`)\n"
        f"```diff\n{diff_excerpt}\n```\n\n"
        f"Verify every suspected finding against the actual repository files using read-only tools "
        f"before writing your final review.\n"
    )


def run_copilot_review(prompt: str, model: str) -> str:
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
        "--allow-tool=shell(git log:*)",
        "--allow-tool=shell(git show:*)",
        "--allow-tool=shell(git status:*)",
        "--allow-tool=shell(git grep:*)",
        "--deny-tool=write",
    ]
    env = os.environ.copy()
    token = env.get("COPILOT_GITHUB_TOKEN", "").strip()
    if token:
        env["COPILOT_GITHUB_TOKEN"] = token
    env.pop("GITHUB_TOKEN", None)
    env.pop("GH_TOKEN", None)
    result = subprocess.run(cmd, check=False, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip()
        prefix = "github_pat_" if token.startswith("github_pat_") else (token.split("_", 1)[0] + "_" if "_" in token else "(unrecognized)")
        raise RuntimeError(f"copilot CLI failed (exit {result.returncode}, token_prefix={prefix}): {err[:1000]}")
    output = result.stdout.strip()
    if not output:
        raise RuntimeError("copilot CLI returned an empty review")
    return output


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
        "User-Agent": "ai-pr-reviewer-poc",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"GitHub API {method} {url} failed with HTTP {exc.code}: {body}") from exc


def fetch_pr_metadata(repo: str, pr_number: int, token: str, api_url: str = DEFAULT_API_URL) -> dict[str, Any]:
    url = f"{api_url.rstrip('/')}/repos/{repo}/pulls/{pr_number}"
    data = _github_request("GET", url, token)
    if not isinstance(data, dict):
        raise ValueError("Unexpected PR payload from GitHub API")
    return data


def upsert_sticky_comment(
    *,
    repo: str,
    pr_number: int,
    lane: str,
    body: str,
    token: str,
    api_url: str = DEFAULT_API_URL,
) -> int:
    marker = marker_for_lane(lane)
    base = api_url.rstrip("/")
    comments = _github_request("GET", f"{base}/repos/{repo}/issues/{pr_number}/comments?per_page=100", token)

    existing_id: int | None = None
    if isinstance(comments, list):
        for comment in comments:
            if isinstance(comment, dict) and marker in str(comment.get("body") or ""):
                existing_id = int(comment["id"])
                break

    if existing_id is not None:
        updated = _github_request("PATCH", f"{base}/repos/{repo}/issues/comments/{existing_id}", token, {"body": body})
        return int(updated["id"])

    created = _github_request("POST", f"{base}/repos/{repo}/issues/{pr_number}/comments", token, {"body": body})
    return int(created["id"])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--prompt-file", required=True, type=Path)
    parser.add_argument("--rules-file", type=Path, default=Path(".github/review-rules.yaml"))
    parser.add_argument("--instructions-dir", type=Path, default=Path(".github/instructions"))
    parser.add_argument("--model", required=True)
    parser.add_argument("--pr-number", required=True, type=int)
    parser.add_argument("--base-ref", default="main")
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--fail-on-block", action="store_true")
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

    rules = review_rules.load_review_rules(args.rules_file)
    changed_files = get_changed_files(args.base_ref)
    head_sha = args.head_sha or _git_output(["rev-parse", "HEAD"]).strip()

    should_run, lane_patterns = review_rules.lane_should_run(rules, args.lane, changed_files)
    if not should_run:
        patterns_str = ", ".join(f"`{p}`" for p in lane_patterns)
        comment = format_sticky_comment(
            lane=args.lane,
            title=args.title,
            model=args.model,
            head_sha=head_sha,
            verdict="SKIPPED",
            summary=f"touches no files matching {patterns_str} (per `.github/review-rules.yaml`), so this review was skipped.",
        )
        if args.dry_run:
            print(comment)
            return 0
        comment_id = upsert_sticky_comment(
            repo=args.repo,
            pr_number=args.pr_number,
            lane=args.lane,
            body=comment,
            token=gh_token,
        )
        print(f"Skipped lane '{args.lane}' (out of scope); updated comment {comment_id}.")
        return 0

    if not os.environ.get("COPILOT_GITHUB_TOKEN"):
        print(
            "COPILOT_GITHUB_TOKEN is not set. Add a fine-grained PAT with 'Copilot Requests: Read' "
            "as a repository secret named COPILOT_GITHUB_TOKEN.",
            file=sys.stderr,
        )
        return 1

    matched_rules = review_rules.load_matching_instructions(
        args.instructions_dir,
        changed_files,
        lane=args.lane,
    )
    pr = fetch_pr_metadata(args.repo, args.pr_number, gh_token)
    instructions = args.prompt_file.read_text(encoding="utf-8")
    diff_excerpt = get_diff_excerpt(args.base_ref)
    prompt = build_agent_prompt(
        instructions=instructions,
        pr_number=args.pr_number,
        pr_title=str(pr.get("title") or ""),
        pr_body=str(pr.get("body") or ""),
        base_ref=args.base_ref,
        changed_files=changed_files,
        diff_excerpt=diff_excerpt,
        matched_rules=matched_rules,
    )

    raw_output = run_copilot_review(prompt, model=args.model)
    verdict, summary, details = parse_review_output(raw_output)
    comment = format_sticky_comment(
        lane=args.lane,
        title=args.title,
        model=args.model,
        head_sha=head_sha,
        verdict=verdict,
        summary=summary,
        details=details,
        loaded_rules=[rule.path for rule in matched_rules],
    )

    if args.dry_run:
        print(comment)
    else:
        comment_id = upsert_sticky_comment(
            repo=args.repo,
            pr_number=args.pr_number,
            lane=args.lane,
            body=comment,
            token=gh_token,
        )
        print(f"Lane '{args.lane}' finished with verdict={verdict}; upserted comment {comment_id}.")

    if args.fail_on_block and verdict == "BLOCK":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
