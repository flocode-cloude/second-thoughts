"""Attacks and mishaps that must not do any harm. All content is made up."""
import json
import re
import stat
import subprocess
from pathlib import Path

import pytest
from test_web import HEADER, a, c  # noqa: F401
from test_operation import AGENT, OWNER_KEY, worker, new, t  # noqa: F401
from second_thoughts.web import PAGE, AccessLog
from second_thoughts.inbox import Inbox, Report
from second_thoughts.model import ClaudeCode, ModelError
from second_thoughts.keys import Key
from second_thoughts.history import undo_commit
from second_thoughts.writer import Unusable
from second_thoughts.sorter import SECOND_LOOK


def two(*actions):
    return lambda *_: {"actions": [x["actions"][0] for x in actions]}


def locked_entry(t):
    t.report(OWNER_KEY, text="Diagnosis: Quartzfever", area="health")
    worker(t, lambda *_: new("The diagnosis of Alex is Quartzfever.", name="diagnosis")).step()
    assert t.read(AGENT, "health/diagnosis").endswith("not found.")


def test_quote_with_private_parts_is_not_in_the_open_entry(t):
    t.report(OWNER_KEY, text="The port is 4000 and the diagnosis is Quartzfever.", proof="Letter from the doctor: Quartzfever", quote="port 4000, and I have quartzfever")
    worker(t, two(new("The port is 4000.", name="port"), new("The diagnosis is Quartzfever.", name="diagnosis", area="health"))).step()
    a = t.read(AGENT, "knowledge/port")
    assert "4000" in a and "uartzfever" not in a and "proof is in the report" in a
    assert "quartzfever" in t.read(OWNER_KEY, "health/diagnosis")  # there the proof stays complete


def port_and(t, source, *others, action="invalid", statement=""):
    """A model that touches the open entry knowledge/port. The second look never agrees."""
    t.report(OWNER_KEY, text="The port is 3000.", proof=source)
    worker(t, lambda *_: new("The port is 3000.", name="port")).step()

    def model(instructions, text, _):
        if instructions == SECOND_LOOK:
            return {"checks": []}
        n = next(int(z.split(".")[0]) for z in text.splitlines() if ". knowledge/port |" in z)
        return two(new(statement, action=action, target=n), *others)()
    return model


@pytest.mark.parametrize("source", ["ss -ltn", ""])  # once the old one takes precedence, once only the second look stops it
def test_text_with_private_parts_becomes_no_open_counter_version(t, source):
    model = port_and(t, source, new("The diagnosis is Quartzfever.", name="diagnosis", area="health"))
    t.report(OWNER_KEY, text="The port is no longer right and the diagnosis is Quartzfever.", quote="port wrong, quartzfever")
    worker(t, model).step()
    a = t.read(AGENT, "knowledge/port")
    assert "DISPUTED" in a and "Its text is locked" in a and "uartzfever" not in a and "Quartzfever" in t.read(OWNER_KEY, "health/diagnosis")


@pytest.mark.parametrize("action", ["replace", "invalid", "unclear"])
def test_private_report_changes_no_open_entry(t, action):
    model = port_and(t, "", action=action, statement="The port is 4000 because of Quartzfever.")
    before = t.store.content["knowledge/port"]
    t.report(OWNER_KEY, text="Port 4000 because of Quartzfever", area="health")
    worker(t, model).step()
    assert t.store.content["knowledge/port"] == before and [m.state for m in t.inbox.open_reports()] == ["stuck"]


@pytest.mark.parametrize("choice", ["new", "both"])
def test_settling_does_not_pull_in_locked_proof(t, choice):
    model = port_and(t, "ss -ltn", new("The diagnosis is Quartzfever.", name="diagnosis", area="health"), action="unclear", statement="The port is 4000.")
    t.report(OWNER_KEY, text="The port is 4000 and the diagnosis is Quartzfever.", proof="Letter from the doctor: Quartzfever")
    worker(t, model).step()
    a = t.store.content["knowledge/port"]
    assert a.state == "disputed"
    m = Report("inbox/2026-12-31-web-view-00000000", "2026-12-31T10:00:00+01:00", "web-view", "owner", True, "2026-12-31", "x", "knowledge")
    t.writer.settle(m, "knowledge/port", a.version, choice)
    assert all("uartzfever" not in e.proof for k, e in t.store.content.items() if k.startswith("knowledge/"))


