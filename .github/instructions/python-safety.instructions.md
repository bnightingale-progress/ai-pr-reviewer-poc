---
applyTo: "src/**/*.py"
severity: block
---

# Python Safety Rules

- Never mutate a dictionary or set while iterating over it directly.
- Validate user-supplied inputs at service boundaries and raise explicit `ValueError` or `KeyError` exceptions.
- Every new public method or behavior change in `src/` must have a unit test in `tests/`.
