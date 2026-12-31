"""The example memory and the test cases match. The model is not asked here."""
import re
from pathlib import Path

import pytest
from sorter_eval import consistency_cases, cases
from sorter_eval.run import build_memory
from second_thoughts.keys import Key
from second_thoughts.store import Store

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def s(tmp_path_factory):
    target = tmp_path_factory.mktemp("b") / "memory"
    build_memory(target)
    return Store(target, ":memory:")


def test_example_is_intact_and_locked_areas_stay_shut(s):
    assert s.errors == [] and len(s.projects(Key("agent", "x"))) == 4
    assert not s.search(Key("agent", "x"), "moon pollen", 5) and s.search(Key("laptop", "x", full=True), "moon pollen", 5)


def test_sorter_cases_only_name_what_exists(s):
    for name in ("TUNING", "CONTROL", "HARD", "PRIVACY", "EMPTY", "DETAILS"):
        for f in getattr(cases, name):
            for x in f.expected:
                assert {*x.replaces, *x.disputed, *x.invalid, *x.may_dispute} <= set(s.content), f.text
                [re.compile(m) for m in (*x.replaces.values(), *x.new, *x.details)]


def test_consistency_cases_point_at_real_passages(s):
    texts = "\n".join(f"{a.statement}\n{a.text}" for a in s.content.values())
    for area, _, must_find, _ in consistency_cases.SET1 + consistency_cases.SET2:
        assert area in s.areas and all(re.search(m, texts) for m in must_find), must_find


@pytest.mark.parametrize("file", ["questions.txt", "reports.txt"])
def test_search_questions_have_a_right_passage(s, file):
    everything = [(b, f"{k}\n{i}") for b, k, i in s.index.db.execute("select area,statement,content from unit")]
    for z in (ROOT / "search_eval" / file).read_text(encoding="utf-8").splitlines():
        if not z.startswith("#"):
            _, query, area, pattern = z.split(" | ", 3)
            assert any(b == area and re.search(pattern, t) for b, t in everything), query
