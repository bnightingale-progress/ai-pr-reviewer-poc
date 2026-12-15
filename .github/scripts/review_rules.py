"""Declarative tiering, path-based lane routing, and applyTo instruction loader."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

TIER_RANK = {"tier1": 1, "tier2": 2, "tier3": 3}


@dataclass(frozen=True)
class InstructionRule:
    path: str
    apply_to: tuple[str, ...]
    severity: str
    lane: str | None
    min_tier: str | None
    body: str


@dataclass(frozen=True)
class TierDecision:
    tier: str
    label: str
    action: str  # "merge", "approve", or "escalate"
    reasons: tuple[str, ...]
    max_risk_percent: int


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    pattern = pattern.strip().removeprefix("./")
    out: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        if pattern[i : i + 3] == "**/":
            out.append("(?:.+/)?")
            i += 3
        elif pattern[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def glob_match(path: str, pattern: str) -> bool:
    normalized = path.strip().removeprefix("./")
    return bool(_glob_to_regex(pattern).match(normalized))


def matches_any_glob(path: str, patterns: list[str] | tuple[str, ...]) -> bool:
    return any(glob_match(path, pattern) for pattern in patterns if pattern)


def load_review_rules(rules_path: Path) -> dict[str, Any]:
    data = yaml.safe_load(rules_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {rules_path}")
    return data


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            meta = yaml.safe_load("\n".join(lines[1:idx])) or {}
            body = "\n".join(lines[idx + 1 :]).strip()
            return (meta if isinstance(meta, dict) else {}), body
    return {}, text.strip()


def load_matching_instructions(
    instructions_dir: Path,
    changed_files: list[str],
    *,
    lane: str | None = None,
) -> list[InstructionRule]:
    if not instructions_dir.is_dir():
        return []
    matched: list[InstructionRule] = []
    for path in sorted(instructions_dir.glob("*.instructions.md")):
        meta, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
        raw_apply = meta.get("applyTo")
        if isinstance(raw_apply, str):
            patterns = tuple(part.strip() for part in raw_apply.split(",") if part.strip())
        elif isinstance(raw_apply, list):
            patterns = tuple(str(part).strip() for part in raw_apply if str(part).strip())
        else:
            continue

        rule_lane = str(meta["lane"]).strip() if meta.get("lane") else None
        if lane is not None and rule_lane is not None and rule_lane != lane:
            continue

        if any(matches_any_glob(changed, patterns) for changed in changed_files):
            min_tier = str(meta["min_tier"]).strip().lower() if meta.get("min_tier") else None
            matched.append(
                InstructionRule(
                    path=path.name,
                    apply_to=patterns,
                    severity=str(meta.get("severity") or "warn").strip().lower(),
                    lane=rule_lane,
                    min_tier=min_tier if min_tier in TIER_RANK else None,
                    body=body,
                )
            )
    return matched


def lane_should_run(rules: dict[str, Any], lane: str, changed_files: list[str]) -> tuple[bool, list[str]]:
    lanes_cfg = rules.get("lanes") or {}
    lane_cfg = lanes_cfg.get(lane) or {}
    patterns = [str(p) for p in (lane_cfg.get("paths") or ["**"])]
    if not changed_files:
        return False, patterns
    should_run = any(matches_any_glob(path, patterns) for path in changed_files)
    return should_run, patterns


def classify_pr_tier(
    rules: dict[str, Any],
    changed_files: list[str],
    matched_instructions: list[InstructionRule],
) -> TierDecision:
    tiers_cfg = rules.get("tiers") or {}
    default_tier = str(rules.get("default_tier") or "tier2").lower()
    if default_tier not in TIER_RANK:
        default_tier = "tier2"

    chosen_tier = "tier1" if changed_files else default_tier
    reasons: list[str] = []

    def _raise_tier(candidate: str, reason: str) -> None:
        nonlocal chosen_tier
        if TIER_RANK[candidate] > TIER_RANK[chosen_tier]:
            chosen_tier = candidate
        reasons.append(reason)

    for changed in changed_files:
        file_tier: str | None = None
        for tier_name in ("tier3", "tier2", "tier1"):
            tier_patterns = [str(p) for p in ((tiers_cfg.get(tier_name) or {}).get("paths") or [])]
            if matches_any_glob(changed, tier_patterns):
                file_tier = tier_name
                break
        if file_tier is None:
            file_tier = default_tier
            _raise_tier(file_tier, f"`{changed}` -> default `{file_tier}`")
        elif TIER_RANK[file_tier] >= TIER_RANK[chosen_tier]:
            _raise_tier(file_tier, f"`{changed}` -> `{file_tier}`")

    for rule in matched_instructions:
        if rule.min_tier and TIER_RANK[rule.min_tier] >= TIER_RANK[chosen_tier]:
            _raise_tier(rule.min_tier, f"`{rule.path}` enforces `min_tier: {rule.min_tier}`")

    tier_cfg = tiers_cfg.get(chosen_tier) or {}
    label = str(tier_cfg.get("label") or chosen_tier)
    action = str(tier_cfg.get("captain_action") or "escalate").lower()
    if action == "merge" and not bool(rules.get("auto_merge_enabled", True)):
        action = "approve"
        reasons.append("auto_merge_enabled=false downgraded merge -> approve")

    max_risk = int(rules.get("max_risk_percent") or 15)
    # Keep only the highest-tier reasons so the report stays crisp.
    top_reasons = tuple(dict.fromkeys(reasons[:6]))
    return TierDecision(
        tier=chosen_tier,
        label=label,
        action=action,
        reasons=top_reasons,
        max_risk_percent=max_risk,
    )
