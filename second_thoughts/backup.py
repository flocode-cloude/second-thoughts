"""Pushes memory and inbox to a private git repository. Runs every hour as second-thoughts-backup.timer.

The marker is only renewed when everything has really arrived. If it is missing for too long, status() warns.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .inbox import SECRET
from .settings import path_setting
from .lock import file_lock


def git(repo: Path, *command: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *command], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f"git {command[0]}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def back_up(repo: Path, marker: Path) -> str:
    with file_lock(repo):
        git(repo, "add", "-A")
        if git(repo, "status", "--porcelain"):
            git(repo, "commit", "-q", "-m", "Added during backup")
        for name in git(repo, "ls-files", "-z").split("\0"):
            if name and SECRET.search((repo / name).read_text(encoding="utf-8", errors="replace")):
                raise RuntimeError(f"Looks like a key, nothing was pushed: {name}")
        here = git(repo, "rev-parse", "HEAD")
    # Pushing takes a while and the server may keep writing. That is why exactly this commit is pushed, not HEAD.
    git(repo, "push", "-q", "origin", f"{here}:refs/heads/main")
    there = git(repo, "ls-remote", "origin", "refs/heads/main").split("\t")[0]
    if here != there:
        raise RuntimeError("The remote repository has a different state than this server")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(here + "\n")
    return here


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print("backed up:", back_up(path_setting("SECOND_THOUGHTS_DATA"), path_setting("SECOND_THOUGHTS_BACKUP"))[:10])
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        sys.exit(f"Backup failed: {e}")
