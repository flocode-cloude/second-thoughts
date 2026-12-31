"""Shows and undoes changes to the memory.

python -m second_thoughts.history            the latest changes
python -m second_thoughts.history undo <n>   takes back the change with this number
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from .lock import file_lock
from .settings import path_setting


def git(repo: Path, *b: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *b], check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def history(repo: Path, count: int = 15) -> str:
    """The latest changes to the memory itself, newest first."""
    return git(repo, "log", f"-{count}", "--format=%h  %ad  %s", "--date=format:%Y-%m-%d %H:%M", "--", "memory")


def undo_commit(repo: Path, commit: str) -> str:
    """Undoes exactly one change to the memory. The report itself stays done."""
    if not re.fullmatch(r"HEAD|[0-9a-f]{4,64}", commit):  # never an option for git
        raise RuntimeError("This is not the number of a commit")
    with file_lock(repo):
        if git(repo, "status", "--porcelain"):
            raise RuntimeError("There are changes that have not been committed yet, please try again in a moment")
        if not git(repo, "show", "--format=", "--name-only", commit, "--", "memory"):
            raise RuntimeError("This commit did not change the memory")
        try:
            git(repo, "revert", "--no-commit", commit)
        except subprocess.CalledProcessError:
            git(repo, "reset", "--hard", "HEAD")
            raise RuntimeError("The same place was changed again later, please undo the newer change first") from None
        git(repo, "reset", "-q", "HEAD", "--", "inbox")
        git(repo, "checkout", "--", "inbox")
        git(repo, "clean", "-fdq", "--", "inbox")
        git(repo, "add", "-A", "--", "memory")
        git(repo, "commit", "-q", "-m", f"Undone: {git(repo, 'log', '-1', '--format=%s', commit)}"[:200])
        return git(repo, "rev-parse", "--short", "HEAD")


if __name__ == "__main__":
    os.umask(0o077)
    repo = path_setting("SECOND_THOUGHTS_DATA")
    if sys.argv[1:2] == ["undo"] and len(sys.argv) == 3:
        try:
            print("undone, new commit", undo_commit(repo, sys.argv[2]))
        except (RuntimeError, subprocess.CalledProcessError) as e:
            sys.exit(f"Not undone: {e}")
    else:
        print(history(repo))
