"""Settings from the file second-thoughts.env in the project folder. Template: second-thoughts.env.example

Whatever is already set in the environment wins over the file. Paths deliberately have no fallback: if one is missing,
the program stops instead of silently writing into some other folder.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SETTINGS_FILE = Path(os.environ.get("SECOND_THOUGHTS_SETTINGS") or Path(__file__).resolve().parent.parent / "second-thoughts.env")
TAKEN = {"preferences", "devices", "knowledge", "inbox"}  # these names are taken


def load(file: Path) -> None:
    if not file.is_file():
        return
    for nr, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, equals, value = line.partition("=")
        if not equals or not re.fullmatch(r"[A-Z][A-Z0-9_]*", name.strip()):
            raise SystemExit(f"{file}, line {nr}: expected NAME=value")
        os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def path_setting(name: str) -> Path:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is missing. Copy second-thoughts.env.example to second-thoughts.env and adjust it.")
    return Path(value).expanduser()


def _owner(raw: str) -> str:
    """The name appears in the instructions to the model, so only characters that occur in names are allowed."""
    name = " ".join(raw.split()) or "the owner"
    if len(name) > 40 or not re.fullmatch(r"[^\W_][\w .'-]*", name):
        raise SystemExit("SECOND_THOUGHTS_OWNER: at most 40 characters, only letters, digits, spaces, full stops, ' and -")
    return name


def _locked(raw: str) -> dict[str, str]:
    """'finances: accounts and taxes; diary: private notes' -> area and description for the sorter."""
    out = {"personal": "", "health": ""}
    for part in filter(str.strip, raw.split(";")):
        name, _, purpose = (x.strip() for x in part.partition(":"))
        if name in TAKEN or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise SystemExit(f"SECOND_THOUGHTS_LOCKED: {name!r} does not work as an area, only lower-case letters, digits and hyphens")
        out[name] = " ".join(purpose.replace("<", "").replace(">", "").split())
    return out


load(SETTINGS_FILE)
OWNER = _owner(os.environ.get("SECOND_THOUGHTS_OWNER", ""))
LOCKED = _locked(os.environ.get("SECOND_THOUGHTS_LOCKED", ""))
