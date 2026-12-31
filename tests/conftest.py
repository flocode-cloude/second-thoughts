"""The tests always run with fixed settings, never with your own second-thoughts.env."""
import os
import sys
from pathlib import Path

for name in [n for n in os.environ if n.startswith("SECOND_THOUGHTS_")]:
    del os.environ[name]
os.environ.update(SECOND_THOUGHTS_SETTINGS="/does/not/exist", SECOND_THOUGHTS_OWNER="Alex", SECOND_THOUGHTS_LOCKED="finances: accounts and taxes")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
