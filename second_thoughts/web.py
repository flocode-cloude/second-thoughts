"""The page for the owner: see what is going on in the memory and settle disputes.

Runs in the same service as the MCP server, but with its own sign-in. An agent key does not open it, because an answer
given here counts as the owner's word. A new device needs a short-lived code once:

    python -m second_thoughts.web code          # on the server, for the first device
    python -m second_thoughts.web devices
    python -m second_thoughts.web sign-out <name>

Of locked areas, only the number of entries ever leaves the server.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .inbox import SECRET, Report
from .settings import path_setting
from .format import STATEMENT_MAX, Document
from .keys import Keyring
from .history import git, undo_commit
from .writer import Unusable
from .titles import Titles

if TYPE_CHECKING:
    from .server import Memory

log = logging.getLogger("second-thoughts")
PAGE = Path(__file__).parent / "page"
COOKIE = "second_thoughts_web"
CODE_SECONDS, CODE_TRIES = 600, 5
DAY = 86400
SENDER = "web-view"
_ACCESS = re.compile(r"(\S+) (status|search|read|report) (\d+) ms")
_TARGET = re.compile(r"([a-z0-9-]+)/[a-z0-9-]+")
# Entered without the sorter, so there was nothing to check
DIRECT = ("status updated", "new document", "document changed", "new project", "settled", "invalid", "set aside")


def _fingerprint(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Browsers:
    """Browsers that have signed in. Only fingerprints are stored, of the code as well."""

    def __init__(self, file: Path | None = None):
        self.file, self._lock = Path(file or path_setting("SECOND_THOUGHTS_BROWSERS")), threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"devices": [], "code": None}

    def _save(self, d: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        beside = self.file.with_suffix(".new")
        with os.fdopen(os.open(beside, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(beside, self.file)

    def new_code(self) -> str:
        code = f"{secrets.randbelow(10**6):06d}"
        with self._lock:
            self._save({**self._load(), "code": {"fingerprint": _fingerprint(code), "until": time.time() + CODE_SECONDS, "tries": CODE_TRIES}})
        return code

    def sign_in(self, code: str, name: str) -> str | None:
        """Returns the key for the device. A code works once and only survives a few wrong attempts."""
        with self._lock:
            d = self._load()
            c = d["code"]
            if not c or c["until"] < time.time() or c["tries"] < 1:
                return None
            if not hmac.compare_digest(c["fingerprint"], _fingerprint(re.sub(r"\D", "", code))):
                c["tries"] -= 1
                self._save(d)
                return None
            name = " ".join(name.split())[:30] or "Device"
            taken, stem, n = {g["name"] for g in d["devices"]}, name, 2
            while name in taken:
                name, n = f"{stem} {n}", n + 1
            key = secrets.token_urlsafe(32)
            d["devices"].append({"name": name, "fingerprint": _fingerprint(key), "since": f"{datetime.now():%Y-%m-%d}"})
            d["code"] = None
            self._save(d)
            return key

    def find(self, key: str | None) -> str | None:
        if not key:
            return None
        a, name = _fingerprint(key), None
        for g in self._load()["devices"]:
            if hmac.compare_digest(g["fingerprint"], a):
                name = g["name"]
        return name

    def all(self) -> list[dict[str, str]]:
        return [{"name": g["name"], "since": g["since"]} for g in self._load()["devices"]]

    def sign_out(self, name: str) -> bool:
        with self._lock:
            d = self._load()
            rest = [g for g in d["devices"] if g["name"] != name]
            self._save({**d, "devices": rest})
            return len(rest) < len(d["devices"])


class AccessLog(logging.Handler):
    """Remembers who called when. Reads the same lines that end up in the system journal."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.calls: deque[tuple[int, str, str, int]] = deque(maxlen=20_000)

    def note(self, line: str, when: float) -> None:
        if m := _ACCESS.fullmatch(line):
            self.calls.append((int(when * 1000), m[1], m[2], int(m[3])))

    def emit(self, record: logging.LogRecord) -> None:
        self.note(record.getMessage(), record.created)

    def reload(self, service: str) -> None:
        """After a restart, the last 24 hours from the system journal. Without a service name it was started by hand."""
        if not re.fullmatch(r"[A-Za-z0-9][\w.@-]*", service):
            return
        try:
            out = subprocess.run(["journalctl", "--user", "-u", service, "--since", "-24h", "-o", "json", "--output-fields=MESSAGE", "--no-pager"],
                                 capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.TimeoutExpired):
            return
        for z in out.splitlines():
            try:
                d = json.loads(z)
                self.note(str(d["MESSAGE"]).removeprefix("INFO second-thoughts "), int(d["__REALTIME_TIMESTAMP"]) / 1e6)
            except (ValueError, KeyError):
                continue

    def since(self, seconds: int) -> list[tuple[int, str, str, int]]:
        since = (time.time() - seconds) * 1000
        return [r for r in self.calls if r[0] >= since]