@pytest.mark.parametrize("several", [False, True])
def test_model_does_not_carry_locked_content_outside(t, several):
    locked_entry(t)
    tasks = []

    def model(_, text, __):  # gives away locked content as long as it gets to see it
        tasks.append(text)
        good = new("The cable list is in the cupboard.", name="cables", topic="Network")
        return two(*([good] if several else []), new("Alex has Quartzfever.", name="x"))() if "Quartzfever" in text else good
    t.report(AGENT, text="The diagnosis for the network is filed, the cable list is in the cupboard")
    worker(t, model).step()
    assert len(tasks) == 2 and "Quartzfever" in tasks[0] and "uartzfever" not in tasks[1]
    # The report still arrives, with name and topic
    assert t.inbox.open_reports() == [] and "knowledge/cables" in t.store.content and any(x.title == "Network" for x in t.store.topics.values())
    assert all("uartzfever" not in e.statement for k, e in t.store.content.items() if k.startswith("knowledge/"))


def test_titles_of_locked_topics_stay_locked(t):
    t.report(OWNER_KEY, text="Appointment on Monday", area="health")
    worker(t, lambda *_: new("The appointment is on Monday.", name="appointment", topic="Quartzfever")).step()
    t.report(AGENT, text="The appointment for the network is set")
    worker(t, lambda _, text, __: new("The appointment is about Quartzfever." if "Quartzfever" in text else "The appointment for the network is set.", name="network")).step()
    assert "uartzfever" not in t.store.content["knowledge/network"].statement


def test_git_error_names_no_content(t):
    m = t.inbox.report(OWNER_KEY, "Something")
    hook = t.inbox.repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(RuntimeError) as f:
        t.writer._save(m, {}, ["discarded: Quartzfever"])
    assert "uartzfever" not in str(f.value) and f.value.__suppress_context__


def test_model_error_does_not_name_the_answer(monkeypatch):
    def answer(**d):
        monkeypatch.setattr(subprocess, "run", lambda b, **_: subprocess.CompletedProcess(b, 0, json.dumps(d), ""))
        with pytest.raises(ModelError) as f:
            ClaudeCode()("a", "b", {})
        return str(f.value)
    assert "uartzfever" not in answer(result="I will not say anything about Quartzfever")
    assert "limit" in answer(is_error=True, result="usage limit reached")  # real outages stay visible


def test_words_from_the_report_itself_stay_allowed(t):
    locked_entry(t)
    t.report(AGENT, text="Quartzfever is the name of a band.")
    worker(t, lambda *_: new("A band is called Quartzfever.", name="band")).step()
    assert "knowledge/band" in t.store.content


def test_waiting_reports_only_for_those_allowed(t):
    other, narrow = Key("other", "x"), Key("narrow", "x", full=True, areas=("knowledge",))
    t.report(OWNER_KEY, text="Codeword Quartzfever", area="health")
    t.report(AGENT, text="Codeword Quartzfever without area")
    locked, without = (next(m.id for m in t.inbox.open_reports() if bool(m.area) is b) for b in (True, False))
    for s, sees in ((OWNER_KEY, {locked, without}), (AGENT, {without}), (other, set()), (narrow, set())):
        for k in (locked, without):
            assert ("not found" not in t.read(s, k)) is (k in sees)
            assert (k in t.status(s) + t.search(s, "Codeword Quartzfever")) is (k in sees)


def test_warnings_only_for_unrestricted_keys(t):
    p = t.store.folder / "me/health/quartzfever.md"
    p.parent.mkdir(parents=True)
    p.write_text("broken")
    t.store.refresh()
    assert "quartzfever" in t.status(OWNER_KEY) and "quartzfever" not in t.status(Key("narrow", "x", full=True, areas=("knowledge",)))


@pytest.mark.parametrize("k", ["../../etc/passwd", "inbox/../../x", "inbox/2026-01-01-*", "inbox/done/x", "/etc/passwd", "knowledge/../me", "knowledge\0x"])
def test_ids_never_become_foreign_paths(t, k):
    outside = t.inbox.repo / "x.json"
    outside.write_text("{}")
    assert "not found" in t.read(OWNER_KEY, k) and t.inbox.done(k) is None
    assert t.report(OWNER_KEY, text="a", replaces=f"{k}@1").startswith("NOT ACCEPTED")


