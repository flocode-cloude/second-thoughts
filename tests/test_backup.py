import subprocess
import pytest
from second_thoughts.keys import Key
from second_thoughts.server import Memory
from second_thoughts.backup import git, back_up
from second_thoughts.store import Store


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "remote")], check=True)
    r = tmp_path / "here"
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    for b in (["config", "user.name", "t"], ["config", "user.email", "t@localhost"], ["remote", "add", "origin", str(tmp_path / "remote")]):
        git(r, *b)
    (r / "ä.md").write_text("Hello", encoding="utf-8")
    return r


def test_backs_up_leftovers_too(repo, tmp_path):
    marker = tmp_path / "x" / "marker"
    back_up(repo, marker)
    subprocess.run(["git", "clone", "-q", "-b", "main", str(tmp_path / "remote"), str(tmp_path / "undo")], check=True)
    assert (tmp_path / "undo" / "ä.md").read_text(encoding="utf-8") == "Hello" and marker.exists()
    back_up(repo, marker)  # works without a change, too


def test_restored_memory_can_be_written_to(repo, tmp_path, monkeypatch):
    """As in the README: clone, set the name, continue. Without the name git accepts nothing."""
    for n, w in (("HOME", tmp_path), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", "/dev/null")):
        monkeypatch.setenv(n, str(w))
    back_up(repo, tmp_path / "marker")
    new = tmp_path / "new"
    subprocess.run(["git", "clone", "-q", "-b", "main", str(tmp_path / "remote"), str(new)], check=True)
    git(new, "config", "user.name", "second-thoughts")
    git(new, "config", "user.email", "second-thoughts@localhost")
    t = Memory(new, Store(new / "second-thoughts", ":memory:"))
    a = t.report(Key("laptop", "x", full=True, owner=True), text="New project: Garden\nA flower bed.", quote="create it")
    assert a == "Entered at once: new project: garden" and git(new, "status", "--porcelain") == ""
    back_up(new, tmp_path / "marker")


def test_keys_are_never_pushed(repo, tmp_path):
    (repo / "b.md").write_text("st_" + "a" * 43)
    with pytest.raises(RuntimeError, match="b.md"):
        back_up(repo, tmp_path / "marker")
    assert not (tmp_path / "marker").exists() and git(repo, "ls-remote", "origin") == ""


def test_failure_sets_no_marker(repo, tmp_path):
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone"))
    with pytest.raises(RuntimeError):
        back_up(repo, tmp_path / "marker")
    assert not (tmp_path / "marker").exists()
