"""Measures how often the right passage is among the first 5 and 10 hits.

Usage: python -m search_eval.measure <memory folder> <database> [model|none] [tuning|control] [--errors]
"""
import re
import sys
import time
from pathlib import Path

from second_thoughts.search import WEIGHTS, Search, local_model

args = [a for a in sys.argv[1:] if not a.startswith("--")]
folder, db = args[:2]
model = args[2] if len(args) > 2 else "none"
part = args[3] if len(args) > 3 else "tuning"
s = Search(db, None if model == "none" else local_model(model, 5), model)
t0 = time.time()
n = s.rebuild(folder)
build_time = time.time() - t0
cases = []
for z in Path(__file__).with_name("questions.txt").read_text(encoding="utf-8").splitlines():
    if z and not z.startswith("#"):
        cases.append(re.split(r" \| ", z, maxsplit=3))
everything = [(a, b, f"{k}\n{i}") for a, b, k, i in s.db.execute("select address,area,statement,content from unit")]
chosen = [f for i, f in enumerate(cases, 1) if (i % 2 == 1) == (part == "tuning")]
correct = {f[1]: {a for a, b, t in everything if b in f[2].split(",") and re.search(f[3], t)} for f in cases}
for f in cases:
    if not correct[f[1]]:
        sys.exit(f"No matching passage exists: {f[1]}")
variants = {"words only": (1, 0, 0), "words+parts": (1, 1, 0)}
if model != "none":
    variants |= {"meaning only": (0, 0, 1), "all 1:1:1": (1, 1, 1), "1:1:2": (1, 1, 2), "1:0:1": (1, 0, 1), "1:.5:1.5": (1, .5, 1.5)}
if part == "control":  # nothing is chosen here any more, only the fixed setting is measured
    variants = {"fixed": tuple(WEIGHTS.values())}
print(f"{model} · {part} · {n} units · build {build_time:.0f}s")
for name, g in variants.items():
    s.weights = dict(zip(("word", "part", "meaning"), g))
    ranks, t0 = [], time.time()
    for f in chosen:
        found_list = [t.address for t in s.search(f[1], 10)]
        ranks.append(next((i for i, a in enumerate(found_list, 1) if a in correct[f[1]]), 99))
    ms = (time.time() - t0) / len(chosen) * 1000
    def q(kind, k):
        p = [x for x, f in zip(ranks, chosen) if f[0] == kind]
        return f"{sum(x <= k for x in p)}/{len(p)}"
    print(f"  {name:13} questions top5 {q('question',5)} top10 {q('question',10)} | reports top5 {q('report',5)} top10 {q('report',10)} | {ms:.0f} ms")
    if "--errors" in sys.argv:
        for x, f in zip(ranks, chosen):
            if x > 5:
                print(f"      rank {x}: {f[1]}")
