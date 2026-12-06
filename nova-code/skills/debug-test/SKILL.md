---
name: debug-test
description: Systematically debug a failing test or error. Reproduce first, form a hypothesis, isolate the cause, fix, then verify. Use when tests fail or something errors out.
---

# Debug & Test Fixing

Debug methodically — never guess-and-patch. A patch that makes the symptom
disappear without fixing the cause just hides the bug.

## Process

1. **Reproduce.** Run the failing test / command yourself. Capture the exact
   error, stack trace, and inputs. If you cannot reproduce it, say so and
   ask what command triggers it — do not "fix" blindly.
2. **Localize.** Read the error message top-to-bottom. Identify the exact
   file and line. Trace backward: what called this? What state produced the
   bad value?
3. **Form one hypothesis.** State it clearly in one sentence before changing
   code: "X is happening because Y." Then test that hypothesis (add a
   temporary print/log, or write a focused test).
4. **Fix the cause.** Address the root cause, not the symptom. If the fix
   touches shared code, check callers for breakage.
5. **Verify the fix.** Re-run the failing test. Then run the *full* relevant
   suite (and the whole suite if fast) to confirm nothing regressed.
6. **Clean up.** Remove any temporary debug code, prints, or throwaway tests.

## Output

- What the error was (1-2 lines)
- Root cause (1-2 lines)
- The fix (what changed and why)
- Verification (which commands you ran, what they output)

Never claim a fix works without showing the verification output.
