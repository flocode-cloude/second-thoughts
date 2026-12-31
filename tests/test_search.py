import numpy as np
import pytest
from second_thoughts.format import Document, Entry, Topic, render
from second_thoughts.search import Search, sections


def e(k, statement, **w):
    return Entry(k, statement, "fact", "guess", "2026-12-29", **w)


@pytest.fixture
def folder(tmp_path):
    def put(name, x):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render(x), encoding="utf-8")
    put("projects/homeserver.md", Topic("homeserver/network", "Network", "k", ["Wi-Fi"], [
        e("homeserver/port", "The service runs on port 3000."), e("homeserver/old", "The port was 2000.", state="invalid")]))
    put("me/health.md", Topic("health/routine", "Routine", "k", [], [e("health/port", "Port and stretching.")]))
    put("archive/old.md", Topic("archive/old", "Old", "k", [], [e("archive/port", "Port in the archive.")]))
    put("projects/doc.md", Document("gardenplanner/plan", "Plan", "fact", "guess", "2026-12-29", title="Plan",
         text="## Databasestructure\nTables\n\n## Costs\nServer\n\n## Costs\nAdvertising"))
    return tmp_path


def adr(s, f, **w):
    return [t.address for t in s.search(f, **w)]


def test_finds_and_hides(folder):
    s = Search(":memory:")
    s.rebuild(folder)
    assert set(adr(s, "Port")) == {"homeserver/port", "health/port"}
    assert adr(s, "structure") == ["gardenplanner/plan#databasestructure"]
    assert adr(s, "Costs advertising")[0] == "gardenplanner/plan#costs-2"


def test_locking_areas(folder):
    s = Search(":memory:", lambda t, query: np.ones((len(t), 2)), "equal")
    s.rebuild(folder)
    assert not any(a.startswith("health") for a in adr(s, "Port", areas=["homeserver", "gardenplanner"]))
    assert adr(s, "Port", areas=[]) == []


def test_special_characters_break_nothing(folder):
    s = Search(":memory:")
    s.rebuild(folder)
    for f in ('"', "", "* OR NEAR(", "port\" OR x", "???", "a-b:c", "'; drop table word"):
        s.search(f)
    assert adr(s, "Port")


def test_only_recomputes_what_changed(folder):
    counted = []
    def embed(t, query):
        counted.append(len(t))
        return np.ones((len(t), 2))
    s = Search(":memory:", embed, "m")
    s.rebuild(folder)
    before = len(counted)
    s.rebuild(folder)
    assert before and len(counted) == before


def test_heading_inside_a_code_block():
    assert [w for w, _ in sections("a\n```\n## no\n```\n## yes\nb")] == [[], ["yes"]]
