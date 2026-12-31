"""Measures the consistency check with the real model.

python -m sorter_eval.consistency_run <set1|set2|vault>    vault: every document against the whole example memory, nothing may be reported there
"""
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sorter_eval import consistency_cases
from sorter_eval.run import HERE, build_memory
from second_thoughts.consistency import INSTRUCTIONS, SCHEMA, Consistency, fingerprint
from second_thoughts.format import Document, Entry, Topic, render
from second_thoughts.model import ClaudeCode, ModelError
from second_thoughts.store import Store
from second_thoughts.search import SEARCH_MODEL, local_model


def main() -> None:
    part, start = sys.argv[1], time.time()
    embedder = local_model(SEARCH_MODEL, 5)
    model = ClaudeCode("haiku")
    jobs = []  # (name, check, task, must find, may find)
    with tempfile.TemporaryDirectory() as tmp:
        for nr, (area, statement, must_find, may_find) in enumerate(getattr(consistency_cases, part.upper()) if part != "vault" else [("", "", [], [])]):
            o = Path(tmp) / str(nr) / "memory"
            build_memory(o)
            if statement:
                b = "knowledge" if area == "knowledge" else f"me/{area}" if area in ("devices", "preferences") else f"projects/{area}"
                p = o / b / "new.md"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(render(Topic(f"{area}/new-topic", "New", "New", [], [
                    Entry(f"{area}/new", statement, "fact", "owner", "2026-05-01")])), encoding="utf-8")
            (HERE.parent / "data").mkdir(exist_ok=True)
            sp = Store(o, HERE.parent / "data" / f"consistency-{part}.db", embedder, SEARCH_MODEL)
            assert not sp.errors, sp.errors
            if statement:
                e = sp.content[f"{area}/new"]
                a = Consistency(sp)
                a.checked = {k: fingerprint(d) for k, d in sp.content.items() if d is not e}
                jobs.append((statement, a, a.next_jobs()[0], must_find, may_find))
            else:
                for d in [d for d in sp.content.values() if isinstance(d, Document)]:
                    a = Consistency(sp)
                    jobs += [(d.id, a, x, [], []) for x in a._for_document(d, "x")]

        def one(x):
            name, a, job, must_find, may_find = x
            try:
                answer = model(INSTRUCTIONS, a.task(job), SCHEMA)
            except ModelError as e:
                return name, None, [str(e)], [], []
            found_passages = a.evaluate(job, answer)
            missing = [m for m in must_find if not any(re.search(m, s.sentence) for s in found_passages)]
            wrong = [f"{s.document}#{s.section}: {s.sentence} <- {s.entry}" for s in found_passages if not any(re.search(m, s.sentence) for m in (*must_find, *may_find))]
            return name, found_passages, missing, wrong, [s for s in answer["passages"] if s["incompatible"]]
        with ThreadPoolExecutor(8) as pool:
            everything = list(pool.map(one, jobs))
    expected = sum(len(x[3]) for x in jobs)
    missed, wrong = sum(len(x[2]) for x in everything), sum(len(x[3]) for x in everything)
    v = model.usage
    print(f"{part} · {len(everything)} calls · {expected - missed}/{expected} outdated passages found · {wrong} false alarms · {time.time() - start:.0f}s"
          f" · each {v['tokens_in'] / max(1, v['calls']):.0f} tokens in, {v['tokens_out'] / max(1, v['calls']):.0f} out, worth {v['dollars']:.3f} $")
    for name, found_passages, missing, wrong_hits, raw in everything:
        if found_passages is None or missing or wrong_hits:
            print(f"\n{name}\n   missed: {missing}\n   false alarm: {wrong_hits}")
            job = next(x[2] for x in jobs if x[0] == name)
            print("   shown:", ", ".join(x.address for x in job.sections))
            for s in raw:
                print(f"   model: {s['sentence'][:90]!r} because {s['explanation'][:160]}")


if __name__ == "__main__":
    main()
