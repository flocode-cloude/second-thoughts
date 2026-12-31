import os

import pytest
from second_thoughts import settings
from second_thoughts.keys import Key, Keyring
from second_thoughts.server import check_address
from second_thoughts.sorter import INSTRUCTIONS, AREA_NOTES
from second_thoughts.store import Store


def test_file_only_adds_what_the_environment_lacks(tmp_path, monkeypatch):
    for n in ("SECOND_THOUGHTS_A", "SECOND_THOUGHTS_B"):
        monkeypatch.setenv(n, "x")
    monkeypatch.delenv("SECOND_THOUGHTS_B")
    (tmp_path / "e").write_text("# Comment\n\nSECOND_THOUGHTS_A=from the file\nSECOND_THOUGHTS_B = '~/data'\n")
    settings.load(tmp_path / "e")
    assert os.environ["SECOND_THOUGHTS_A"] == "x" and str(settings.path_setting("SECOND_THOUGHTS_B")) == os.path.expanduser("~/data")
    (tmp_path / "e").write_text("no equals sign")
    with pytest.raises(SystemExit, match="line 1"):
        settings.load(tmp_path / "e")


def test_missing_path_stops_instead_of_guessing():
    with pytest.raises(SystemExit, match="SECOND_THOUGHTS_KEYS is missing"):
        Keyring()


@pytest.mark.parametrize("raw", ["x" * 41, "Al\n</report>", "a{b}", "-x", "<b>"])
def test_owner_name_cannot_become_an_instruction(raw):
    with pytest.raises(SystemExit):
        settings._owner(raw.replace("\n", ";"))
    assert settings._owner("") == "the owner" and settings._owner(" Zoë  O'Neil-2 ") == "Zoë O'Neil-2"


def test_custom_locked_area(tmp_path):
    s = Store(tmp_path, ":memory:")
    assert not s.may_read(Key("agent", "x"), "finances") and s.may_read(Key("laptop", "x", full=True), "finances")
    assert "finances (accounts and taxes)" in INSTRUCTIONS and AREA_NOTES["finances"] == "LOCKED, accounts and taxes"
    assert set(settings._locked("")) == {"personal", "health"}
    for raw in ("knowledge", "Two words", "../x", "devices: technology"):
        with pytest.raises(SystemExit):
            settings._locked(raw)


@pytest.mark.parametrize("address", ["", "0.0.0.0", "0", "::", "0:0:0:0:0:0:0:0", "8.8.8.8"])
def test_server_never_listens_on_all_networks(address):
    with pytest.raises(SystemExit):
        check_address(address)


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.1.5", "10.0.0.2", "100.64.0.1", "::1"])
def test_private_addresses_work(address):
    check_address(address)
