import json
import logging
import subprocess
import threading
import time
from dataclasses import asdict

import pytest
from starlette.testclient import TestClient
from second_thoughts.web import COOKIE, WebView, Browsers, AccessLog
from second_thoughts.worker import Worker
from second_thoughts.inbox import Report
from second_thoughts.format import Document, Entry, Topic, render
from second_thoughts.model import ModelError
from second_thoughts.keys import Key, Keyring
from second_thoughts.server import Memory, build_app
from second_thoughts.sorter import Sorter
from second_thoughts.store import Store
from second_thoughts.titles import Titles

HIDDEN = "Onioncake"
HEADER = {"X-Second-Thoughts": "1"}


def e(k, statement, source="guess", **w):
    return Entry(k, statement, w.pop("kind", "fact"), source, "2026-12-28", **w)


def disputes(k, source="checked", counter="checked", **w):
    return e(k, "It has 16 GB.", source, state="disputed", proof="free -> 16", version=2,
             counter_statement="It has 32 GB.", counter_source=counter, counter_date="2026-12-29", **w)


@pytest.fixture
def a(tmp_path):
    beside, tmp_path = tmp_path, tmp_path / "data"
    def put(path, x):
        p = tmp_path / "memory" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render(x), encoding="utf-8")
    put("projects/homeserver/network.md", Topic("homeserver/network", "Network", "k", [], [
        e("homeserver/port", "The service runs on port 3000."), disputes("homeserver/ram"), disputes("homeserver/weak", "guess", "web"),
        disputes("homeserver/plan", "owner", kind="decision")]))
    put("projects/gardenplanner/status.md", Document("gardenplanner/status", "Running.", "fact", "owner", "2026-12-28", title="Gardenplanner", status="active", text="## Open\nPort"))
    put("projects/gardenplanner/plan.md", Document("gardenplanner/plan", "Plan.", "fact", "owner", "2026-12-28", title="The plan", text="Text"))
    put("me/health/a.md", Topic("health/a", HIDDEN, HIDDEN, [], [disputes("health/onioncake", text=HIDDEN), e("health/x", HIDDEN)]))

    def add_report(n, result, area="", text="Text", state="done", proof=""):
        m = Report(f"inbox/2026-12-29-pc-{n:08x}", "2026-12-29T10:00:00+01:00", "pc", "checked", False, "2026-12-29", text, area, proof=proof,
                    state=state, result=result)
        p = tmp_path / ("inbox/done/2026-12" if state == "done" else "inbox") / f"{m.id.split('/')[1]}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(m)), encoding="utf-8")
    add_report(1, ["disputed: homeserver/ram@2"], "homeserver", "R" * 2000, proof="dmidecode -> 32")
    add_report(2, ["new: health/x@1"], "", HIDDEN)
    add_report(3, ["new: health/x@1", "new: homeserver/port@1"], "homeserver", HIDDEN)
    add_report(4, [], "", HIDDEN, "open")
    add_report(5, ["discarded: " + HIDDEN], "", HIDDEN)
    for b in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@localhost"], ["add", "-A"], ["commit", "-qm", "a"]):
        subprocess.run(["git", "-C", str(tmp_path), *b], check=True)
    lock = threading.Lock()
    t = Memory(tmp_path, Store(tmp_path / "memory", ":memory:"))
    keyring = Keyring(beside / "s.json")
    x = WebView(t, keyring, Browsers(beside / "g.json"), AccessLog(), Titles(t.store, beside / "titles.json", lock=lock), lock)
    x.token = keyring.new("pc", full=True, owner=True)
    x.net = build_app(t, keyring, ["testserver"], lock, x)
    return x


@pytest.fixture
def c(a):
    with TestClient(a.net) as c:
        assert c.post("/api/sign-in", json={"code": a.browsers.new_code(), "name": "Laptop"}, headers=HEADER).status_code == 200
        yield c


def test_no_data_without_signing_in(a):
    with TestClient(a.net) as c:
        for w in ("data", "report?id=x", "entry?id=homeserver/port"):
            assert c.get(f"/api/{w}").status_code == 401
            # Even a full agent key does not open the web view
            assert c.get(f"/api/{w}", headers={"Authorization": f"Bearer {a.token}"}).status_code == 401
        for w in ("code", "settle", "undo", "sign-out"):
            assert c.post(f"/api/{w}", json={}, headers=HEADER).status_code == 401
        s = c.get("/")
        assert s.status_code == 200 and "Gardenplanner" not in s.text and "script-src 'sha256-" in s.headers["content-security-policy"]
        assert c.get("/", headers={"Host": "evil.example"}).status_code == 421
        assert c.post("/mcp", json={}).status_code == 401


