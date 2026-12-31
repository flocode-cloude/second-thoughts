"""Shows, for questions that failed, the rank of the right passage per kind of search and what came before it.

Usage: python -m search_eval.diagnose <database> <part of the text> [<part of the text> ...]
"""
import re
import sys
from pathlib import Path

from second_thoughts.search import WEIGHTS, SEARCH_MODEL, Search, local_model

s = Search(sys.argv[1], local_model(SEARCH_MODEL, 5), SEARCH_MODEL)
everything = [(a, b, f"{k}\n{i}") for a, b, k, i in s.db.execute("select address,area,statement,content from unit")]
for z in Path(__file__).with_name("questions.txt").read_text(encoding="utf-8").splitlines():
    if z.startswith("#") or not any(t in z for t in sys.argv[2:]):
        continue
    _, f, b, m = z.split(" | ", 3)
    gold = {a for a, y, t in everything if y in b.split(",") and re.search(m, t)}
    print("==", f)
    for name, g, where in (("word", (1, 0, 0), None), ("part", (0, 1, 0), None), ("meaning", (0, 0, 1), None),
                        ("all", WEIGHTS.values(), None), ("in project", WEIGHTS.values(), b.split(","))):
        s.weights = dict(zip(("word", "part", "meaning"), g))
        found_list = [t.address for t in s.search(f, 100, where)]
        print(f"   {name:10} rank {next((i for i, a in enumerate(found_list, 1) if a in gold), '-')}")
        if name == "all":
            ahead = found_list[:6]
    for a in ahead:
        print("      ", a[:110])
