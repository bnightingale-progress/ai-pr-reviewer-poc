---
applyTo: "src/app/auth.py"
severity: block
min_tier: tier3
---

# Authentication & Authorization Security Rules

- Any change to authentication, token validation, or privilege checks is high-risk and requires human approval (Tier 3).
- Always use constant-time comparison (`hmac.compare_digest`) for secret or token checks.
- Never log raw tokens, passwords, or secrets.