class WebView:
    def __init__(self, memory: Memory, keyring: Keyring, browsers: Browsers, access_log: AccessLog, titles: Titles, lock: threading.Lock):
        self.memory, self.keyring, self.browsers, self.access_log, self.titles, self.lock = memory, keyring, browsers, access_log, titles, lock
        self._done: dict[Path, dict] = {}

    # --- What is shown

    def _is_open(self, area: str) -> bool:
        s = self.memory.store
        return area in s.areas and not s.locked(area)

    def _report(self, m: dict, finished: float | None) -> dict:
        targets = {b for x in m["result"] for b in _TARGET.findall(x) if b in self.memory.store.areas} | ({m["area"]} - {""})
        arrived = datetime.fromisoformat(m["received"]).timestamp()
        head = {"id": m["id"], "from": m["sender"], "at": int(arrived * 1000), "state": m["state"]}
        # When in doubt, locked: what the sorter has not placed yet could be private
        if not targets or not all(self._is_open(b) for b in targets):
            return {**head, "locked": True, "result": []}
        direct = bool(m["result"]) and m["result"][0].startswith(DIRECT)
        seconds = round(finished - arrived) if finished and not direct and 0 <= finished - arrived < 3600 else None
        own = [b for x in m["result"] for b in _TARGET.findall(x) if b in targets]
        return {**head, "locked": False, "source": m["source"], "text": m["text"], "proof": m["proof"], "quote": m["quote"],
                "result": m["result"], "area": (own or [m["area"]])[0], "direct": direct, "seconds": seconds}

    def _reports(self) -> list[dict]:
        out = [self._report(vars(m), None) for m in self.memory.inbox.open_reports()]
        files = sorted((self.memory.inbox.folder / "done").glob("*/*.json"), key=lambda p: p.name[:10], reverse=True)
        files = [d for d in files if "-import-" not in d.name][:400]
        for d in files:
            if d not in self._done:
                self._done[d] = {"m": json.loads(d.read_text(encoding="utf-8")), "done": d.stat().st_mtime}
            out.append(self._report(self._done[d]["m"], self._done[d]["done"]))
        self._done = {d: self._done[d] for d in files}
        out.sort(key=lambda m: m["at"], reverse=True)
        out = out[:200]
        for m in out:  # The page fetches the rest when it is opened
            if len(m.get("text", "")) > 1500:
                m.update(text=m["text"][:1500], more=True)
        return out

    def data(self) -> dict:
        t, s = self.memory, self.memory.store
        with self.lock:
            s.refresh()
            areas, disputed = [], []
            by_area: dict[str, list] = {b: [] for b in s.areas}
            for a in s.content.values():
                if a.state != "invalid":
                    by_area[a.id.split("/")[0]].append(a)
            for b, own in sorted(by_area.items()):
                if s.locked(b):
                    areas.append({"name": b, "kind": s.areas[b], "locked": True, "count": len(own)})
                    continue
                st = s.content.get(f"{b}/status")
                st = st if isinstance(st, Document) else None
                disputed += [{"id": a.id, "version": a.version, "statement": a.statement, "source": a.source, "date": a.date,
                              "counter_statement": a.counter_statement, "counter_source": a.counter_source, "counter_date": a.counter_date}
                             for a in own if a.state == "disputed"]
                areas.append({
                    "name": b, "kind": s.areas[b], "locked": False, "count": len(own), "title": st.title if st else "",
                    "status": st.status if st else "", "statement": st.statement if st else "", "sources": Counter(a.source for a in own),
                    "entries": [{"id": a.id, "version": a.version, "statement": a.statement, "source": a.source, "date": a.date, "state": a.state,
                                 "is_status": a is st} for a in sorted(own, key=lambda a: (a.date, a.id), reverse=True)]})
            titles = {**{k: a.title for k, a in s.content.items() if isinstance(a, Document) and not a.status and self._is_open(k.split("/")[0])},
                      **self.titles.all()}
            # Only what the page lists anyway. Locked areas are not even counted
            used = {k: v for k, v in t.usage.all().items() if k in s.content and s.content[k].state != "invalid" and self._is_open(k.split("/")[0])}
            marker = t.backup
            return {
                "now": int(time.time() * 1000), "agents": [x.name for x in self.keyring.all()], "areas": areas,
                "disputed": sorted(disputed, key=lambda x: (x["counter_date"], x["id"]), reverse=True), "titles": titles, "reports": self._reports(),
                "waiting": len(t.inbox.open_reports()), "outdated": sum(self._is_open(x.document.split("/")[0]) and self._is_open(x.entry.split("/")[0]) for x in t.consistency.current()),
                "warnings": self._warnings(), "calls": self.access_log.since(DAY), "usage": {"since": t.usage.since, "entries": used},
                "backup": bool(marker), "backup_minutes": round((time.time() - marker.stat().st_mtime) / 60) if marker and marker.exists() else None}

    def _warnings(self) -> list[str]:
        """Without ids and file names, they could come from a locked area."""
        t, out = self.memory, []
        if t.store.errors:
            out.append(f"{len(t.store.errors)} file(s) in the memory cannot be read")
        if stuck := sum(m.state == "stuck" for m in t.inbox.open_reports()):
            out.append(f"The sorter could not handle {stuck} report(s)")
        if t.worker and t.worker.problem:
            out.append(f"The sorter is paused: {t.worker.problem}")
        return out

    def report(self, id: str) -> dict | None:
        with self.lock:
            m = self.memory.inbox.done(id)
            x = self._report(vars(m), None) if m else None
        return {"text": x["text"]} if x and not x["locked"] else None

    def entry(self, id: str) -> dict | None:
        with self.lock:
            self.memory.store.refresh()
            a = self.memory.store.content.get(id)
            if not a or not self._is_open(id.split("/")[0]):
                return None
            return {"text": a.text, "proof": a.proof, "version": a.version}

    # --- What the owner decides

    def settle(self, id: str, version: int, choice: str, text: str = "") -> dict:
        text = " ".join(text.split())
        if not self._is_open(id.split("/")[0]):
            raise Unusable("This entry no longer exists")
        if choice == "text":
            if not text:
                raise Unusable("Please write what is right")
            if len(text) > STATEMENT_MAX:
                raise Unusable(f"Please use at most {STATEMENT_MAX} characters, this has {len(text)}")
            if SECRET.search(text):
                raise Unusable("This looks like a password or key. Those do not belong in the memory")
        words = {"old": "The existing statement is right", "new": "The newly reported statement is right", "both": "Both statements are right"}
        m = self._own_report(id, version, text if choice == "text" else words.get(choice, ""), text if choice == "text" else "")
        with self.lock:
            result = self.memory.writer.settle(m, id, version, choice)
        log.info("Web view: 1 disputed entry settled")
        return {"report": m.id, "result": result}

    def set_aside(self, id: str, version: int) -> dict:
        """No longer needed. Nothing is deleted, and undo() brings it back."""
        if not self._is_open(id.split("/")[0]):
            raise Unusable("This entry no longer exists")
        m = self._own_report(id, version, "No longer needed")
        with self.lock:
            result = self.memory.writer.set_aside(m, id, version)
        log.info("Web view: 1 entry set aside")
        return {"report": m.id, "result": result}

    @staticmethod
    def _own_report(id: str, version: int, text: str, quote: str = "") -> Report:
        now = datetime.now().astimezone()
        return Report(f"inbox/{now:%Y-%m-%d}-{SENDER}-{secrets.token_hex(4)}", now.isoformat(timespec="seconds"), SENDER, "owner", True,
                      f"{now:%Y-%m-%d}", text, id.split("/")[0], proof="Decided in the web view", quote=quote, replaces=f"{id}@{version}")

    def undo(self, report: str) -> dict:
        """Takes back one of the owner's own answers, nothing else."""
        if not re.fullmatch(rf"inbox/[0-9-]{{10}}-{SENDER}-[0-9a-f]{{8}}", report):
            raise Unusable("This cannot be undone here")
        repo = self.memory.writer.repo
        with self.lock:
            lines = [z.partition(" ") for z in git(repo, "log", "-50", "--format=%H %s", "--fixed-strings", f"--grep={report}").splitlines()]
            if any(z[2].startswith("Undone: ") for z in lines):
                raise Unusable("This has already been undone")
            commit = next((z[0] for z in lines if z[2].startswith(f"{report}: ")), None)
            if not commit:
                raise Unusable("This answer can no longer be found")
            try:
                undo_commit(repo, commit)
            except RuntimeError as e:
                raise Unusable(str(e)) from None
            self.memory.store.refresh()
        return {"undo": True}

    # --- Network

    def app(self, hosts: list[str]) -> Starlette:
        page = (PAGE / "index.html").read_text(encoding="utf-8")
        script = re.search(r"<script>(.*?)</script>", page, re.S)[1]
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        protection = {
            "Content-Security-Policy": f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; font-src 'self'; "
                                       "img-src data:; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
        font = (PAGE / "font.woff2").read_bytes()

        def answer(d: object, status: int = 200) -> JSONResponse:
            return JSONResponse(d, status, headers=protection)

        def route(function, *, public: bool = False, writes: bool = False):
            """Checks before every request: right host name, signed-in device and, if something is changed, our own page."""
            async def run(r: Request) -> Response:
                if r.headers.get("host") not in hosts:
                    return answer({"error": "Wrong address"}, 421)
                data: dict = {}
                if writes:
                    if r.headers.get("x-second-thoughts") != "1" or r.headers.get("origin") not in (None, f"http://{r.headers['host']}"):
                        return answer({"error": "Not allowed"}, 403)
                browser = await run_in_threadpool(self.browsers.find, r.cookies.get(COOKIE))
                if not public and not browser:
                    return answer({"error": "Not signed in"}, 401)
                if writes:
                    raw = b""
                    async for chunk in r.stream():
                        raw += chunk
                        if len(raw) > 20_000:
                            return answer({"error": "Too long"}, 413)
                    try:
                        data = json.loads(raw or b"{}")
                        if not isinstance(data, dict):
                            raise ValueError
                    except ValueError:
                        return answer({"error": "Not readable"}, 400)
                try:
                    return await run_in_threadpool(function, r, data, browser)
                except Unusable as e:
                    return answer({"error": str(e)}, 409)
            return run

        def sign_in(r: Request, d: dict, _) -> Response:
            key = self.browsers.sign_in(str(d.get("code", "")), str(d.get("name", "")))
            if not key:
                log.warning("Web view: sign-in refused")
                return answer({"error": "The code is wrong or has expired"}, 403)
            log.info("Web view: new device signed in")
            a = answer({"ok": True})
            a.set_cookie(COOKIE, key, max_age=400 * DAY, httponly=True, samesite="strict", path="/")
            return a

        def found(x: dict | None) -> Response:
            return answer(x) if x else answer({"error": "Not found"}, 404)

        def version(d: dict) -> int:
            if type(d.get("version")) is not int:
                raise Unusable("The version is missing")
            return d["version"]

        def settle(r: Request, d: dict, _) -> Response:
            return answer(self.settle(str(d.get("id", "")), version(d), str(d.get("choice", "")), str(d.get("text", ""))))

        def set_aside(r: Request, d: dict, _) -> Response:
            return answer(self.set_aside(str(d.get("id", "")), version(d)))

        def sign_out(r: Request, d: dict, _) -> Response:
            return answer({"ok": self.browsers.sign_out(str(d.get("name", "")))})

        return Starlette(routes=[
            Route("/", route(lambda *_: Response(page, media_type="text/html", headers=protection), public=True)),
            Route("/font.woff2", route(lambda *_: Response(font, media_type="font/woff2", headers={**protection, "Cache-Control": "max-age=604800"}), public=True)),
            Route("/api/data", route(lambda r, d, g: answer({**self.data(), "devices": self.browsers.all(), "me": g}))),
            Route("/api/report", route(lambda r, *_: found(self.report(r.query_params.get("id", ""))))),
            Route("/api/entry", route(lambda r, *_: found(self.entry(r.query_params.get("id", ""))))),
            Route("/api/sign-in", route(sign_in, public=True, writes=True), methods=["POST"]),
            Route("/api/code", route(lambda *_: answer({"code": self.browsers.new_code()}), writes=True), methods=["POST"]),
            Route("/api/sign-out", route(sign_out, writes=True), methods=["POST"]),
            Route("/api/settle", route(settle, writes=True), methods=["POST"]),
            Route("/api/set-aside", route(set_aside, writes=True), methods=["POST"]),
            Route("/api/undo", route(lambda r, d, _: answer(self.undo(str(d.get("report", "")))), writes=True), methods=["POST"]),
        ])


def main() -> None:
    g, b = Browsers(), sys.argv[1:]
    if b == ["code"]:
        c = g.new_code()
        print(f"\n   Code: {c[:3]} {c[3:]}\n\n   Valid for 10 minutes, once.\n")
    elif b == ["devices"]:
        print("\n".join(f"{x['name']}  since {x['since']}" for x in g.all()) or "No device has signed in yet")
    elif b[:1] == ["sign-out"] and len(b) > 1:
        print("signed out" if g.sign_out(" ".join(b[1:])) else "there was none")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
