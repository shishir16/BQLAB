"""Read-only Git details for a workspace folder."""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass(frozen=True)
class GitInfo:
    is_repo: bool = False
    root: str = ""
    branch: str = ""
    remote_name: str = ""
    remote_url: str = ""
    dirty_count: int = 0
    error: str = ""

    def summary(self) -> str:
        if self.error and not self.is_repo:
            return self.error
        if not self.is_repo:
            return (
                "This folder is not a Git repository. "
                "In the terminal: git init, then git remote add origin <url>."
            )
        lines = [f"Branch {self.branch}" if self.branch else "Detached HEAD"]
        if self.remote_url:
            name = self.remote_name or "remote"
            lines.append(f"Remote {name}: {self.remote_url}")
        else:
            lines.append("No remote is configured. In the terminal: git remote add origin <url>.")
        if self.dirty_count == 0:
            lines.append("Working tree clean")
        elif self.dirty_count == 1:
            lines.append("1 uncommitted change")
        else:
            lines.append(f"{self.dirty_count} uncommitted changes")
        return "\n".join(lines)


def inspect_git(path: str | Path) -> GitInfo:
    """Return branch, remote, and dirty-file count. Does not change the repository."""
    folder = Path(path)
    if not folder.is_dir():
        return GitInfo(error="The workspace folder is not available.")
    if shutil.which("git") is None:
        return GitInfo(error="Git is not installed or not on PATH. Install Git, then reopen the workspace.")
    try:
        inside = _git(folder, "rev-parse", "--is-inside-work-tree")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitInfo(error=f"Git could not be run: {exc}")
    if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        return GitInfo(is_repo=False)
    try:
        root = _git(folder, "rev-parse", "--show-toplevel").stdout.strip()
        branch = _git(folder, "branch", "--show-current").stdout.strip()
        remotes = [line.strip() for line in _git(folder, "remote").stdout.splitlines() if line.strip()]
        remote_name = "origin" if "origin" in remotes else (remotes[0] if remotes else "")
        remote_url = ""
        if remote_name:
            remote_url = _git(folder, "remote", "get-url", remote_name).stdout.strip()
        status = _git(folder, "status", "--porcelain")
        dirty = len([line for line in status.stdout.splitlines() if line.strip()])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return GitInfo(is_repo=True, error=f"Git status failed: {exc}")
    return GitInfo(
        is_repo=True,
        root=root,
        branch=branch,
        remote_name=remote_name,
        remote_url=remote_url,
        dirty_count=dirty,
    )


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
        check=False,
        creationflags=_NO_WINDOW,
    )
