import json
import sys

import pytest
from test_operation import AGENT, OWNER_KEY, WEB, worker, new, project, t  # noqa: F401
from second_thoughts import import_notes
from second_thoughts.inbox import classify

PLAN = "New document: Wiring\nHow everything is connected.\n\n## Sensor\n\n| A | B |\n|---|---|\n| DATA | Pin 4 |\nStatus: whatever"
TEXT = PLAN.split("\n", 2)[2].strip("\n")


def test_document_arrives_word_for_word_and_can_be_changed(t):
    project(t)
    assert t.report(AGENT, text=PLAN, area="weatherstation") == "Entered at once: new document: weatherstation/wiring@1"
    d = t.store.content["weatherstation/wiring"]
    assert d.text == TEXT and d.statement == "How everything is connected." and d.source == "guess" and not d.status
    assert "Documents: weatherstation/wiring@1" in t.status(AGENT, "weatherstation")
    assert "Pin 4" in t.read(AGENT, "weatherstation/wiring", "sensor")
    a = t.report(AGENT, text="Newly connected.\n\n" + TEXT.replace("Pin 4", "Pin 7"), replaces="weatherstation/wiring@1", proof="is soldered")
    d = t.store.content["weatherstation/wiring"]
    assert a.endswith("document changed: weatherstation/wiring@2") and "Pin 7" in d.text and "Pin 4" not in d.text
    # Now it is checked: nothing works without proof any more, nor with an outdated version
    assert "better proof" in t.report(AGENT, text="Different.\n\nx", replaces="weatherstation/wiring@2")
    assert "current version is" in t.report(AGENT, text="Different.\n\nx", replaces="weatherstation/wiring@1", proof="b")
    assert t.store.content["weatherstation/wiring"] == d


def test_document_limits(t):
    project(t)
    t.report(AGENT, text=PLAN, area="weatherstation")
    for s, fields, reason in ((AGENT, {"text": PLAN}, "name the area"), (AGENT, {"text": PLAN}, "area"),
                             (AGENT, {"text": PLAN, "area": "weatherstation"}, "already exists"),
                             (AGENT, {"text": "New document: Empty\nOnly one sentence.", "area": "weatherstation"}, "statement"),
                             (AGENT, {"text": "New document:\nSentence.\nText", "area": "weatherstation"}, "title"),
                             (AGENT, {"text": "New document: Status\nSentence.\nText", "area": "weatherstation"}, "already exists"),
                             (AGENT, {"text": "New document: Secret\nSentence.\nText", "area": "health"}, "not found"),
                             (AGENT, {"text": "no longer true", "replaces": "weatherstation/wiring@1"}, "Only Alex"),
                             (AGENT, {"text": "no longer true", "replaces": "weatherstation/status@1"}, "not withdrawn")):
        a = t.report(s, **fields)
        assert a.startswith("NOT ACCEPTED") and reason in a, (fields, a)
    assert t.inbox.open_reports() == [] and t.store.content["weatherstation/wiring"].version == 1
    t.report(OWNER_KEY, text="no longer true", replaces="weatherstation/wiring@1", quote="gone")
    assert "Wiring" not in t.status(AGENT, "weatherstation") and "wiring" not in t.search(AGENT, "Sensor DATA")


@pytest.mark.parametrize("proof", ["", "https://a.example", "curl -> ok"])
def test_web_agent_cannot_touch_status_or_documents(t, proof):
    project(t)
    t.report(AGENT, text=PLAN, area="weatherstation")
    before = dict(t.store.content)
    for fields in ({"text": "Wrong", "replaces": "weatherstation/status@1"}, {"text": "F\n\nx", "replaces": "weatherstation/wiring@1"},
                   {"text": "New document: Evil\nSentence.\nText", "area": "weatherstation"}):
        assert "web access" in t.report(WEB, proof=proof, **fields)
    assert t.store.content == before


def test_topic_named_like_a_document(t):
    project(t)
    t.report(AGENT, text=PLAN, area="weatherstation")
    for x in ("one", "two"):
        t.report(AGENT, text=x)
        worker(t, lambda *_, x=x: new(f"Sentence {x}.", area="weatherstation", topic="Wiring", name=x)).step()
    assert {"weatherstation/one", "weatherstation/two", "weatherstation/wiring"} <= set(t.store.content) and not t.store.errors
    assert len(t.store.topics) == 1


def test_old_note_is_no_proof(t):
    assert classify(OWNER_KEY, "Old notes: a.md", "") == ("guess", False)
    assert classify(OWNER_KEY, "Old notes: a.md", "it is so") == ("owner", True)
    t.report(OWNER_KEY, text="x", proof="Old notes: a.md", quote="do it that way")
    worker(t, lambda *_: new("It is so.", name="so", kind="decision")).step()
    assert t.store.content["knowledge/so"].proof == "Old notes: a.md · Alex: do it that way"
    t.report(AGENT, text="y", quote="supposedly")
    worker(t, lambda *_: new("It is different.", name="different")).step()
    assert t.store.content["knowledge/different"].proof == "According to the sender, Alex: supposedly"


def test_import_takes_the_same_path(t, tmp_path, monkeypatch, capsys):
    file = tmp_path / "u.json"
    file.write_text(json.dumps([{"text": "New project: Weatherstation\nA box.", "quote": "yes", "proof": "Old notes: a.md"},
                                 {"text": PLAN, "area": "weatherstation", "observed_on": "2026-12-25"},
                                 {"text": "One sentence.", "area": "weatherstation"}, {"text": "x", "area": "missing"}]), encoding="utf-8")
    monkeypatch.setenv("SECOND_THOUGHTS_DATA", str(t.inbox.repo))
    monkeypatch.setattr(sys, "argv", ["import", str(file)])
    with pytest.raises(SystemExit) as e:
        import_notes.main()
    t.store.refresh()
    assert e.value.code == 1 and t.store.content["weatherstation/wiring"].text == TEXT
    assert [m.text for m in t.inbox.open_reports()] == ["One sentence."] and "NOT ACCEPTED" in capsys.readouterr().out
