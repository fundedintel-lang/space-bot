"""Auto-verification: after code changes, automatically run relevant tests
and feed results back to the model so it can iterate until passing.

This is a power multiplier: instead of the user saying "run tests and fix",
the agent detects changes, finds relevant tests, runs them, and iterates.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from dataclasses import dataclass, field


# Test file name patterns the agent recognises.
TEST_PATTERNS = (
    "test_", "_test.py", "test.py", "_test.go", "_test.js",
    "_test.ts", "_test.rb", "_test.rs", ".test.js", ".test.ts",
    "_spec.js", "_spec.ts", "test_*.py",
)

# Test runner commands the agent will try, in order.
TEST_RUNNERS = (
    "pytest", "python3 -m pytest", "python -m pytest",
    "go test", "cargo test", "npm test", "npx jest",
    "ruby -Itest", "dotnet test",
)


@dataclass
class VerificationResult:
    """Outcome of a test run."""
    ran: bool = False
    runner: str = ""
    returncode: int = -1
    output: str = ""
    passed: bool = False
    files_checked: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if not self.ran:
            return "No tests detected or runner unavailable."
        status = "PASS" if self.passed else "FAIL"
        lines = [f"Verification [{self.runner}]: {status} (exit {self.returncode})"]
        if self.output:
            # keep output manageable — last 40 lines
            tail = self.output.strip().splitlines()[-40:]
            lines.append("```")
            lines.extend(tail)
            lines.append("```")
        return "\n".join(lines)


def find_test_files(workspace: Path, changed_files: list[str] | None = None) -> list[Path]:
    """Find test files in the workspace, optionally scoped to changed files.

    If changed_files is given, only return tests whose name relates to a
    changed file (e.g. test_agent.py relates to agent.py).
    """
    ws = Path(workspace)
    tests: list[Path] = []
    for pattern in ("**/test_*.py", "**/*_test.py", "**/*.test.js",
                     "**/*.test.ts", "**/*_spec.js", "**/*_spec.ts",
                     "**/test_*.go", "**/test_*.rs"):
        tests.extend(ws.glob(pattern))
    # de-duplicate
    seen = set()
    unique = []
    for t in tests:
        if str(t) not in seen and ".git" not in str(t) and "node_modules" not in str(t):
            seen.add(str(t))
            unique.append(t)
    if not changed_files:
        return unique
    # scope to changed files: match by stem
    wanted_stems = set()
    for cf in changed_files:
        wanted_stems.add(Path(cf).stem)
    scoped = [t for t in unique
              if any(s in t.name for s in wanted_stems)]
    return scoped if scoped else unique


def detect_runner(workspace: Path) -> str:
    """Detect which test runner is available in the workspace."""
    ws = Path(workspace)
    # project-level config hints
    runners_to_check = list(TEST_RUNNERS)
    for marker, runner in [
        ("pytest.ini", "python3 -m pytest"),
        ("pyproject.toml", "python3 -m pytest"),
        ("setup.cfg", "python3 -m pytest"),
        ("tox.ini", "python3 -m pytest"),
        ("go.mod", "go test"),
        ("Cargo.toml", "cargo test"),
        ("package.json", "npm test"),
        ("jest.config.js", "npx jest"),
    ]:
        if (ws / marker).exists():
            runners_to_check = [runner] + runners_to_check
            break
    for runner in runners_to_check:
        cmd = runner.split()[0]
        try:
            subprocess.run(["which", cmd], capture_output=True,
                           text=True, timeout=5)
            if subprocess.run(["which", cmd], capture_output=True,
                              text=True, timeout=5).returncode == 0:
                return runner
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return ""


def run_tests(workspace: Path, runner: str = "",
              timeout: int = 120) -> VerificationResult:
    """Run the test suite in the workspace and return the result."""
    ws = Path(workspace)
    result = VerificationResult()
    if not runner:
        runner = detect_runner(ws)
    if not runner:
        result.output = "No test runner detected."
        return result
    result.runner = runner
    try:
        proc = subprocess.run(
            runner, shell=True, capture_output=True, text=True,
            timeout=timeout, cwd=str(ws),
        )
        result.ran = True
        result.returncode = proc.returncode
        result.output = (proc.stdout or "") + (proc.stderr or "")
        result.passed = proc.returncode == 0
    except subprocess.TimeoutExpired:
        result.ran = True
        result.returncode = -1
        result.output = f"Test run timed out after {timeout}s."
    except Exception as exc:
        result.ran = True
        result.returncode = -1
        result.output = f"Test run error: {exc}"
    return result


def verify_after_changes(workspace: Path, changed_files: list[str] | None = None,
                         timeout: int = 120) -> VerificationResult:
    """High-level: find tests, pick a runner, run, return result."""
    tests = find_test_files(workspace, changed_files)
    result = VerificationResult(files_checked=[str(t) for t in tests])
    if not tests:
        result.output = "No test files found in workspace."
        return result
    runner = detect_runner(workspace)
    return run_tests(workspace, runner=runner, timeout=timeout)
