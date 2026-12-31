"""The only way the memory changes.

The model only says how a report relates to the existing entries. What follows from that is decided by this code,
using the fixed ranking. Every report leads to exactly one git commit.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from copy import deepcopy
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .inbox import Report
from .settings import OWNER
from .format import SET_ASIDE, STATUS, Document, Entry, FormatError, Topic, render, validate
from .store import Store
from .lock import file_lock
from .search import slug

RANK = {"guess": 1, "web": 2, "owner": 3, "checked": 4}
ACTIONS = ("new", "replace", "invalid", "confirm", "unclear", "discard")
MAX_ACTIONS = 5  # actions per report
HIDDEN_PROOF = "The proof is in the report. It is locked because part of it is private."
HIDDEN_STATEMENT = "A report contradicts this. Its text is locked because part of it is private."
_WITHDRAWAL = re.compile(r"((this|that|it) )?((is|does) )?no longer (true|valid|appl(y|ies))[.!]?")


class Unusable(ValueError):
    """The model's answer does not fit. Nothing is written."""


@dataclass
class Action:
    action: str
    target: str = ""       # id, except for new and discard
    statement: str = ""
    kind: str = "fact"
    area: str = ""
    topic: str = ""      # title of an existing or new topic
    name: str = ""       # last part of the id for new entries
    also: str = ""
    reason: str = ""


def verdict(old: Entry, m: Report) -> str:
    """May this report change the entry? replace, disputed or discard."""
    older = m.observed_on < old.date
    if old.kind == "decision":
        if m.from_owner:
            return "discard" if older else "replace"
        return "discard" if m.source == "web" or older else "disputed"
    new, before = RANK[m.source], RANK[old.source]
    if older:
        return "disputed" if new > before else "discard"
    if new >= before:
        return "replace"
    return "discard" if m.source == "web" else "disputed"


def _proof(m: Report) -> str:
    word = m.quote and f"{'' if m.from_owner else 'According to the sender, '}{OWNER}: {m.quote}"
    return " ".join(" · ".join(x for x in (m.proof, word) if x).split())[:500]


