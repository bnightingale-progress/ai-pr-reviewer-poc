# AI PR Reviewer PoC

Personal sandbox repository for testing multi-lane AI Pull Request (PR) reviewers powered by GitHub Copilot CLI and your personal Copilot credits.

## Specialist review lanes + Captain

Every non-draft PR runs `pytest` plus 5 parallel specialist lanes, each posting **one sticky comment** (updated in place on each push) with a top-line `PASS`, `BLOCK`, or `skipped` verdict. Once tests and all 5 lanes finish, the **Captain** job runs:

1. **8 hard deterministic gates (pure Python):** open non-draft PR targeting `main`, no merge conflicts, no `hold`/`do-not-merge` label, no human change request, diff <= 400 lines and <= 10 files, touches no protected paths (`.github/workflows/`, `.github/scripts/`, `.github/reviewers/`), `pytest` passed, and all 5 `github-actions[bot]` lane comments match the exact current commit SHA with `PASS` or `SKIPPED`.
2. **Captain AI decider (`gpt-6-luna`):** reads the diff + all 5 lane reports and estimates defect risk. Only if `DECISION: APPROVE` and `RISK_PERCENT <= 15`, it submits an official GitHub approval review and squash-merges the PR (pinned to the reviewed commit SHA). Otherwise it escalates to a human with the exact gate breakdown.

| Lane | Model | Focus | Scope gate |
|---|---|---|---|
| **First Principles** | `gpt-6-luna` | Challenges premise, checks new fields/functions have real consumers | All PRs |
| **Design** | `claude-haiku-5.5` | Architecture, boundaries, failure modes, reversibility | All PRs |
| **UX** | `gpt-6-luna` | Copy clarity, accessibility, user flows | Only runs if `frontend/` changed (otherwise skips with 0 credits) |
| **Code Review (Luna)** | `gpt-6-luna` | Line-level logic bugs, edge cases, security | All PRs |
| **Code Review (Haiku)** | `claude-haiku-5.5` | Independent second-opinion line-level bug review | All PRs |

Prompts live in `.github/reviewers/*.md` and can be customized freely.

## One-time setup (uses your personal Copilot credits)

1. Create a **fine-grained Personal Access Token (PAT)** at https://github.com/settings/personal-access-tokens/new:
   - **Resource owner:** your personal account (`bnightingale-progress`)
   - **Account permissions -> Copilot Requests:** `Read`
   - No repository permissions are needed (GitHub's built-in `GITHUB_TOKEN` handles PR comments).
2. Save it as a secret on this repository:
   ```bash
   gh secret set COPILOT_GITHUB_TOKEN --repo bnightingale-progress/ai-pr-reviewer-poc
   ```
3. Trigger a review on any PR:
   - Push a commit / mark a PR ready for review, **or**
   - Run manually from the Actions tab or terminal:
     ```bash
     gh workflow run ai-pr-review.yaml --repo bnightingale-progress/ai-pr-reviewer-poc -f pr_number=1
     ```

## Swapping models

Edit the `model:` fields in `.github/workflows/ai-pr-review.yaml` (for example, `gpt-6-luna`, `claude-haiku-5.5`, `mai-code-1.1-flash`, `claude-sonnet-5.5`, `claude-opus-5.5`, `gpt-6.2-sol`).
