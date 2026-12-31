"""Measures among how many hits the old, outdated state for a report shows up.

Usage: python -m search_eval.candidates <database> <file.txt> [damping ...]
"""
import re
import sys
from pathlib import Path

from second_thoughts.search import SEARCH_MODEL, Search, local_model

s = Search(sys.argv[1], local_model(SEARCH_MODEL, 5), SEARCH_MODEL)
everything = [(a, b, f"{k}\n{i}") for a, b, k, i in s.db.execute("select address,area,statement,content from unit")]
cases = []
for z in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines():
    if z.startswith("report | "):
        _, f, b, m = z.split(" | ", 3)
        gold = {a for a, y, t in everything if y in b.split(",") and re.search(m, t)}
        if not gold:
            print("No matching passage, does not count:", f)
            continue
        cases.append((f, b.split(","), gold))
print("Right passages per report:", [len(g) for _, _, g in cases])
for d in [int(x) for x in sys.argv[3:]] or [s.damping]:
    s.damping = d
    for name, narrow in (("all", False), ("project known", True)):
        pl = []
        for f, b, gold in cases:
            found_list = [t.address for t in s.search(f, 200, b if narrow else None)]
            pl.append(next((i for i, a in enumerate(found_list, 1) if a in gold), 999))
        print(f"damping {d:3} {name:16}", " ".join(f" top{k} {sum(p <= k for p in pl)}/{len(pl)}" for k in (5, 10, 20, 30)), "| ranks", pl)