class Writer:
    def __init__(self, repo: str | Path, store: Store):
        self.repo, self.store = Path(repo), store

    def apply(self, m: Report, actions: list[Action], seen: dict[str, int]) -> list[str]:
        """seen: the version of each entry as the model saw it."""
        self.store.refresh()
        if not 1 <= len(actions) <= MAX_ACTIONS:
            raise Unusable(f"Expected 1 to {MAX_ACTIONS} actions, not {len(actions)}")
        targets = [a.target for a in actions if a.target]
        if len(targets) != len(set(targets)):
            raise Unusable("Two actions for the same entry")
        topics = deepcopy(self.store.topics)
        # If part of the report touches locked areas, its quote must not become the proof of an open entry
        partly_private = self.store.locked(m.area) or any(self.store.locked(self.area(m, a)) for a in actions)
        for a in actions:
            if self.store.locked(m.area) and a.action in ("replace", "invalid", "unclear") and not self.store.locked(self.area(m, a)):
                raise Unusable(f"The report is private ({m.area}) and must not change the open entry {a.target}")
        result = [self._apply_one(topics, m, a, seen, partly_private and not self.store.locked(self.area(m, a))) for a in actions]
        changed = {p: render(t) for p, t in topics.items() if t != self.store.topics.get(p)}
        self._save(m, changed, result)
        self.store.refresh()
        return result

    def _apply_one(self, topics: dict[Path, Topic], m: Report, a: Action, seen: dict[str, int], hide_proof: bool = False) -> str:
        if a.action not in ACTIONS:
            raise Unusable(f"Unknown action {a.action!r}")
        a.statement = " ".join(a.statement.split())
        if a.action == "discard":
            return f"discarded: {a.reason}"
        if a.action == "new":
            return self._new(topics, m, a, hide_proof)
        topic, i = next(((t, i) for t in topics.values() for i, e in enumerate(t.entries) if e.id == a.target), (None, 0))
        if topic is None or a.target not in seen:
            raise Unusable(f"Entry {a.target!r} was not among the choices")
        old = topic.entries[i]
        if old.version != seen[a.target]:
            raise Unusable(f"{a.target} has changed in the meantime")
        new = deepcopy(old)
        new.version += 1
        new.counter_statement = new.counter_source = new.counter_date = ""
        new.state = "valid"
        fresh = {"source": m.source, "date": m.observed_on, "proof": HIDDEN_PROOF if hide_proof else _proof(m), "origin": m.id}
        if a.action == "confirm":
            # Same content, better or newer proof. The sentence itself does not change.
            if old.state == "invalid":
                raise Unusable(f"{a.target} is invalid and cannot be confirmed, only replaced")
            better = RANK[m.source] > RANK[old.source] and old.kind == "fact"
            resolves = old.state == "disputed" and verdict(old, m) == "replace"
            if not (better and m.observed_on >= old.date or resolves):
                return f"already known: {a.target}"
            self._set(new, **fresh)
            topic.entries[i] = new
            return f"confirmed: {a.target}@{new.version}"
        ruling = verdict(old, m)
        if a.action == "unclear" and ruling == "replace":
            ruling = "disputed"
        if ruling == "discard":
            return f"discarded, {a.target} takes precedence: {a.reason}"
        if a.action in ("invalid", "unclear") and not a.statement:
            a.statement = HIDDEN_STATEMENT if hide_proof else " ".join(m.text.split())[:300]
        if not a.statement:
            raise Unusable(f"Statement missing for {a.target}")
        if ruling == "disputed":
            if old.state == "invalid":
                return f"discarded, {a.target} stays invalid: {a.reason}"
            if old.state == "disputed" and RANK[m.source] < RANK[old.counter_source]:
                return f"discarded, {a.target} already has a counter version with better proof"
            self._set(new, state="disputed", counter_statement=a.statement, counter_source=m.source, counter_date=m.observed_on)
            topic.entries[i] = new
            return f"disputed: {a.target}@{new.version}"
        if a.action == "invalid":
            self._set(new, state="invalid", **fresh)
        else:
            # Only the owner can make a decision
            kind = a.kind if m.from_owner else "fact"
            self._set(new, statement=a.statement, kind=kind, text="", also=a.also.strip() or old.also,
                        **{**fresh, **({"source": "owner"} if kind == "decision" else {})})
        topic.entries[i] = new
        return f"{'invalid' if a.action == 'invalid' else 'replaced'}: {a.target}@{new.version}"

    def settle(self, m: Report, id: str, version: int, choice: str) -> list[str]:
        """The owner's answer to a disputed entry. Only here may it overrule even checked facts.

        old: the existing statement is right. new: the counter version. both: both apply side by side.
        text: neither, the sentence in m.text applies."""
        self.store.refresh()
        topics = deepcopy(self.store.topics)
        path, i = next(((p, i) for p, t in topics.items() for i, e in enumerate(t.entries) if e.id == id), (None, 0))
        if path is None:
            raise Unusable("This entry no longer exists")
        old = topics[path].entries[i]
        if old.state != "disputed" or old.version != version:
            raise Unusable("The entry has changed in the meantime, please look at it again")
        if choice not in ("old", "new", "both", "text"):
            raise Unusable(f"Unknown answer {choice!r}")
        counter = {"statement": old.counter_statement, "source": old.counter_source, "date": old.counter_date}
        new = deepcopy(old)
        new.version += 1
        new.state, new.counter_statement, new.counter_source, new.counter_date = "valid", "", "", ""
        result = [f"settled: {id}@{new.version}"]
        if choice == "text":
            self._set(new, statement=" ".join(m.text.split()), text="", source="owner", date=m.observed_on,
                        proof=_proof(m), origin=m.id)
        elif choice == "new":
            self._set(new, text="", **self._confirmed(m, old, counter, self._counter_proof(id, version)))
        else:
            self._set(new, **self._confirmed(m, old, {"statement": old.statement, "source": old.source, "date": old.date}, old.proof))
        topics[path].entries[i] = new
        if choice == "both":
            n = 2
            while f"{id}-{n}" in self.store.content:
                n += 1
            e = Entry(f"{id}-{n}", kind=old.kind, also=old.also, origin=m.id,
                        **{k: v for k, v in self._confirmed(m, old, counter, self._counter_proof(id, version)).items() if k != "origin"})
            self._set(e)
            topics[path].entries.append(e)
            result.append(f"new: {e.id}@1")
        try:
            text = render(topics[path])
        except FormatError as f:
            raise Unusable(str(f)) from None
        self._save(m, {path: text}, result)
        self.store.refresh()
        return result

    def set_aside(self, m: Report, id: str, version: int) -> list[str]:
        """The owner no longer needs this entry. Works for checked facts too, because nothing is said about whether it is true.

        The entry stays in its file as invalid, with everything known about it. No search finds it any more."""
        self.store.refresh()
        old = self.store.content.get(id)
        if old is None or old.state == "invalid":
            raise Unusable("This entry no longer exists")
        if isinstance(old, Document) and old.status:
            raise Unusable("A project status cannot be removed")
        if old.version != version:
            raise Unusable("The entry has changed in the meantime, please look at it again")
        if old.state == "disputed":
            raise Unusable("This entry is disputed, please settle that first")
        path = self.store.location[id]
        x = deepcopy(self.store.topics.get(path, old))
        new = next(e for e in x.entries if e.id == id) if isinstance(x, Topic) else x
        note = f"{SET_ASIDE}, {OWNER} on {m.observed_on}"
        self._set(new, state="invalid", version=old.version + 1, proof=f"{note} · {old.proof[:440]}" if old.proof else note)
        result = [f"set aside: {id}@{new.version}"]
        self._save(m, {path: render(x)}, result)
        self.store.refresh()
        return result

    @staticmethod
    def _confirmed(m: Report, old: Entry, values: dict[str, str], proof: str) -> dict[str, str]:
        """Checked facts stay checked, anything weaker counts as said by the owner from now on."""
        word = f"{OWNER} confirmed this on {m.observed_on}"
        if values["source"] == "checked" and old.kind == "fact":
            return {**values, "proof": f"{proof[:440]} · {word}" if proof else word}
        return {**values, "source": "owner", "date": m.observed_on, "proof": word, "origin": m.id}

    def _counter_proof(self, id: str, version: int) -> str:
        """The proof of the counter version is only in the report that brought it."""
        for d in (self.repo / "inbox" / "done").glob("*/*.json"):
            m = json.loads(d.read_text(encoding="utf-8"))
            if f"disputed: {id}@{version}" in m["result"]:
                areas = {m["area"], *(b for x in m["result"] for b in re.findall(r"([a-z0-9-]+)/", x))}
                if not self.store.locked(id.split("/")[0]) and any(map(self.store.locked, areas)):
                    return HIDDEN_PROOF
                return " ".join(m["proof"].split())
        return ""

    def _set(self, e: Entry | Document, **values: str | int) -> None:
        for k, v in values.items():
            setattr(e, k, v)
        try:
            validate(e)
        except FormatError as f:
            raise Unusable(str(f)) from None

    def area(self, m: Report, a: Action) -> str:
        """Where this action ends up. Empty when discarding."""
        if a.action != "new":
            return a.target.split("/")[0]
        area = a.area if a.area in self.store.areas else "knowledge"
        if area in ("knowledge", "preferences") and m.area in self.store.areas:
            area = m.area  # The model prefers these two too often, the sender knows its project better
        if self.store.locked(m.area):
            area = m.area  # What was reported as private stays private, whatever the model says
        return area

    def _new(self, topics: dict[Path, Topic], m: Report, a: Action, hide_proof: bool) -> str:
        area = self.area(m, a)
        title = " ".join(a.topic.split()) or "General"
        own = {p: t for p, t in topics.items() if t.id.split("/")[0] == area}
        topic = self._existing(own.values(), title)
        if topic is None:
            file = slug(title)
            if isinstance(self.store.content.get(f"{area}/{file}"), Document):
                file += "-entries"  # a document already has this name
            k, path = f"{area}/{file}", self._root(area) / f"{file}.md"
            if path.exists() or path in topics:
                raise Unusable(f"File for topic {title!r} already exists")
            topic = topics[path] = Topic(k, title, title)
        used = {e.id for t in topics.values() for e in t.entries} | set(self.store.content)
        name = slug(a.name or a.statement)
        stem = k = f"{area}/{name.removeprefix(area + '-') or name}"
        n = 2
        while k in used:
            k, n = f"{stem}-{n}", n + 1
        kind = a.kind if m.from_owner else "fact"
        e = Entry(k, a.statement, kind, "owner" if kind == "decision" else m.source, m.observed_on,
                    proof=HIDDEN_PROOF if hide_proof else _proof(m), origin=m.id, also=a.also.strip())
        self._set(e)
        topic.entries.append(e)
        return f"new: {k}@1"

    def _root(self, area: str) -> Path:
        return self.store.folder / ("knowledge" if area == "knowledge" else f"{self.store.areas[area]}/{area}")

    @staticmethod
    def _existing(topics, title: str) -> Topic | None:
        """Compares with all titles and aliases, so that the same topic is not created twice."""
        wanted = slug(title)
        for t in topics:
            for name in (t.title, *t.aliases, t.id.split("/", 1)[1]):
                if SequenceMatcher(None, wanted, slug(name)).ratio() >= 0.88:
                    return t
        return None

    def shortcut(self, m: Report) -> tuple[dict[Path, str], list[str]] | None:
        """What works without the model: new project, project status, whole documents, the owner's "no longer true".
        Does not write anything yet."""
        new = re.fullmatch(r"New project:[ ]*(?P<title>[^\n]{2,80})(?:\n(?P<rest>.*))?", m.text, re.S)
        if new:
            if not m.from_owner:
                raise Unusable(f"Only {OWNER} can create a project, this needs a literal quote")
            title = new["title"].strip()
            name = slug(title)
            for b in self.store.areas:
                if SequenceMatcher(None, name, b).ratio() >= 0.88:
                    raise Unusable(f"The area {b} already exists")
            statement, status, rest = self._parse_status(new["rest"] or title)
            d = Document(f"{name}/status", statement, "fact", m.source, m.observed_on, 1, proof=_proof(m),
                         origin=m.id, title=title, status=status or "idea", text=rest)
            return {self.store.folder / "projects" / name / "status.md": self._rendered(d)}, [f"new project: {name}"]
        new = re.fullmatch(r"New document:[ ]*(?P<title>[^\n]*)(?:\n(?P<rest>.*))?", m.text, re.S)
        if new:
            return self._new_document(m, new["title"].strip(), new["rest"] or "")
        target = m.replaces.split("@")[0]
        old = self.store.content.get(target)
        if isinstance(old, Document):
            return self._change_document(m, old)
        if m.from_owner and isinstance(old, Entry) and _WITHDRAWAL.fullmatch(m.text.lower()):
            topics = deepcopy(self.store.topics)
            text = self._apply_one(topics, m, Action("invalid", target, reason=f"Correction by {OWNER}"), {target: old.version})
            return {p: render(t) for p, t in topics.items() if t != self.store.topics[p]}, [text]
        return None

    def _new_document(self, m: Report, title: str, rest: str) -> tuple[dict[Path, str], list[str]]:
        """The text is stored word for word, no model touches it."""
        if m.from_web:
            raise Unusable("An agent with web access cannot create a document")
        if not m.area:
            raise Unusable("Please name the area for a document")
        name = slug(title)
        if not title or len(title) > 80:
            raise Unusable("The title is missing or longer than 80 characters")
        k, path = f"{m.area}/{name}", self._root(m.area) / f"{name}.md"
        for a in self.store.content.values():
            b, _, n = a.id.partition("/")
            if isinstance(a, Document) and b == m.area and SequenceMatcher(None, name, n).ratio() >= 0.88:
                raise Unusable(f"This document already exists, change it with replaces={a.id}@{a.version}")
        if name == "status" or k in self.store.content or path.exists():
            raise Unusable(f"{k} is already taken, please choose another title")
        statement, text = self._parse_document(rest)
        d = Document(k, statement, "fact", m.source, m.observed_on, 1, proof=_proof(m), origin=m.id,
                     title=title, text=text)
        return {path: self._rendered(d)}, [f"new document: {k}@1"]

    def _change_document(self, m: Report, old: Document) -> tuple[dict[Path, str], list[str]]:
        k, d = old.id, deepcopy(old)
        if m.from_web or m.source == "web":
            raise Unusable(f"An agent with web access cannot change {'a project status' if old.status else 'a document'}")
        if m.observed_on < old.date:
            raise Unusable(f"The stored version from {old.date} is newer")
        withdrawal = bool(_WITHDRAWAL.fullmatch(m.text.lower()))
        if old.status:
            if withdrawal:
                raise Unusable("A project status is not withdrawn but written anew")
            d.statement, status, d.text = self._parse_status(m.text)
            d.status = status or old.status
        else:
            if withdrawal and not m.from_owner:
                raise Unusable(f"Only {OWNER}")
            if not withdrawal and verdict(old, m) != "replace":
                raise Unusable(f"Only {OWNER} decides this, it needs a literal quote" if old.kind == "decision"
                                  else "The document has better proof than this report, please report with proof")
            if withdrawal:
                d.state = "invalid"
            else:
                (d.statement, d.text), d.state = self._parse_document(m.text), "valid"
        d.source, d.date, d.proof, d.origin, d.version = m.source, m.observed_on, _proof(m), m.id, old.version + 1
        what = "status updated" if old.status else "invalid" if withdrawal else "document changed"
        return {self.store.location[k]: self._rendered(d)}, [f"{what}: {k}@{d.version}"]

    @staticmethod
    def _parse_document(text: str) -> tuple[str, str]:
        """The first line is the statement, everything after it the text, character by character."""
        statement, _, rest = text.replace("\r\n", "\n").strip().partition("\n")
        if not rest.strip():
            raise Unusable("A document needs a statement in the first line, followed by the whole text")
        return " ".join(statement.split()), rest.strip("\n")

    @staticmethod
    def _parse_status(text: str) -> tuple[str, str, str]:
        """The first line is the statement, a line "Status: active" is allowed, the rest is details."""
        status, lines = "", []
        for z in text.strip().splitlines():
            t = re.fullmatch(r"Status:\s*(\w+)\.?", z.strip())
            if t and not status:
                status = t[1].lower()
                if status not in STATUS:
                    raise Unusable(f"Status {t[1]!r} does not exist, allowed: {', '.join(STATUS)}")
            else:
                lines.append(z.rstrip())
        if not lines:
            raise Unusable("The status needs a sentence as its first line")
        return " ".join(lines[0].lstrip("# ").split()), status, "\n".join(lines[1:]).strip("\n")

    @staticmethod
    def _rendered(d: Document) -> str:
        try:
            return render(d)
        except FormatError as e:
            raise Unusable(str(e)) from None

    def commit_plan(self, m: Report, plan: tuple[dict[Path, str], list[str]]) -> list[str]:
        self._save(m, *plan)
        self.store.refresh()
        return plan[1]

    def _save(self, m: Report, files: dict[Path, str], result: list[str]) -> None:
        pending = self.repo / f"{m.id}.json"
        finished = self.repo / "inbox" / "done" / m.received[:7] / pending.name
        with file_lock(self.repo):
            self._all_or_nothing(m, files, result, pending, finished)

    def _all_or_nothing(self, m: Report, files: dict[Path, str], result: list[str], pending: Path, finished: Path) -> None:
        m.state, m.result = "done", result
        contents = {**files, finished: json.dumps(asdict(m), ensure_ascii=False, indent=1)}
        before = {p: p.read_bytes() if p.exists() else None for p in (*contents, pending)}
        try:
            for p, text in contents.items():
                p.parent.mkdir(parents=True, exist_ok=True)
                beside = p.with_suffix(".new")
                beside.write_text(text, encoding="utf-8", newline="\n")
                os.replace(beside, p)
            pending.unlink(missing_ok=True)
            self._git([p for p, v in before.items() if v is not None or p != pending], f"{m.id}: {'; '.join(result)}"[:200])
        except BaseException:
            for p, old in before.items():  # all or nothing
                p.unlink(missing_ok=True) if old is None else p.write_bytes(old)
            m.state, m.result = "open", []
            raise

    def _git(self, paths: list[Path], subject: str) -> None:
        if not (self.repo / ".git").exists():
            return
        names = [str(p.relative_to(self.repo)) for p in paths]
        for command in (["add", "-A", "--", *names], ["commit", "-q", "-m", subject, "--", *names]):
            try:
                subprocess.run(["git", "-C", str(self.repo), *command], check=True, capture_output=True, timeout=30)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                raise RuntimeError(f"git {command[0]} failed") from None  # the subject may quote content
