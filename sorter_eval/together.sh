#!/bin/bash
# Several runs side by side: bash sorter_eval/together.sh "control haiku" "hard haiku"
cd "$(dirname "$0")/.." && export PATH=$HOME/.local/bin:$PATH
mkdir -p data/results
runs=("$@")
for r in "${runs[@]}"; do
  read -r part model <<< "$r"
  timeout 110 .venv/bin/python -W ignore -m sorter_eval.run "$part" "$model" 5 > "data/results/run-$part-$model.txt" 2>&1 &
done
wait
for r in "${runs[@]}"; do
  read -r part model <<< "$r"; echo; cat "data/results/run-$part-$model.txt"; rm -f "data/sorter-eval-$part-$model.db"
done
