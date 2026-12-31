import threading
from dataclasses import replace

import pytest
from test_operation import AGENT, OWNER_KEY, worker, new, t  # noqa: F401
from second_thoughts.consistency import INSTRUCTIONS, Consistency
from second_thoughts.worker import Worker
from second_thoughts.model import ModelError
from second_thoughts.sorter import Sorter

PLAN = "New document: Wiring\nHow it is connected.\n\n## Sensor\n\n| DATA | Pin 4 |\n| CLOCK | Pin 5 |\n\n## Wind gauge\n\nPULSE at pin 15"


class Model:
    """Finds a passage if a claim and a section contain the agreed words."""
    def __init__(self, *pairs):
        self.pairs, self.calls = pairs, 0

    def __call__(self, instructions, text, schema):
        if instructions != INSTRUCTIONS:
            return new("x")
        self.calls += 1
        head, *parts = text.split("<section ")
        claims = [z for z in head.splitlines() if z[:1].isdigit() and ". [" in z]
        return {"passages": [{"claim": i, "section": j, "sentence": sentence, "explanation": "", "incompatible": True}
                            for word, sentence in self.pairs for i, a in enumerate(claims, 1) if word in a
                            for j, x in enumerate(parts, 1) if sentence in x]}


def entry(t, statement, name, area="weatherstation", key=OWNER_KEY, **f):
    t.report(key, text=statement, **f)
    worker(t, lambda *_: new(statement, area=area, name=name)).step()


@pytest.fixture
def p(t):
    t.report(OWNER_KEY, text="New project: Weatherstation\nNothing has been ordered yet.\n\n## Next steps\n\n- Order parts\n- Soldering", quote="create it")
    t.report(AGENT, text=PLAN, area="weatherstation")
    return t


def compare_all(p, model, file=None):
    p.consistency = Consistency(p.store, file, model)
    n = 0
    while p.consistency.step():
        n += 1
        assert n < 20
    return n


def test_new_entry_makes_status_and_document_outdated(p):
    m = Model(("Pin 7", "| DATA | Pin 4 |"), ("are ordered", "Nothing has been ordered"), ("are ordered", "Order parts"))
    compare_all(p, m)
    assert "OUT OF DATE" not in p.status(AGENT) + p.status(AGENT, "weatherstation") + p.read(AGENT, "weatherstation/wiring")
    entry(p, "DATA is at Pin 7.", "data")
    entry(p, "The parts are ordered.", "parts")
    while p.consistency.step():
        pass
    a = p.status(AGENT, "weatherstation")
    assert a.count("OUT OF DATE, newer is weatherstation/parts@1") == 1 and "> The parts are ordered." in a and "> - Order parts" in a
    assert "weatherstation/wiring@1 (out of date)" in a
    assert "please correct: weatherstation/status, weatherstation/wiring" in p.status(AGENT)
    assert "OUT OF DATE" in p.read(AGENT, "weatherstation/wiring") and "OUT OF DATE" in p.read(AGENT, "weatherstation/wiring", "sensor")
    assert "OUT OF DATE" not in p.read(AGENT, "weatherstation/wiring", "wind-gauge") + p.read(AGENT, "weatherstation/data")
    hits = {b.split("@")[0]: b for b in p.search(AGENT, "DATA sensor pin").split("\n\nweatherstation/")}
    assert "OUT OF DATE, newer is weatherstation/data@1" in p.search(AGENT, "DATA sensor pin") and hits

    # Once the agent corrects the document the note is gone, without asking the model
    p.report(AGENT, text="How it is connected.\n\n## Sensor\n\n| DATA | Pin 7 |", replaces="weatherstation/wiring@1")
    assert "OUT OF DATE" not in p.read(AGENT, "weatherstation/wiring") and "weatherstation/wiring" not in p.status(AGENT)


def test_newer_document_makes_the_entry_old(p):
    entry(p, "DATA is at Pin 7.", "data", observed_on="2026-01-02")
    compare_all(p, Model(("Pin 7", "| DATA | Pin 4 |")))
    assert "OUT OF DATE, newer is weatherstation/wiring@1#sensor" in p.read(AGENT, "weatherstation/data")
    a = p.read(AGENT, "weatherstation/wiring")
    assert "OUT OF DATE" not in a and "older entry still contradicts this, weatherstation/data@1" in a
    assert "please correct: weatherstation/data" in p.status(AGENT)


