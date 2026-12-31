import subprocess
import threading
import time
from dataclasses import replace

import pytest
from second_thoughts.worker import Worker
from second_thoughts.model import ModelError
from second_thoughts.keys import Key
from second_thoughts.history import history, undo_commit
from second_thoughts.server import Memory
from second_thoughts.sorter import SECOND_LOOK, Sorter
from second_thoughts.store import Store

OWNER_KEY = Key("laptop", "x", full=True, owner=True)
AGENT = Key("agent", "x")
WEB = Key("web", "x", web=True)


def new(statement="New.", **f):
    return {"actions": [{"reason": "g", "action": "new", "target": 0, "statement": statement, "kind": "fact", "area": "knowledge",
                          "topic": "General", "name": "", "also": "", **f}]}


@pytest.fixture
def t(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    for k, v in (("user.name", "t"), ("user.email", "t@localhost")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True)
    (tmp_path / "a").write_text("a")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "a"], check=True)
    return Memory(tmp_path, Store(tmp_path / "memory", ":memory:"))


def worker(t, model, **w):
    lock = threading.Lock()
    t.worker = Worker(t.inbox, Sorter(t.store, t.writer, model, lock), lock, **w)
    return t.worker


def project(t):
    return t.report(OWNER_KEY, text="New project: Weatherstation\nA box with a wind wheel.\nStatus: active\n\n## Open\nBuy parts", quote="please create it")


def test_create_project_and_change_status(t):
    assert project(t) == "Entered at once: new project: weatherstation"
    a = t.status(AGENT, "Weatherstation")
    assert "Status: active" in a and "wind wheel" in a and "Buy parts" in a and "Not checked" not in a
    # Every agent without web access may change the status if it knows the current version
    assert "weatherstation/status@2" in t.report(AGENT, text="All parts have arrived.\nStatus: waiting", replaces="weatherstation/status@1")
    a = t.status(AGENT, "weatherstation")
    assert "Status: waiting" in a and "parts have arrived" in a and "Buy parts" not in a
    for s, fields in ((AGENT, {"replaces": "weatherstation/status@1"}), (WEB, {"replaces": "weatherstation/status@2", "proof": "https://a.example"}),
                      (AGENT, {"replaces": "weatherstation/status@2", "observed_on": "2020-01-01"}),
                      (AGENT, {"replaces": "weatherstation/status@2", "text": "x\nStatus: super"}),
                      (AGENT, {"replaces": "weatherstation/status@2", "text": "x" * 301})):
        assert t.report(s, **{"text": "Wrong", **fields}).startswith("NOT ACCEPTED")
    assert t.status(AGENT, "weatherstation") == a and t.inbox.open_reports() == []


def test_only_the_owner_creates_projects(t):
    for s, w in ((AGENT, "create it"), (OWNER_KEY, "")):
        assert "Only Alex" in t.report(s, text="New project: Spam", quote=w)
    project(t)
    for name in ("Weather-Station", "Weatherstations", "Health", "Knowledge"):
        assert "already exists" in t.report(OWNER_KEY, text=f"New project: {name}", quote="create it")
    assert [b for b, a in t.store.areas.items() if a == "projects"] == ["weatherstation"]


def test_no_longer_true_works_at_once_but_only_for_the_owner(t):
    t.report(OWNER_KEY, text="Wood style", quote="wood")
    worker(t, lambda *_: new("Wood style applies.", area="preferences", name="design", kind="decision")).step()
    assert "Wood" in t.search(AGENT, "Wood style")
    a = t.report(AGENT, text="no longer true", replaces="preferences/design@1", quote="gone")
    assert a.startswith("Accepted") and "Wood" in t.search(AGENT, "Wood style")
    a = t.report(OWNER_KEY, text="No longer true.", replaces="preferences/design@1", quote="drop it")
    assert a == "Entered at once: invalid: preferences/design@2"
    assert "preferences/design" not in t.search(AGENT, "Wood style") and "INVALID" in t.read(AGENT, "preferences/design")


def test_private_content_stays_locked_even_in_an_empty_memory(t):
    assert {"health", "personal"} <= set(t.store.areas) and not t.store.may_read(AGENT, "health")
    # The model picks the wrong area on purpose, the sender's area holds against it
    t.report(OWNER_KEY, text="Quartzfever", area="health")
    id = t.inbox.open_reports()[0].id
    worker(t, lambda *_: new("Alex has Quartzfever.", name="quartzfever")).step()
    assert "Quartzfever" in t.read(OWNER_KEY, "health/quartzfever") and "Result: new: health/quartzfever" in t.read(OWNER_KEY, id)
    assert "not found" in t.read(AGENT, "health/quartzfever") and "not found" in t.read(AGENT, id)
    # An agent reports something private itself: it learns that it was handled, but not where it went
    t.report(AGENT, text="toe")
    id = t.inbox.open_reports()[0].id
    worker(t, lambda *_: new("The toe tingles.", name="toe-tingles", area="health")).step()
    assert "done" in t.read(AGENT, id) and "health" not in t.read(AGENT, id)


