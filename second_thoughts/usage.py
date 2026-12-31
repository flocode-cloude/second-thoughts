"""Counts which entries the agents really use. The memory itself does not change.

Per entry and agent key there are two counters, each with the day it last went up: read (opened on purpose, also as a
project status) and found (only showed up in a search). Locked areas are never counted, not even without a name.
The file behind this is only a helper: if it is missing, counting starts again. It is written now and then, not on every call.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Iterable
from datetime import date
from pathlib import Path

log = logging.getLogger("second-thoughts")
WRITE_AFTER = 30  # seconds. That much counting is lost at most if the machine loses power


class Usage:
    def __init__(self, file: str | Path | None = None):
        self.file, self._lock = Path(file) if file else None, threading.Lock()
        self.since = date.today().isoformat()
        self.entries: dict[str, dict[str, list]] = {}  # id -> key name -> [read, last read, found, last found]
        self._timer: threading.Timer | None = None
        if self.file and self.file.exists():
            try:
                d = json.loads(self.file.read_text(encoding="utf-8"))
                since = date.fromisoformat(d["since"]).isoformat()
                self.entries = {str(k): {str(n): [int(r), str(rd), int(f), str(fd)] for n, (r, rd, f, fd) in v.items()}
                                for k, v in d["entries"].items()}
                self.since = since
            except (ValueError, TypeError, KeyError, AttributeError) as e:
                log.error("Usage file not readable, counting starts again (%s)", type(e).__name__)

    def count(self, name: str, read: Iterable[str] = (), found: Iterable[str] = ()) -> None:
        """One call by the agent with this name. Every id counts once per call."""
        today = date.today().isoformat()
        with self._lock:
            for ids, i in ((set(read), 0), (set(found), 2)):
                for k in ids:
                    c = self.entries.setdefault(k, {}).setdefault(name, [0, "", 0, ""])
                    c[i], c[i + 1] = c[i] + 1, today
            if self.file and self._timer is None and (read or found):
                self._timer = threading.Timer(WRITE_AFTER, self.save)
                self._timer.daemon = True
                self._timer.start()

    def all(self) -> dict[str, dict[str, list]]:
        with self._lock:
            return {k: {n: list(c) for n, c in v.items()} for k, v in self.entries.items()}

    def save(self) -> None:
        """Never raises: counting is not worth an error."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = None
            if not self.file:
                return
            try:
                beside = self.file.with_suffix(".new")
                beside.write_text(json.dumps({"since": self.since, "entries": self.entries}, ensure_ascii=False, indent=1), encoding="utf-8")
                os.replace(beside, self.file)
            except OSError as e:
                log.error("Usage could not be saved (%s)", type(e).__name__)