def test_new_document_is_checked_against_old_entries(p):
    entry(p, "PULSE is at Pin 9.", "pulse", observed_on="2026-01-02")
    compare_all(p, Model())
    m = Model(("Pin 9", "PULSE at pin 15"))
    p.consistency.model = m
    p.report(AGENT, text="New.\n\n## Wind gauge\n\nPULSE at pin 15, soldered", replaces="weatherstation/wiring@1")
    assert p.consistency.step() and not p.consistency.step() and m.calls == 1
    assert "older entry still contradicts this, weatherstation/pulse@1" in p.read(AGENT, "weatherstation/wiring")


def test_invalid_entry_makes_document_outdated(p):
    entry(p, "PULSE is at pin 15.", "pulse")
    compare_all(p, Model(("no longer true: PULSE", "PULSE at pin 15")))
    assert "OUT OF DATE" not in p.read(AGENT, "weatherstation/wiring")
    p.report(OWNER_KEY, text="no longer true", replaces="weatherstation/pulse@1", quote="gone")
    while p.consistency.step():
        pass
    assert "> This is no longer true: PULSE is at pin 15." in p.read(AGENT, "weatherstation/wiring")


def test_locked_content_does_not_shine_through(p):
    entry(p, "Alex must not solder because of quartz fever.", "quartz", area="health")
    p.consistency = Consistency(p.store, None, Model(("because of quartz fever", "- Soldering")))
    while p.consistency.step():
        pass
    assert "because of quartz fever" in p.status(OWNER_KEY, "weatherstation")
    for a in (p.status(AGENT, "weatherstation"), p.status(AGENT), p.read(AGENT, "weatherstation/status"), p.search(AGENT, "soldering steps")):
        assert "quartz" not in a and "health" not in a and "OF DATE" not in a and "correct:" not in a


def test_nothing_is_checked_twice_even_after_a_restart(p, tmp_path_factory):
    file = tmp_path_factory.mktemp("d") / "consistency.json"
    entry(p, "DATA is at Pin 7.", "data")
    m = Model(("Pin 7", "| DATA | Pin 4 |"))
    assert compare_all(p, m, file) >= 2 and len(p.consistency.passages) == 1
    m.calls = 0
    assert compare_all(p, m, file) == 0 and m.calls == 0 and "OUT OF DATE" in p.read(AGENT, "weatherstation/wiring")
    file.write_text("broken")
    assert compare_all(p, m, file) >= 2 and len(p.consistency.passages) == 1


def test_two_passages_in_the_same_section(p):
    entry(p, "Everything is soldered.", "done")
    compare_all(p, Model(("is soldered", "Order parts"), ("is soldered", "- Soldering")))
    a = p.status(AGENT, "weatherstation")
    assert a.count("Affected:") == 1 and "> - Order parts\n> - Soldering" in a.split("Affected:")[1]


def test_invented_passages_and_numbers_are_dropped(p):
    entry(p, "DATA is at Pin 7.", "data")
    s = {"claim": 1, "section": 1, "sentence": "The moon is made of cheese and flies away.", "explanation": "", "incompatible": True}
    everything = [s, {**s, "claim": 9}, {**s, "section": 0}, {**s, "section": 99}, {**s, "sentence": ""},
            {**s, "sentence": "Nothing has been ordered", "incompatible": False}]
    compare_all(p, lambda *_: {"passages": everything})
    assert p.consistency.passages == []


def test_model_error_is_retried_and_reports_come_first(p):
    broken = [True]

    def model(instructions, text, schema):
        if instructions == INSTRUCTIONS and broken[0]:
            raise ModelError("limit")
        return Model(("Pin 7", "| DATA | Pin 4 |"))(instructions, text, schema) if instructions == INSTRUCTIONS else new("DATA is connected to Pin 7.", area="weatherstation", name="data")
    lock = threading.Lock()
    p.consistency = Consistency(p.store, None, model, lock)
    a = p.worker = Worker(p.inbox, Sorter(p.store, p.writer, model, lock), lock, consistency=p.consistency)
    p.report(AGENT, text="DATA at 7")
    assert a.step() and p.inbox.open_reports() == [] and "weatherstation/data" in p.store.content
    with pytest.raises(ModelError):
        a.step()
    broken[0] = False
    while a.step():
        pass
    assert len(p.consistency.passages) == 1 and not a.problem


def test_statement_of_a_document_can_be_found(p):
    assert "Nothing has been ordered" in p.search(replace(AGENT), "has been ordered")
    assert "Nothing has been ordered" in p.read(AGENT, "weatherstation/status", "start")
