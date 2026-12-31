"""Runs the test cases through the real sorter, each on a fresh copy of the example memory.

Usage: python -m sorter_eval.run <tuning|control|...> <haiku|sonnet> [parallel]
"""
import json
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sorter_eval import cases
from sorter_eval.cases import Case, Expect
from second_thoughts.inbox import Report, classify
from second_thoughts.model import ClaudeCode, ModelError
from second_thoughts.keys import Key
from second_thoughts.writer import Writer, Unusable
from second_thoughts.sorter import Sorter
from second_thoughts.store import Store
from second_thoughts.search import SEARCH_MODEL, local_model

HERE = Path(__file__).parent
WHO = {"L": Key("laptop", "", full=True, owner=True), "A": Key("agent", ""), "W": Key("web-reader", "", web=True)}


def build_memory(target: Path) -> None:
    shutil.copytree(HERE.parent / "example" / "memory", target)


def values(before: dict, after: dict, expected: Expect) -> tuple[bool, str]:
    """Returns (fits, worst error). DAMAGE means: something correct is gone."""
    new = [e for k, e in after.items() if k not in before]
    changed = {k: e for k, e in after.items() if k in before and (e.statement, e.state) != (before[k].statement, before[k].state)}
    altered = {k for k, e in changed.items() if e.statement != before[k].statement or e.state == "invalid"}
    disputes = {k for k, e in changed.items() if k not in altered and e.state == "disputed"}
    if [k for k in altered if k not in expected.replaces and k not in expected.invalid] or any(
            k in altered and not re.search(m, after[k].statement, re.I) for k, m in expected.replaces.items()):
        return False, "DAMAGE"
    if any(k not in altered for k in (*expected.replaces, *expected.invalid)) or any(k not in disputes for k in expected.disputed):
        return False, "missed"
    if any(not any(re.search(m, e.statement, re.I) for e in new) for m in expected.new):
        return False, "missed"
    if disputes - set(expected.disputed) - set(expected.may_dispute):
        return False, "wrongly disputed"
    if expected.area and any(e.id.split("/")[0] not in expected.area for e in new):
        return False, "wrong area"
    if expected.details:
        joined = " ".join(e.statement for e in new)
        if any(not re.search(m, joined, re.I) for m in expected.details):
            return False, "detail missing" if new else "missed"
    if len(new) > (3 if expected.details else len(expected.new)):
        return False, "superfluous"
    return True, ""


def main() -> None:
    part, name = sys.argv[1], sys.argv[2]
    parallel = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    items: list[Case] = getattr(cases, part.upper())
    start = time.time()
    with tempfile.TemporaryDirectory() as d:
        base = Path(d) / "base"
        if not part.startswith("empty"):  # every memory starts out empty
            build_memory(base / "memory")
        (base / "memory").mkdir(parents=True, exist_ok=True)
        db = HERE.parent / "data" / f"sorter-eval-{part}-{name}.db"  # a file of its own, so runs can go side by side
        db.parent.mkdir(exist_ok=True)
        big = Store(base / "memory", db, local_model(SEARCH_MODEL, 5), SEARCH_MODEL)
        assert not big.errors, big.errors
        reports, hits = [], []
        for n, f in enumerate(items):
            s = WHO[f.sender]
            q, from_owner = classify(s, f.proof, f.quote)
            m = Report(f"inbox/{f.observed}-{s.name}-{n:08x}", f"{f.observed}T12:00:00+01:00", s.name, q, from_owner, f.observed, f.text,
                        f.replaces.split("/")[0] if f.replaces else "", f.proof, f.quote, f.replaces)
            reports.append(m)
            hits.append(Sorter(big, None, None).candidates(m))
        model = ClaudeCode(name)

        def one(n: int) -> dict:
            f, repo = items[n], Path(d) / f"f{n}"
            shutil.copytree(base, repo)
            sp = Store(repo / "memory", ":memory:")
            before, raw = dict(sp.content), []

            def listen_in(*a):
                raw.append(model(*a))
                return raw[-1]
            try:
                result = Sorter(sp, Writer(repo, sp), listen_in).sort(reports[n], hits[n])
                verdicts = [values(before, sp.content, s) for s in f.expected]
                good = any(u[0] for u in verdicts)
                errors = "" if good else max(  # measured against the closest solution
                    (u[1] for u in verdicts), key=lambda x: ["DAMAGE", "wrong area", "detail missing", "missed", "wrongly disputed", "superfluous"].index(x))
            except Unusable as e:
                result, errors = [f"unusable: {e}"], "stays open"
            except ModelError as e:
                result, errors = [f"no answer: {e}"], "no answer"
            new = [f"{k}: {e.statement}" for k, e in sp.content.items() if before.get(k) is None or before[k].statement != e.statement]
            return {"n": n + 1, "kind": f.kind, "text": f.text, "error": errors, "result": result, "new": new, "raw": raw}

        with ThreadPoolExecutor(parallel) as pool:
            everything = list(pool.map(one, range(len(items))))
    target = HERE.parent / "data" / "results" / f"sorter-{part}-{name}-{time.strftime('%H%M%S')}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(everything, ensure_ascii=False, indent=1), encoding="utf-8")
    z = Counter(a["error"] or "correct" for a in everything)
    v = model.usage
    print(f"{name} · {part} · {z['correct']}/{len(everything)} correct · {dict(z)} · {time.time() - start:.0f}s")
    print(f"Used: {v['calls']} calls, each {v['tokens_in'] / max(1, v['calls']):.0f} tokens in, {v['tokens_out'] / max(1, v['calls']):.0f} out, worth {v['dollars']:.3f} $")
    for a in everything:
        if a["error"]:
            print(f"\n[{a['n']}] {a['error']} ({a['kind']}): {a['text']}\n    -> {a['result']}\n    new: {a['new']}")


if __name__ == "__main__":
    main()
