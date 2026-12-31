"""Works through the inbox, one report after the other. Runs as its own thread inside the server."""
from __future__ import annotations

import logging
import threading
from collections import Counter
from contextlib import AbstractContextManager
from datetime import date

from .consistency import Consistency
from .inbox import Inbox
from .model import ModelError
from .writer import Unusable
from .sorter import Sorter
from .titles import Titles

log = logging.getLogger("second-thoughts")

PAUSE, PAUSE_MAX = 60, 3600
TITLES_PER_DAY = 40  # calls, one is enough for many titles


class Worker(threading.Thread):
    def __init__(self, inbox: Inbox, sorter: Sorter, lock: AbstractContextManager, limit: int = 200,
                 consistency: Consistency | None = None, titles: Titles | None = None):
        super().__init__(name="sorter", daemon=True)
        self.inbox, self.sorter, self.lock, self.limit = inbox, sorter, lock, limit
        self.consistency, self.titles = consistency, titles
        self.alarm = threading.Event()
        self.problem = ""
        self.failures: Counter[str] = Counter()
        self._today: tuple[date, int] = (date.today(), 0)
        self._compared: tuple[date, int] = (date.today(), 0)
        self._titled: tuple[date, int] = (date.today(), 0)

    def step(self) -> bool:
        """Handles one report. False means there is nothing to do right now."""
        with self.lock:
            pending = [m for m in self.inbox.open_reports() if m.state == "open"]
        if not pending:
            return self._compare()
        if self._today[0] != date.today():
            self._today = (date.today(), 0)
        if self._today[1] >= self.limit:
            self.problem = f"daily limit of {self.limit} reports reached, {len(pending)} waiting"
            return False
        # A report that keeps failing must not hold up the others
        m = min(pending, key=lambda m: (self.failures[m.id], m.received, m.id))
        self._today = (self._today[0], self._today[1] + 1)
        try:
            result = self.sorter.sort(m)
        except Unusable as e:
            with self.lock:
                self.inbox.stuck(m, str(e))
            log.warning("%s is stuck", m.id)  # the reason may quote content, it is only stored with the report
            return True
        except Exception:
            self.failures[m.id] += 1
            raise
        self.failures.pop(m.id, None)
        self.problem = ""
        log.info("%s sorted: %s", m.id, ", ".join(x.split(":")[0].split(",")[0] for x in result))  # never the content
        return True

    def _compare(self) -> bool:
        """Only once the inbox is empty. Has its own daily limit of the same size."""
        if self._compared[0] != date.today():
            self._compared = (date.today(), 0)
        if not self.consistency or self._compared[1] >= self.limit:
            self.problem = ""
            return self._make_titles()
        more_to_do = self.consistency.step()
        self.problem = ""
        if more_to_do:
            self._compared = (self._compared[0], self._compared[1] + 1)
            log.info("Consistency: %d outdated passages", len(self.consistency.passages))
        return more_to_do or self._make_titles()

    def _make_titles(self) -> bool:
        """Last of all, short titles for the web view. They are the least urgent."""
        if self._titled[0] != date.today():
            self._titled = (date.today(), 0)
        if not self.titles or self._titled[1] >= TITLES_PER_DAY or not self.titles.step():
            return False
        self._titled = (self._titled[0], self._titled[1] + 1)
        return True

    def run(self) -> None:
        pause = PAUSE
        while True:
            try:
                while self.step():
                    pause = PAUSE
                wait_for = 30  # importing notes adds reports without ringing the alarm
            except ModelError as e:
                self.problem = f"no answer from the model ({str(e)[:150]})"
                log.warning("Sorter paused for %d s: %s", pause, e)
                wait_for, pause = pause, min(pause * 2, PAUSE_MAX)
            except Exception as e:  # the thread must never die, or everything would pile up unnoticed
                self.problem = f"error {type(e).__name__}, see the log"
                log.exception("Sorter: unexpected error")
                wait_for, pause = pause, min(pause * 2, PAUSE_MAX)
            # While there is a problem, waking up does not help. Otherwise every new report would knock again at once
            if self.problem:
                threading.Event().wait(wait_for)
            else:
                self.alarm.wait(wait_for)
            self.alarm.clear()
