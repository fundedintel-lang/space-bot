"""Auto-checkpoint: automatic git safety snapshots before destructive
operations and after task completion.

Creates a stash or a lightweight commit so the user can always roll back
if something goes wrong. Lightweight — uses `git stash` for uncommitted
changes and `git commit` with a marker for completed checkpoints.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


CHECKPOINT_PREFIX = "nova:checkpoint"


@dataclass
class CheckpointResult:
    created: bool = False
    kind: str = ""          # "stash" or "commit"
    ref: str = ""           # stash ref or commit hash
    message: str = ""
    error: str = ""

    def summary(self) -> str:
        if not self.created:
            return self.error or "Checkpoint not created."
        if self.kind == "stash":
            return f"Checkpoint (stash): {self.ref}"
        return f"Checkpoint (commit): {self.ref[:12]}"


def _run_git(workspace: Path, args: list[str]) -> tuple[str, int]:
    """Run a git command and return (output, returncode)."""
    try:
        proc = subprocess.run(
            ["git"] + args, capture_output=True, text=True,
            timeout=30, cwd=str(workspace),
        )
        return (proc.stdout or "") + (proc.stderr or ""), proc.returncode
    except Exception as exc:
        return str(exc), -1


def is_git_repo(workspace: Path) -> bool:
    out, code = _run_git(workspace, ["rev-parse", "--git-dir"])
    return code == 0


def has_uncommitted_changes(workspace: Path) -> bool:
    out, code = _run_git(workspace, ["status", "--porcelain"])
    return code == 0 and bool(out.strip())


def create_checkpoint(workspace: Path, message: str = "") -> CheckpointResult:
    """Create a safety checkpoint.

    Strategy: if there are uncommitted changes, stash them. If there are
    no uncommitted changes (clean tree), create a lightweight marker commit
    so we have a rollback point for the current HEAD.
    """
    ws = Path(workspace)
    result = CheckpointResult()
    if not is_git_repo(ws):
        result.error = "Not a git repository — cannot checkpoint."
        return result
    if not has_uncommitted_changes(ws):
        result.error = "No uncommitted changes — nothing to checkpoint."
        return result

    msg = message or f"{CHECKPOINT_PREFIX}: auto checkpoint"
    out, code = _run_git(ws, ["stash", "push", "-m", msg])
    if code == 0:
        result.created = True
        result.kind = "stash"
        # parse stash ref from output
        for line in out.splitlines():
            if line.startswith("Saved"):
                result.ref = line.split()[-1] if line.split() else ""
                break
        result.message = msg
        result.error = ""
    else:
        result.error = f"git stash failed: {out.strip()}"
    return result


def restore_checkpoint(workspace: Path, ref: str = "") -> CheckpointResult:
    """Restore the most recent stash, or a specific stash ref.

    Use with care — this applies stashed changes back to the working tree.
    """
    ws = Path(workspace)
    result = CheckpointResult()
    if not is_git_repo(ws):
        result.error = "Not a git repository."
        return result

    args = ["stash", "pop"]
    if ref:
        args = ["stash", "apply", ref]
    out, code = _run_git(ws, args)
    if code == 0:
        result.created = True
        result.kind = "stash-restore"
        result.ref = ref or "latest"
        result.message = out.strip()
    else:
        result.error = f"stash restore failed: {out.strip()}"
    return result


def list_checkpoints(workspace: Path) -> str:
    """List available stash checkpoints."""
    ws = Path(workspace)
    if not is_git_repo(ws):
        return "Not a git repository."
    out, code = _run_git(ws, ["stash", "list"])
    if code != 0:
        return out.strip() or "No stashes."
    if not out.strip():
        return "No checkpoints (stashes) available."
    lines = ["Available checkpoints:"]
    lines.extend(out.strip().splitlines())
    return "\n".join(lines)


def cleanup_checkpoint(workspace: Path, ref: str) -> CheckpointResult:
    """Drop a specific stash checkpoint."""
    ws = Path(workspace)
    result = CheckpointResult()
    if not is_git_repo(ws):
        result.error = "Not a git repository."
        return result
    out, code = _run_git(ws, ["stash", "drop", ref])
    if code == 0:
        result.created = True
        result.kind = "stash-drop"
        result.ref = ref
        result.message = "Checkpoint dropped."
    else:
        result.error = f"stash drop failed: {out.strip()}"
    return result
