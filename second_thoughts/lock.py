"""Server, backup and undo write to the same git folder. Here one waits for the other."""
from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def file_lock(repo: Path) -> Iterator[None]:
    git = Path(repo) / ".git"
    if not git.is_dir():
        yield
        return
    with open(git / "second-thoughts.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield
