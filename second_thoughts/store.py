"""The memory on disk: reads the files, keeps the search up to date and checks read rights.

Everything that goes out passes through visible() and may_read(). There is no other check.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from .settings import LOCKED
from .format import Record, Document, FormatError, Topic, parse
from .keys import Key
from .search import Embedder, Search, Hit, units

log = logging.getLogger("second-thoughts")

OPEN_ABOUT_ME = ("preferences", "devices")  # everything else under me/ is locked
# These always exist, even if empty. Otherwise private things would end up in the open area "knowledge".
FIXED = {"preferences": "me", "devices": "me", **{b: "me" for b in LOCKED}, "knowledge": "knowledge"}


class Store:
    def __init__(self, folder: str | Path, database: str | Path, embedder: Embedder | None = None, model: str = ""):
        self.folder = Path(folder)
        self.index = Search(database, embedder, model)
        self.areas: dict[str, str] = {}  # area -> me, projects or knowledge
        self.content: dict[str, Record] = {}
        self.topics: dict[Path, Topic] = {}
        self.location: dict[str, Path] = {}  # id -> file
        self.errors: list[str] = []
        self._seen: object = None
        self.refresh()

    def _files(self) -> list[Path]:
        out = []
        for root in ("me", "projects", "knowledge"):
            for location, folder, names in os.walk(self.folder / root):  # does not follow links
                folder.sort()
                out += [Path(location) / n for n in sorted(names) if n.endswith(".md") and not (Path(location) / n).is_symlink()]
        return out

    def refresh(self) -> None:
        """Reads again as soon as a file has changed. One broken file does not bring everything down."""
        files = self._files()
        seen = [(str(d), s.st_mtime_ns, s.st_size) for d in files for s in (d.stat(),)]
        if seen == self._seen:
            return
        areas: dict[str, str] = dict(FIXED)
        location: dict[str, Path] = {}
        content: dict[str, Record] = {}
        topics: dict[Path, Topic] = {}
        everything, errors = [], []
        for d in files:
            parts = d.relative_to(self.folder).parts
            root = parts[0]
            try:
                area = "knowledge" if root == "knowledge" else parts[1] if len(parts) > 2 else None
                if area is None:
                    raise FormatError("File is not in any area")
                if (root != "knowledge" and area in ("knowledge", "inbox")) or areas.get(area, root) != root:
                    raise FormatError(f"Area {area} is already used differently")
                x = parse(d.read_text(encoding="utf-8"))
                chunks = x.entries if isinstance(x, Topic) else [x]
                for s in (x, *chunks):
                    # Otherwise locked content could show up openly under a foreign id
                    if s.id.split("/")[0] != area:
                        raise FormatError(f"{s.id} does not belong in the area {area}")
                for s in chunks:
                    if s.id in content:
                        raise FormatError(f"Duplicate id: {s.id}")
            except (FormatError, UnicodeDecodeError) as e:
                errors.append(f"{'/'.join(parts)}: {e}")
                log.error("File skipped: %s", errors[-1])
                continue
            areas[area] = root
            content.update({s.id: s for s in chunks})
            location.update({s.id: d for s in chunks})
            everything += units(x)
            if isinstance(x, Topic):
                topics[d] = x
        self.index.fill(everything)
        self.areas, self.content, self.topics, self.location = areas, content, topics, location
        self.errors, self._seen = errors, seen

    def locked(self, area: str) -> bool:
        return self.areas.get(area) == "me" and area not in OPEN_ABOUT_ME

    def may_read(self, s: Key, area: str) -> bool:
        if area not in self.areas:
            return False
        if self.locked(area) and not s.full:
            return False
        return s.areas is None or area in s.areas

    def visible(self, s: Key) -> list[str]:
        return [b for b in self.areas if self.may_read(s, b)]

    def fetch(self, s: Key, id: str) -> Record | None:
        """None means it does not exist or this key may not see it. From outside there is no difference."""
        a = self.content.get(id)
        return a if a and self.may_read(s, id.split("/")[0]) else None

    def search(self, s: Key, query: str, count: int, area: str | None = None) -> list[Hit]:
        allowed = [b for b in self.visible(s) if area is None or b == area]
        return self.index.search(query, count, allowed)

    def projects(self, s: Key) -> list[tuple[str, Document | None]]:
        out = []
        for b in sorted(self.visible(s)):
            if self.areas[b] == "projects":
                d = self.content.get(f"{b}/status")
                out.append((b, d if isinstance(d, Document) else None))
        return out

    def disputed(self, s: Key) -> list[str]:
        return sorted(k for k, a in self.content.items() if a.state == "disputed" and self.may_read(s, k.split("/")[0]))