def test_code_works_once_and_not_for_long(a):
    g = a.browsers
    code = g.new_code()
    key = g.sign_in(f" {code[:3]} {code[3:]}", "Laptop")
    assert g.find(key) == "Laptop" and g.sign_in(code, "two") is None
    assert code not in g.file.read_text() and key not in g.file.read_text()
    assert g.file.stat().st_mode & 0o77 == 0
    code = g.new_code()
    for _ in range(5):
        assert g.sign_in("000000" if code != "000000" else "1", "x") is None
    assert g.sign_in(code, "x") is None  # guessed too often
    code = g.new_code()
    d = json.loads(g.file.read_text())
    d["code"]["until"] = time.time() - 1
    g.file.write_text(json.dumps(d))
    assert g.sign_in(code, "x") is None
    assert g.find(g.sign_in(g.new_code(), "Laptop")) == "Laptop 2"
    assert g.sign_out("Laptop") and g.find(key) is None and not g.find(None)


def test_changes_only_from_our_own_page(c):
    d = {"id": "homeserver/ram", "version": 2, "choice": "old"}
    assert c.post("/api/settle", json=d).status_code == 403
    assert c.post("/api/settle", json=d, headers={**HEADER, "Origin": "http://evil.example"}).status_code == 403
    assert c.post("/api/settle", content=b"x" * 30_000, headers=HEADER).status_code == 413
    assert c.post("/api/settle", content=b"[1]", headers=HEADER).status_code == 400
    assert c.post("/api/settle", json=d, headers={**HEADER, "Origin": "http://testserver"}).status_code == 200


def test_data_without_locked_content(a, c):
    a.titles._all = {"health/x": ["x", HIDDEN]}
    d = c.get("/api/data").json()
    assert HIDDEN not in json.dumps(d) and "onioncake" not in json.dumps(d)
    b = {x["name"]: x for x in d["areas"]}
    assert b["health"] == {"name": "health", "kind": "me", "locked": True, "count": 2}
    assert b["gardenplanner"]["status"] == "active" and d["titles"]["gardenplanner/plan"] == "The plan"
    assert {x["id"] for x in d["disputed"]} == {"homeserver/ram", "homeserver/weak", "homeserver/plan"}
    m = {x["id"][-1]: x for x in d["reports"]}
    assert [m[n]["locked"] for n in "12345"] == [False, True, True, True, True] and d["waiting"] == 1
    assert m["1"]["more"] and len(m["1"]["text"]) == 1500 and len(c.get("/api/report", params={"id": m["1"]["id"]}).json()["text"]) == 2000
    for w in ("report?id=inbox/2026-12-29-pc-00000002", "report?id=../../a", "entry?id=health/x", "entry?id=health/missing"):
        assert c.get(f"/api/{w}").json() == {"error": "Not found"}
    assert c.get("/api/entry?id=gardenplanner/plan").json()["text"] == "Text"
    assert d["agents"] == ["pc"] and d["me"] == "Laptop" and COOKIE not in json.dumps(d)


def settle(c, k, choice, text="", version=2):
    return c.post("/api/settle", json={"id": k, "version": version, "choice": choice, "text": text}, headers=HEADER)


def test_the_old_statement_is_right(a, c):
    assert settle(c, "homeserver/ram", "old").json()["result"] == ["settled: homeserver/ram@3"]
    x = a.memory.store.content["homeserver/ram"]
    assert (x.statement, x.source, x.state, x.version, x.counter_statement) == ("It has 16 GB.", "checked", "valid", 3, "")
    assert x.proof.startswith("free -> 16 · Alex confirmed this on")
    settle(c, "homeserver/weak", "old")
    assert a.memory.store.content["homeserver/weak"].source == "owner"  # The guess is confirmed now


def test_the_new_statement_is_right(a, c):
    settle(c, "homeserver/ram", "new")
    x = a.memory.store.content["homeserver/ram"]
    assert (x.statement, x.source, x.date, x.state) == ("It has 32 GB.", "checked", "2026-12-29", "valid") and x.proof.startswith("dmidecode -> 32")
    settle(c, "homeserver/plan", "new")
    x = a.memory.store.content["homeserver/plan"]
    assert (x.statement, x.kind, x.source) == ("It has 32 GB.", "decision", "owner")


