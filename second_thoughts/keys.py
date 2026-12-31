"""Access keys of the agents. Only a fingerprint is stored, never the key itself.

python -m second_thoughts.keys add <name> [--full] [--owner] [--web] [--areas a,b] [--limit 200]
python -m second_thoughts.keys list
python -m second_thoughts.keys revoke <name>
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path

from .settings import path_setting

RESERVED = ("web-view", "import")  # the web view and the import of old notes write under these names


@dataclass(frozen=True)
class Key:
    name: str
    fingerprint: str
    full: bool = False       # may also read locked areas such as health and personal
    owner: bool = False   # the owner writes here in person, their literal words count
    web: bool = False        # has web access, everything counts as web content
    areas: tuple[str, ...] | None = None  # None = all areas that are not locked
    limit: int = 200         # reports per day


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Keyring:
    """Reads the file again after every change, so revoking a key takes effect at once."""

    def __init__(self, file: Path | None = None):
        self.file, self._seen, self._all = Path(file or path_setting("SECOND_THOUGHTS_KEYS")), None, []

    def all(self) -> list[Key]:
        try:
            s = self.file.stat()
        except FileNotFoundError:
            return []
        if (s.st_mtime_ns, s.st_size, s.st_ino) != self._seen:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
            self._all = [Key(**{**x, "areas": None if x.get("areas") is None else tuple(x["areas"])})
                          for x in raw]
            self._seen = (s.st_mtime_ns, s.st_size, s.st_ino)
        return self._all

    def find(self, header: str | None) -> Key | None:
        """header is the content of 'Authorization'."""
        scheme, _, token = (header or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        a, hits = _fingerprint(token.strip()), None
        for s in self.all():
            if hmac.compare_digest(s.fingerprint, a):
                hits = s
        return hits

    def _save(self, everything: list[Key]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        beside = self.file.with_suffix(".new")
        with os.fdopen(os.open(beside, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump([asdict(s) for s in everything], f, ensure_ascii=False, indent=1)
        os.replace(beside, self.file)

    def new(self, name: str, **rights) -> str:
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise ValueError("Names may only use lower-case letters, digits and hyphens")
        if rights.get("web") and rights.get("owner"):
            raise ValueError("A key with web access cannot speak for the owner at the same time")
        if name in RESERVED:
            raise ValueError(f"{name} is reserved for the server itself")
        everything = list(self.all())
        if any(s.name == name for s in everything):
            raise ValueError(f"{name} already exists")
        token = "st_" + secrets.token_urlsafe(32)
        self._save([*everything, Key(name, _fingerprint(token), **rights)])
        return token

    def revoke(self, name: str) -> bool:
        everything = self.all()
        rest = [s for s in everything if s.name != name]
        self._save(rest)
        return len(rest) < len(everything)


def main() -> None:
    p = argparse.ArgumentParser()
    u = p.add_subparsers(dest="command", required=True)
    n = u.add_parser("add")
    n.add_argument("name")
    for flag in ("--full", "--owner", "--web"):
        n.add_argument(flag, action="store_true")
    n.add_argument("--areas", type=lambda s: tuple(x for x in s.split(",") if x))
    n.add_argument("--limit", type=int, default=200)
    u.add_parser("list")
    u.add_parser("revoke").add_argument("name")
    a, keyring = p.parse_args(), Keyring()
    if a.command == "add":
        try:
            print(keyring.new(a.name, full=a.full, owner=a.owner, web=a.web, areas=a.areas, limit=a.limit))
        except ValueError as e:
            raise SystemExit(str(e)) from None
    elif a.command == "list":
        for s in keyring.all():
            print(s.name, "full" if s.full else "normal", *(["owner"] if s.owner else []),
                  *(["web"] if s.web else []), f"areas={s.areas or 'all open ones'}", f"limit={s.limit}")
    else:
        print("revoked" if keyring.revoke(a.name) else "there was none")


if __name__ == "__main__":
    main()
