import pytest
from dataclasses import replace
from second_thoughts.format import Document, Entry, FormatError, Topic, parse, render

E = Entry("homeserver/address", "The home server has the address 192.0.2.10.", "fact", "checked",
            "2026-12-28", 3, proof="ip -4 addr -> 192.0.2.10", origin="agent-laptop", text="Line 1\n\nLine 2: with a colon")
T = Topic("homeserver/network", "Network", "How to reach the home server", ["Wi-Fi", "LAN"], [E])
D = Document("gardenplanner/concept", "Why vegetables first", "decision", "owner", "2026-03-12",
             title="Principle", text="Start\n\n## Part\n\n```\n## no heading\n```")


def test_round_trip():
    for x in (T, D, replace(T, entries=[]), replace(D, text="")):
        assert parse(render(x)) == x
        assert parse(render(x).replace("\n", "\r\n")) == x


def test_disputed_keeps_both_versions():
    s = replace(E, state="disputed", counter_statement="Address is 1.2.3.4", counter_source="checked", counter_date="2026-12-29")
    assert parse(render(replace(T, entries=[s]))).entries == [s]


@pytest.mark.parametrize("change", [
    {"id": "Homeserver/Address"}, {"id": "without-area"}, {"id": "../secret"}, {"statement": ""}, {"statement": "x" * 301},
    {"statement": "two\nlines"}, {"kind": "opinion"}, {"source": "hearsay"}, {"date": "29.12.2026"}, {"date": "20261229"},
    {"version": 0}, {"proof": ""}, {"state": "disputed"}, {"counter_statement": "x"}, {"text": "a\n## homeserver/smuggled\nb"},
    {"proof": "ok\nkind: decision"}, {"proof": "a\u2028b"},
])
def test_refuses_invalid_values(change):
    with pytest.raises(FormatError):
        render(replace(T, entries=[replace(E, **change)]))


def test_refuses_duplicate_ids_and_fields():
    with pytest.raises(FormatError):
        render(replace(T, entries=[E, E]))
    with pytest.raises(FormatError):
        parse(render(T).replace("version: 3", "version: 3\nversion: 4"))


def test_examples_in_the_description_are_right():
    import re
    from pathlib import Path
    raw = (Path(__file__).parent.parent / "FORMAT.md").read_text(encoding="utf-8")
    examples = [b for b in re.findall(r"(?ms)^```\n(.*?)^```", raw) if b.startswith("---\n")]
    assert len(examples) == 2
    for b in examples:
        x = parse(b)
        assert parse(render(x)) == x
