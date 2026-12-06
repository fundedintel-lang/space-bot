---
name: code-review
description: Thoroughly review a file or diff for bugs, security issues, and code-quality problems before committing. Use when asked to review code or a change.
---

# Code Review

Review code the way a senior engineer would — precise, evidence-based, and
kind. Never just praise; find real problems.

## Process

1. **Understand intent.** Read the surrounding code and the change. What is
   this code *for*? A change that is correct in isolation but wrong for the
   intent is a bug.
2. **Trace data flow.** Follow inputs to outputs. Look for:
   - Unhandled / unvalidated inputs (path traversal, injection, None/NaN)
   - Off-by-one and boundary errors
   - Mutating shared state unintentionally
   - Resource leaks (open files/connections, unbounded growth)
3. **Check error handling.** Are failures caught, or do they surface as
   confusing crashes later? Are errors swallowed silently?
4. **Security lens.** Secrets in code, eval/exec of user input, unsafe
   deserialization, command injection via shell, missing authz.
5. **Consistency.** Does the new code match the conventions already in the
   file/repo (naming, error style, logging, tests)?

## Output format

Return a prioritized list. For each issue:

- **Severity:** blocker / major / minor / nit
- **Location:** file:line and the offending code
- **Problem:** one sentence on why it is wrong
- **Fix:** the concrete change (show the corrected snippet)

If the code is clean, say so explicitly and list what you checked — do not
invent issues. Confirm you actually read the file rather than guessing.