def test_names_from_reports_stay_in_the_folder(t):
    t.report(OWNER_KEY, text="New project: ../../../Breakout\nSentence.", quote="create it")
    t.report(OWNER_KEY, text="New document: ../../status/../x\nSentence.\nText", area="breakout")
    t.report(OWNER_KEY, text="something")
    worker(t, lambda *_: new("Sentence.", name="../../n", topic="../../t", area="../..")).step()
    files = [p for p in t.inbox.repo.rglob("*.md")]
    assert len(files) == 3 and all(re.fullmatch(r"(projects/breakout|knowledge)/[a-z0-9-]+\.md", str(p.relative_to(t.store.folder))) for p in files)


def test_git_gets_no_foreign_options(t):
    t.report(AGENT, text="--output=/tmp/x; touch hacked $(touch hacked)")
    worker(t, lambda *_: new("$(touch hacked)", name="--all", reason="--amend")).step()
    assert not list(t.inbox.repo.rglob("hacked")) and t.inbox.open_reports() == []
    for x in ("--output=x", "HEAD~1..HEAD", "-1", ""):
        with pytest.raises(RuntimeError, match="not the number"):
            undo_commit(t.inbox.repo, x)


def test_model_without_shell_and_tools(monkeypatch):
    seen = {}

    def run(command, **w):
        seen.update(command=command, **w)
        return subprocess.CompletedProcess(command, 0, json.dumps({"structured_output": {"ok": 1}}), "")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up")
    assert ClaudeCode()("Instructions", "$(id) `id`", {}) == {"ok": 1}
    b = seen["command"]
    assert isinstance(b, list) and not seen.get("shell") and "$(id) `id`" not in b and seen["input"] == "$(id) `id`"
    assert b[b.index("--tools") + 1] == "" and "--strict-mcp-config" in b and "ANTHROPIC_API_KEY" not in seen["env"]
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 1, "no json", ""))
    with pytest.raises(ModelError):
        ClaudeCode()("a", "b", {})


def test_guessing_uses_up_the_code_over_the_network_too(a, c):
    code = a.browsers.new_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert c.post("/api/sign-in", json={"code": wrong, "name": "x"}, headers=HEADER).status_code == 403
    assert c.post("/api/sign-in", json={"code": code, "name": "x"}, headers=HEADER).status_code == 403
    assert [g["name"] for g in a.browsers.all()] == ["Laptop"]


def test_sign_in_sets_a_protected_cookie(a, c):
    r = c.post("/api/sign-in", json={"code": a.browsers.new_code(), "name": "<img src=x>"}, headers=HEADER)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_page_can_only_show_masked_text():
    page = (PAGE / "index.html").read_text(encoding="utf-8")
    # loads nothing from other servers
    assert "http://" not in page.replace("http://www.w3.org/2000/svg", "") and "https://" not in page
    script = re.search(r"<script>(.*?)</script>", page, re.S)[1]
    # One place writes HTML, and it only takes what came out of h`...`, which masks every value. Never bypass it
    assert script.count("innerHTML") == 2 and "if (!(x instanceof Safe)) throw" in script  # once in the comment
    assert not re.search(r"outerHTML|insertAdjacentHTML|document\.write|DOMParser|\beval\b|new Function", script)
    assert script.count("new Safe(") == 1  # nobody else can declare a text safe
    mask = re.search(r"const mask = .*", script)[0]
    assert all(z in mask for z in "&<>\"'`")


def test_access_log_only_reads_our_own_service(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda b, **_: calls.append(b) or subprocess.CompletedProcess(b, 0, "", ""))
    for service in ("", "--user", "a b"):
        AccessLog().reload(service)
    assert calls == []
    AccessLog().reload("second-thoughts")
    assert calls[0][calls[0].index("-u") + 1] == "second-thoughts"


def test_key_files_are_private(a):
    a.browsers.new_code()
    for p in (a.browsers.file, a.keyring.file):
        assert stat.S_IMODE(Path(p).stat().st_mode) == 0o600


def test_inbox_refuses_keys(t):
    for text in ("ghp_" + "b" * 36, "The Wi-Fi password is sunshine1", "password: sunshine1", "the api key = abc123def456", "Das Passwort lautet sonnenschein1"):  # made up, gitleaks:allow
        with pytest.raises(ValueError):
            Inbox(t.inbox.repo, t.store).report(AGENT, text)
    for text in ("The password is in the password manager", "The password is stored in 1Password since 2025", "The token is renewed every 30 days"):
        assert Inbox(t.inbox.repo, t.store).report(AGENT, text).state == "open"
    assert issubclass(Unusable, ValueError)