def test_both_are_right(a, c):
    assert settle(c, "homeserver/ram", "both").json()["result"] == ["settled: homeserver/ram@3", "new: homeserver/ram-2@1"]
    i = a.memory.store.content
    assert (i["homeserver/ram"].statement, i["homeserver/ram-2"].statement) == ("It has 16 GB.", "It has 32 GB.") and not a.memory.store.errors


def test_own_answer_beats_even_checked_facts(a, c):
    for text in ("", "x" * 301, "password: secret12345"):
        assert settle(c, "homeserver/ram", "text", text).status_code == 409
    settle(c, "homeserver/ram", "text", "It has 24 GB.\n## broken")
    x = a.memory.store.content["homeserver/ram"]
    assert (x.statement, x.source, x.state) == ("It has 24 GB. ## broken", "owner", "valid")


def test_answer_only_applies_to_what_was_shown(a, c):
    before = c.get("/api/data").json()["disputed"]
    for k, f, w in (("homeserver/ram", 1, "old"), ("homeserver/ram", 2, "nonsense"), ("homeserver/port", 1, "old"), ("does/notexist", 1, "old"), ("health/onioncake", 2, "old")):
        r = settle(c, k, w, version=f)
        assert r.status_code == 409 and r.json()["error"]
    assert c.get("/api/data").json()["disputed"] == before


def test_undo(a, c):
    before = c.get("/api/data").json()["disputed"]
    m = settle(c, "homeserver/ram", "both").json()["report"]
    assert len(c.get("/api/data").json()["disputed"]) == 2

    def undo(x):
        return c.post("/api/undo", json={"report": x}, headers=HEADER)
    assert undo(m).json() == {"undo": True}
    assert c.get("/api/data").json()["disputed"] == before and "homeserver/ram-2" not in a.memory.store.content
    for x in (m, "inbox/2026-12-29-pc-00000001", "HEAD", "--all"):
        assert undo(x).status_code == 409
    assert settle(c, "homeserver/ram", "old").status_code == 200


def test_sign_out_takes_effect_at_once(c):
    assert c.post("/api/sign-out", json={"name": "Laptop"}, headers=HEADER).json() == {"ok": True}
    assert c.get("/api/data").status_code == 401


def test_access_log_only_keeps_calls():
    p, log = AccessLog(), logging.getLogger("second-thoughts-test")
    log.addHandler(p)
    log.setLevel(logging.INFO)
    log.info("%s %s %.0f ms", "pc", "search", 37.2)
    log.info("inbox/x sorted: new")
    assert [r[1:] for r in p.calls] == [("pc", "search", 37)] and len(p.since(60)) == 1
    p.note("pc read 1 ms", time.time() - 100)
    assert len(p.since(60)) == 1


def test_titles(a, tmp_path):
    seen = []

    def model(instructions, text, schema):
        seen.append(text)
        return {"title": [{"number": 1, "title": "Port of the service."}, {"number": 2, "title": "x" * 99}]}
    t = Titles(a.memory.store, tmp_path / "titles.json", model)
    assert t.step() and not t.step() and len(seen) == 1 and HIDDEN not in seen[0]
    assert t.all() == {"homeserver/port": "Port of the service"}
    assert Titles(a.memory.store, tmp_path / "titles.json").all() == t.all()
    (tmp_path / "titles.json").write_text("[broken")
    assert Titles(a.memory.store, tmp_path / "titles.json").all() == {}


def test_titles_only_when_nothing_else_is_due(a, tmp_path):
    for d in a.memory.inbox.folder.glob("*.json"):
        d.unlink()
    r, calls = threading.Lock(), []

    class T:
        def step(self):
            calls.append(1)
            return True
    without = Worker(a.memory.inbox, Sorter(a.memory.store, a.memory.writer, None, r), r)
    assert not without.step()
    w = Worker(a.memory.inbox, without.sorter, r, titles=T())
    n = 0
    while w.step():
        n += 1
    assert n == len(calls) == 40  # daily limit

    def broken(*_):
        raise ModelError("limit")
    w = Worker(a.memory.inbox, without.sorter, r, titles=Titles(a.memory.store, None, broken))
    with pytest.raises(ModelError):
        w.step()


def test_agent_key_works_as_before(a):
    with TestClient(a.net) as c:
        r = c.post("/mcp", headers={"Authorization": f"Bearer {a.token}", "Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        assert r.status_code == 200 and len(r.json()["result"]["tools"]) == 4
    assert Key("web-view", "x").owner is False
