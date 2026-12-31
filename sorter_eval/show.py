"""Prints the statements written last, for proofreading: python -m sorter_eval.show control hard"""
import glob
import json
import sys

for part in sys.argv[1:]:
    file = sorted(glob.glob(f"data/results/sorter-{part}-haiku-*.json"))[-1]
    print("##", file)
    for a in json.load(open(file, encoding="utf-8")):
        if a["new"] or any(e.startswith(("disputed", "invalid")) for e in a["result"]):
            print(f"{a['n']}. {a['text'][:120]}\n   => {' | '.join(a['new']) or a['result'][0]}")
