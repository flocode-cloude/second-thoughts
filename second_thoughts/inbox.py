"""The inbox: every report waits here until the sorter handles it. This does not change the memory itself."""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .keys import Key
from .lock import file_lock
from .store import Store
from .search import _stem, _words

log = logging.getLogger("second-thoughts")

LIMITS = {"text": 20_000, "proof": 8_000, "quote": 4_000}
SECRET = re.compile(r"""
    -----BEGIN[ ][A-Z ]*PRIVATE[ ]KEY | \bsk-[\w-]{16,} | \bsbp_\w{20,} | \bsb_secret_[\w-]{8,} | \bre_\w{16,}
  | \bgh[opsur]_\w{20,} | \bgithub_pat_\w{20,} | \beyJ[\w-]{15,}\.[\w-]{15,} | \b\d{8,10}:AA[\w-]{30,}
  | \bAIza[\w-]{30,} | \bAKIA[A-Z0-9]{16} | \bst_[\w-]{30,} | \bxox[abprs]-[\w-]{10,}
  | (?i:passwor[td]|password|kennwort|api[-_ ]?key|secret|token)[\"'`*]*\s*(?:[:=]|\b(?:is|ist|lautet)\b)\s*[\"'`*]*(?=[^\s\"'`*]*\d)[^\s\"'`*]{8,}
""", re.X)
_ID = re.compile(r"(?P<k>[a-z0-9/-]+)@(?P<f>[0-9]{1,6})")


class Refused(ValueError):
    """The report was not accepted. The text goes to the agent."""


@dataclass
class Report:
    id: str
    received: str
    sender: str
    source: str            # classified by the server
    from_owner: bool     # literal words of the owner, sent through one of their keys
    observed_on: str
    text: str
    area: str = ""      # empty = not assigned to an area yet
    proof: str = ""
    quote: str = ""
    replaces: str = ""
    state: str = "open"  # open, stuck (the sorter could not handle it) or done
    result: list[str] = field(default_factory=list)
    from_web: bool = False  # the sender has web access, whatever it gives as proof


OLD_NOTES = "Old notes:"  # the proof starts like this when notes are imported. An old note proves nothing.


def classify(s: Key, proof: str, quote: str) -> tuple[str, bool]:
    only_link = bool(re.fullmatch(r"https?://\S+", proof))
    if s.web:
        return ("web" if re.search(r"https?://\S+", proof) else "guess"), False
    from_owner = s.owner and bool(quote)
    if proof and not proof.startswith(OLD_NOTES):
        return ("web" if only_link and not from_owner else "owner" if only_link else "checked"), from_owner
    return ("owner" if from_owner else "guess"), from_owner


