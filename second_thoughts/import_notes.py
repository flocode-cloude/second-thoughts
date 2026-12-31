"""Imports old notes. Runs on the server itself and takes the same path as every agent.

python -m second_thoughts.import_notes file.json        a list of reports, fields as in report
If the proof starts with "Old notes:", an old note never counts as proof.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .settings import path_setting
from .keys import Key
from .server import Memory
from .store import Store


def main() -> None:
    os.umask(0o077)  # whatever is created here may only be read by its own user
    repo = path_setting("SECOND_THOUGHTS_DATA")
    memory = Memory(repo, Store(repo / "memory", ":memory:"))
    importer = Key("import", "", full=True, owner=True, limit=1000)
    errors = 0
    for fields in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")):
        answer = memory.report(importer, **fields)
        errors += answer.startswith("NOT")
        print(f"{fields['text'].splitlines()[0][:70]}\n   {answer}")
        memory.store.refresh()
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