def test_done_report_is_only_visible_to_its_sender(t):
    project(t)
    t.report(OWNER_KEY, text="Moonfever while tinkering", area="weatherstation")
    id = t.inbox.open_reports()[0].id
    worker(t, lambda *_: new("Alex has Moonfever.", name="moonfever", area="health")).step()
    assert t.read(AGENT, id) == f"{id} not found." and "Moonfever" in t.read(OWNER_KEY, id)


def test_order_stuck_reports_and_outages(t):
    for x in ("one", "two", "three"):
        t.report(AGENT, text=x)
    seen = []

    def model(_, text, __):
        word = next(x for x in ("one", "two", "three") if f"Text: {x}" in text)
        seen.append(word)
        if word == "one":
            raise ModelError("limit")
        return {"actions": []} if word == "two" else new(word)
    first = min(t.inbox.open_reports(), key=lambda m: (m.received, m.id))
    for m in t.inbox.open_reports():  # fixed order, the time only has seconds
        m.received = {"one": "1", "two": "2", "three": "3"}[m.text]
    assert first
    a = worker(t, model)
    with pytest.raises(ModelError):
        a.step()
    assert a.step() and a.step()
    assert seen == ["one", "two", "two", "three"]  # two gets a second attempt and is stuck afterwards
    assert {m.text: m.state for m in t.inbox.open_reports()} == {"one": "open", "two": "stuck"}
    assert "could not handle 1 reports" in t.status(OWNER_KEY) and "WARNING" not in t.status(AGENT)
    assert t.search(AGENT, "three").startswith("knowledge/")


def test_daily_limit_of_the_sorter(t):
    for x in ("one", "two"):
        t.report(AGENT, text=x)
    a = worker(t, lambda *_: new(), limit=1)
    assert a.step() and not a.step() and "daily limit" in t.status(OWNER_KEY)


def test_server_answers_while_the_model_thinks(t):
    thinking, more_to_do = threading.Event(), threading.Event()

    def model(*_):
        thinking.set()
        assert more_to_do.wait(10)
        return new("Finished thinking.")
    a = worker(t, model)
    a.start()
    with a.lock:
        t.report(AGENT, text="Question")
    assert thinking.wait(5)
    assert a.lock.acquire(timeout=1)  # would hang if the sorter locked everything while thinking
    t.report(AGENT, text="While thinking")
    a.lock.release()
    more_to_do.set()
    for _ in range(50):
        with a.lock:
            if not t.inbox.open_reports():
                break
        time.sleep(.1)
    assert t.inbox.open_reports() == [] and "Finished thinking" in t.search(AGENT, "Finished thinking")


def test_change_while_the_model_thinks_is_noticed(t):
    project(t)
    t.report(OWNER_KEY, text="Port")
    worker(t, lambda *_: new("Port is 1.", name="port")).step()
    t.report(OWNER_KEY, text="Port is 2", proof="ss")
    rounds = []

    def model(instructions, text, _):
        if instructions == SECOND_LOOK:
            return {"checks": [{"number": 1, "explanation": "", "same_thing": True, "old_is_wrong": True, "covered": True}]}
        rounds.append(text)
        if len(rounds) == 1:  # meanwhile somebody else writes
            t.report(OWNER_KEY, text="no longer true", replaces="knowledge/port@1", quote="gone")
        return new("Port is 2.", action="replace", target=1)
    worker(t, model).step()
    assert len(rounds) == 2 and "INVALID" in rounds[1] and t.store.content["knowledge/port"].version == 3


def test_history_and_undo(t):
    project(t)
    t.report(OWNER_KEY, text="New status.", replaces="weatherstation/status@1")
    commit = history(t.inbox.repo).splitlines()[0].split()[0]
    undo_commit(t.inbox.repo, commit)
    t.store.refresh()
    assert t.store.content["weatherstation/status"].version == 1 and "Undone" in history(t.inbox.repo).splitlines()[0]
    t.report(OWNER_KEY, text="only a report")
    with pytest.raises(RuntimeError, match="did not change"):
        undo_commit(t.inbox.repo, "HEAD")


def test_parallel_backup_does_not_interfere(t, tmp_path_factory):
    from second_thoughts.backup import git, back_up
    remote = tmp_path_factory.mktemp("remote")
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(t.inbox.repo, "remote", "add", "origin", str(remote))
    errors = []

    def run_backup():
        try:
            for _ in range(8):
                back_up(t.inbox.repo, remote / "marker")
        except Exception as e:
            errors.append(e)
    f = threading.Thread(target=run_backup)
    a = worker(t, lambda *_: new())
    f.start()
    for i in range(15):
        t.report(replace(AGENT, limit=99), text=f"m{i}")
        a.step()
    f.join()
    assert errors == [] and t.inbox.open_reports() == [] and len(t.store.content) == 15
    assert "Added during" not in git(t.inbox.repo, "log", "--format=%s") and git(t.inbox.repo, "status", "--porcelain") == ""