class Inbox:
    def __init__(self, repo: str | Path, store: Store):
        self.repo, self.folder, self.store = Path(repo), Path(repo) / "inbox", store
        self.folder.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, tuple[int, Report]] = {}

    def open_reports(self) -> list[Report]:
        new = {}
        for d in sorted(self.folder.glob("*.json")):
            when = d.stat().st_mtime_ns
            old = self._cache.get(d.name)
            try:
                new[d.name] = old if old and old[0] == when else (when, Report(**json.loads(d.read_text(encoding="utf-8"))))
            except (ValueError, TypeError) as e:
                log.error("Report not readable: %s (%s)", d.name, type(e).__name__)
        self._cache = new
        return [m for _, m in new.values() if m.state in ("open", "stuck")]

    def may_read(self, s: Key, m: Report) -> bool:
        """Without an area, only the sender and keys with full access see it."""
        if m.area:
            return self.store.may_read(s, m.area)
        return m.sender == s.name or (s.full and s.areas is None)

    def visible(self, s: Key, area: str | None = None) -> list[Report]:
        return [m for m in self.open_reports() if self.may_read(s, m) and (area is None or m.area == area)]

    def matching(self, s: Key, query: str, area: str | None = None) -> list[Report]:
        w = {_stem(x) for x in _words(query)}
        needed = min(2, len(w))
        out = []
        for m in self.visible(s, area):
            text = f"{m.area} {m.text}".lower()
            if needed and sum(x in text for x in w) >= needed:
                out.append(m)
        return out

    def report(self, s: Key, text: str, area: str = "", proof: str = "", quote: str = "",
               replaces: str = "", observed_on: str = "", now: datetime | None = None,
               before: Callable[[Report], None] | None = None) -> Report:
        """before is called with the finished report right before it is stored, and may refuse it."""
        now = now or datetime.now().astimezone()
        text, area, proof, quote, replaces, observed_on = (
            x.strip() for x in (text, area, proof, quote, replaces, observed_on))
        if not text:
            raise Refused("The text is missing.")
        for name, value in (("text", text), ("proof", proof), ("quote", quote)):
            if len(value) > LIMITS[name]:
                raise Refused(f"{name} is too long, at most {LIMITS[name]} characters.")
        if any(SECRET.search(x) for x in (text, proof, quote)):
            raise Refused("This looks like a password or key. Please report it without the secret "
                            "and only name the place where it is kept.")
        if replaces:
            t = _ID.fullmatch(replaces)
            old = self.store.fetch(s, t["k"]) if t else None
            if not old:
                raise Refused(f"replaces: {replaces!r} not found. Expected id@version.")
            if old.version != int(t["f"]):
                raise Refused(f"replaces: the current version is {old.id}@{old.version}. Please read it again first.")
            own = old.id.split("/")[0]
            if area and area != own:
                raise Refused(f"replaces belongs to the area {own}, not to {area}.")
            area = own
        if area and not self.store.may_read(s, area):
            raise Refused(f"Area {area!r} not found. When in doubt, leave it out.")
        if observed_on:
            try:
                tag = datetime.strptime(observed_on, "%Y-%m-%d").date()
            except ValueError:
                raise Refused("observed_on: please use YYYY-MM-DD.") from None
            if tag > (now + timedelta(days=1)).date():
                raise Refused("observed_on is in the future.")
            observed_on = tag.isoformat()
        for m in self.open_reports():
            if (m.sender, m.text, m.proof, m.quote, m.replaces, m.area) == (
                    s.name, text, proof, quote, replaces, area):
                return m
        start = f"{now:%Y-%m-%d}-{s.name}-"
        # The part after the name has no hyphens, otherwise similar names would count too
        if sum(re.fullmatch(re.escape(start) + r"[0-9a-f]{8}\.json", d.name) is not None
               for d in self.folder.rglob("*.json")) >= s.limit:
            raise Refused(f"daily limit of {s.limit} reports reached.")
        source, from_owner = classify(s, proof, quote)
        m = Report(f"inbox/{start}{secrets.token_hex(4)}", now.isoformat(timespec="seconds"), s.name, source,
                    from_owner, observed_on or f"{now:%Y-%m-%d}", text, area, proof, quote, replaces, from_web=s.web)
        if before:
            before(m)
        self._store(m, f"Report from {s.name}")
        return m

    def stuck(self, m: Report, reason: str) -> None:
        m.state, m.result = "stuck", [reason[:500]]
        self._store(m, f"{m.id}: the sorter could not handle it")

    def done(self, id: str) -> Report | None:
        name = id.removeprefix("inbox/")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[a-z0-9-]+", name):
            return None
        for d in (self.folder / "done").glob(f"*/{name}.json"):
            return Report(**json.loads(d.read_text(encoding="utf-8")))
        return None

    def _store(self, m: Report, subject: str) -> None:
        target = self.repo / f"{m.id}.json"
        beside = target.with_suffix(".new")
        with file_lock(self.repo):
            with open(beside, "w", encoding="utf-8") as f:
                json.dump(asdict(m), f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(beside, target)
            self._commit(target, subject)

    def _commit(self, file: Path, subject: str) -> None:
        """One git commit per change. If it fails, the report is kept anyway."""
        if not (self.repo / ".git").exists():
            return
        name = str(file.relative_to(self.repo))
        for command in (["add", "--", name], ["commit", "-q", "-m", subject, "--", name]):
            r = subprocess.run(["git", "-C", str(self.repo), *command], capture_output=True, text=True, timeout=30)
            if r.returncode:
                log.error("Git %s failed: %s", command[0], r.stderr.strip()[:300])
                return
