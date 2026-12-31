"""Counting which entries get used, and setting aside what nobody needs."""
import json
import logging
from datetime import date

import pytest
from starlette.testclient import TestClient
from test_operation import AGENT, OWNER_KEY, new, project, t, worker  # noqa: F401
from test_web import HEADER, HIDDEN, a, c  # noqa: F401
from second_thoughts.consistency import Consistency
from second_thoughts.keys import Key
from second_thoughts.usage import Usage

FULL = Key("pc", "x", full=True, owner=True)
TODAY = date.today().isoformat()


def aside(c, id, version=1):
    return c.post("/api/set-aside", json={"id": id, "version": version}, headers=HEADER)


def test_reading_and_finding_are_counted_apart(a):
    m = a.memory
    m.call(FULL, "read", id="homeserver/port@7")  # an old version is the same entry
    m.call(FULL, "read", id="gardenplanner/status", section="open")
    m.call(FULL, "status", project="gardenplanner")
    m.call(FULL, "search", query="The service runs on port 3000")
    u = m.usage.all()
    assert u["homeserver/port"]["pc"] == [1, TODAY, 1, TODAY] and u["gardenplanner/status"]["pc"][0] == 2
    m.call(Key("phone", "x"), "read", id="homeserver/port")
    assert m.usage.all()["homeserver/port"]["phone"] == [1, TODAY, 0, ""]


def test_a_call_counts_every_entry_once(t):
    project(t)
    t.report(OWNER_KEY, text="New document: Wiring\nHow it is wired.\n\n## Sensor\n\nwiring sensor\n\n## Power\n\nwiring power\n\n## Wind\n\nwiring wind", area="weatherstation")
    assert t.call(AGENT, "search", query="wiring").count("weatherstation/wiring@1#") > 1  # several sections, one document
    assert t.usage.all() == {"weatherstation/wiring": {"agent": [0, "", 1, TODAY]}}


def test_what_does_not_count(a, c):
    m = a.memory
    m.call(FULL, "status")  # the list of all projects
    m.call(FULL, "report", text="Something new")
    m.call(FULL, "read", id="does/not-exist")
    m.call(FULL, "read", id="inbox/2026-12-29-pc-00000001")
    m.store.index.search("port", 5, for_sorter=True)  # the sorter
    Consistency(m.store).next_jobs()
    for w in ("data", "entry?id=homeserver/port", "report?id=inbox/2026-12-29-pc-00000001"):
        assert c.get(f"/api/{w}").status_code == 200
    assert m.usage.all() == {}


def test_locked_areas_are_never_counted_or_shown(a, c, tmp_path, caplog):
    m = a.memory
    m.usage = Usage(tmp_path / "usage.json")
    with caplog.at_level(logging.INFO):
        assert HIDDEN in m.call(FULL, "read", id="health/x") and HIDDEN in m.call(FULL, "search", query=HIDDEN)
    m.usage.save()
    assert m.usage.all() == {} and "health" not in m.usage.file.read_text() and "health" not in caplog.text
    # not even if the area was locked later on and old counts are still there
    m.usage.entries["health/x"] = {"pc": [3, TODAY, 0, ""]}
    assert c.get("/api/data").json()["usage"]["entries"] == {}


def test_a_call_over_the_network_is_counted(a):
    with TestClient(a.net) as c:
        r = c.post("/mcp", headers={"Authorization": f"Bearer {a.token}", "Accept": "application/json, text/event-stream"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read", "arguments": {"id": "homeserver/port"}}})
        assert "port 3000" in r.text
    assert a.memory.usage.all() == {"homeserver/port": {"pc": [1, TODAY, 0, ""]}}


def test_an_error_while_counting_costs_no_answer(a):
    def broken(*_):
        raise RuntimeError("disk full")
    a.memory.usage.count = broken
    assert "port 3000" in a.memory.call(FULL, "read", id="homeserver/port")


def test_counts_survive_a_restart_and_a_broken_file(tmp_path):
    f = tmp_path / "usage.json"
    u = Usage(f)
    u.since = "2026-12-03"
    u.count("pc", ["a/b"], ["a/c"])
    assert not f.exists()  # collected first
    u.save()
    assert json.loads(f.read_text())["since"] == "2026-12-03"
    u = Usage(f)
    u.count("pc", ["a/b"])
    assert u.since == "2026-12-03" and u.all()["a/b"]["pc"][0] == 2
    u.save()
    for broken in ("[broken", "[]", '{"since": "x", "entries": {}}', '{"since": "2026-12-03", "entries": {"a/b": {"pc": [1]}}}'):
        f.write_text(broken)
        assert Usage(f).all() == {} and Usage(f).since == TODAY
    u.file = tmp_path / "missing" / "usage.json"
    u.save()  # no folder, no exception


def test_set_aside_and_bring_back(a, c):
    s = a.memory.store
    before = s.content["homeserver/port"]
    r = aside(c, "homeserver/port").json()
    x = s.content["homeserver/port"]
    assert r["result"] == ["set aside: homeserver/port@2"] and x.state == "invalid" and x.statement == before.statement
    assert "homeserver/port" not in {e["id"] for b in c.get("/api/data").json()["areas"] for e in b.get("entries", [])}
    assert "port 3000" not in a.memory.search(FULL, "service port 3000") and "SET ASIDE" in a.memory.read(FULL, "homeserver/port")
    assert c.post("/api/undo", json={"report": r["report"]}, headers=HEADER).json() == {"undo": True}
    assert s.content["homeserver/port"] == before


def test_checked_facts_and_documents_can_be_set_aside(a, c):
    s = a.memory.store
    c.post("/api/settle", json={"id": "homeserver/ram", "version": 2, "choice": "old"}, headers=HEADER)
    proof = s.content["homeserver/ram"].proof
    assert s.content["homeserver/ram"].source == "checked" and aside(c, "homeserver/ram", 3).status_code == 200
    assert s.content["homeserver/ram"].state == "invalid" and s.content["homeserver/ram"].proof.endswith(proof)
    assert aside(c, "gardenplanner/plan").status_code == 200 and s.content["gardenplanner/plan"].state == "invalid" and not s.errors


@pytest.mark.parametrize("id, version", [("gardenplanner/status", 1), ("homeserver/ram", 2), ("homeserver/port", 9), ("health/x", 1), ("does/not-exist", 1)])
def test_what_cannot_be_set_aside(a, c, id, version):
    """Project status, something disputed, an outdated view, locked areas, nothing at all."""
    before = dict(a.memory.store.content)
    r = aside(c, id, version)
    assert r.status_code == 409 and a.memory.store.content == before
    if id.startswith("health"):
        assert r.json()["error"] == aside(c, "does/not-exist").json()["error"]  # no hint that it exists


def test_set_aside_is_not_the_same_as_wrong(t):
    """The consistency check must not call a document outdated because of it."""
    t.report(OWNER_KEY, text="The port is 3000.", proof="ss -> 3000")
    worker(t, lambda *_: new("The port is 3000.", name="port")).step()
    e = t.store.content["knowledge/port"]
    x = Consistency(t.store)
    assert [j.claims for j in x.next_jobs()] == [[e]]
    m = t.inbox.report(OWNER_KEY, "No longer needed", quote="no longer needed")
    t.writer.set_aside(m, e.id, e.version)
    x = Consistency(t.store, model=lambda *_: pytest.fail("nothing to ask"))
    assert [j.claims for j in x.next_jobs()] == [[]] and x.step() and not x.step()
