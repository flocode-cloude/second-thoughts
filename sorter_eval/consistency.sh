#!/bin/bash
# Several runs side by side: bash sorter_eval/consistency.sh set1 set2 vault
cd "$(dirname "$0")/.." && export PATH=$HOME/.local/bin:$PATH
mkdir -p data
for t in "$@"; do timeout 100 .venv/bin/python -W ignore -m sorter_eval.consistency_run "$t" > "data/run-$t.txt" 2>&1 & done
wait
for t in "$@"; do echo; tail -n 60 "data/run-$t.txt"; done
