---
applyTo: "frontend/**"
severity: block
---

# Frontend Accessibility & Clarity Rules

- Every interactive control (`<button>`, `<input>`, `<select>`) must have a clear visible label or `aria-label`.
- Non-submit buttons inside a `<form>` must explicitly specify `type="button"` so they do not accidentally submit the form.
- Destructive actions (delete, clear all) must clearly describe what will be removed.
