"""File format of the memory. Description with examples: FORMAT.md"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

KINDS = ("fact", "decision")
SOURCES = ("checked", "owner", "web", "guess")
STATES = ("valid", "disputed", "invalid")
STATUS = ("idea", "active", "waiting", "parked", "done")
STATEMENT_MAX = 300
SET_ASIDE = "No longer needed"  # the proof of an invalid entry starts like this if it was not wrong, only useless

_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)+")
_FIELD = re.compile(r"([a-z_]+):(?: (.*))?")


class FormatError(ValueError):
    pass


@dataclass
class Record:
    """What every entry and every document has."""
    id: str
    statement: str
    kind: str
    source: str
    date: str
    version: int = 1
    state: str = "valid"
    proof: str = ""
    origin: str = ""
    also: str = ""  # other words for the same thing, so that the search finds it
    # only if disputed: the version that contradicts it
    counter_statement: str = ""
    counter_source: str = ""
    counter_date: str = ""


@dataclass
class Entry(Record):
    text: str = ""


@dataclass
class Document(Record):
    title: str = ""
    status: str = ""  # only for the project status, id <project>/status
    text: str = ""


@dataclass
class Topic:
    id: str
    title: str
    statement: str
    aliases: list[str] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)


FIELDS = tuple(Record.__dataclass_fields__)
REQUIRED = ("id", "statement", "kind", "source", "date")


def is_set_aside(a: Record) -> bool:
    return a.state == "invalid" and a.proof.startswith(SET_ASIDE)


def check_id(k: str) -> None:
    if not _ID.fullmatch(k):
        raise FormatError(f"Invalid id: {k!r}")


def _check_date(k: str, value: str) -> None:
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise FormatError(f"{k}: invalid date {value!r}") from None


def validate(a: Record) -> None:
    check_id(a.id)
    if not a.statement.strip():
        raise FormatError(f"{a.id}: statement missing")
    if len(a.statement) > STATEMENT_MAX:
        raise FormatError(f"{a.id}: statement longer than {STATEMENT_MAX} characters")
    for name, allowed in (("kind", KINDS), ("source", SOURCES), ("state", STATES)):
        if getattr(a, name) not in allowed:
            raise FormatError(f"{a.id}: {name} is {getattr(a, name)!r}, allowed: {', '.join(allowed)}")
    _check_date(a.id, a.date)
    if type(a.version) is not int or a.version < 1:
        raise FormatError(f"{a.id}: version must be at least 1")
    if a.source == "checked" and not a.proof:
        raise FormatError(f"{a.id}: 'checked' needs proof")
    if a.state == "disputed":
        if not a.counter_statement or a.counter_source not in SOURCES:
            raise FormatError(f"{a.id}: 'disputed' needs the counter version with its source")
        _check_date(a.id, a.counter_date)
    elif a.counter_statement or a.counter_source or a.counter_date:
        raise FormatError(f"{a.id}: counter version only if 'disputed'")
    if isinstance(a, Document):
        is_status = a.id.endswith("/status") and a.id.count("/") == 1
        if (a.status in STATUS) != is_status or (a.status and not is_status):
            raise FormatError(f"{a.id}: 'status' belongs to the project status and only there, allowed: {', '.join(STATUS)}")


def _line(name: str, value: object) -> str:
    text = str(value)
    if len(text.splitlines()) > 1 or text != text.strip():
        raise FormatError(f"{name}: value must be a single line without spaces at the ends")
    return f"{name}: {text}"


def _field_lines(a: Record, without: tuple[str, ...] = ()) -> list[str]:
    return [_line(n, getattr(a, n)) for n in FIELDS if n not in without and getattr(a, n) != ""]


def _fields(lines: list[str], location: str, allowed: tuple[str, ...], required: tuple[str, ...]) -> dict[str, str]:
    values: dict[str, str] = {}
    for z in lines:
        m = _FIELD.fullmatch(z)
        if not m:
            raise FormatError(f"{location}: line not readable: {z!r}")
        name, value = m[1], (m[2] or "").strip()
        if name not in allowed:
            raise FormatError(f"{location}: unknown field {name!r}")
        if name in values:
            raise FormatError(f"{location}: field {name!r} appears twice")
        values[name] = value
    missing = [n for n in required if not values.get(n)]
    if missing:
        raise FormatError(f"{location}: missing {', '.join(missing)}")
    return values


def _with_version(values: dict[str, str], location: str) -> dict:
    raw = values.get("version", "1")
    if not re.fullmatch(r"[0-9]+", raw):
        raise FormatError(f"{location}: version is not a number: {raw!r}")
    return {**values, "version": int(raw)}


def parse(content: str) -> Topic | Document:
    content = content.replace("\r\n", "\n")
    m = re.match(r"---\n(.*?)\n---(?:\n|\Z)", content, re.S)
    if not m:
        raise FormatError("Header between --- is missing")
    head, rest = m[1].split("\n"), content[m.end():]
    type_line = head[0]
    if type_line == "type: document":
        w = _fields(head[1:], "Header", (*FIELDS, "title", "status"), (*REQUIRED, "title"))
        d = Document(**_with_version(w, "Header"), text=rest.strip("\n"))
        validate(d)
        return d
    if type_line != "type: topic":
        raise FormatError(f"First line must be 'type: topic' or 'type: document', but is {type_line!r}")
    w = _fields(head[1:], "Header", ("id", "title", "statement", "aliases"), ("id", "title", "statement"))
    check_id(w["id"])
    aliases = [z.strip() for z in w.get("aliases", "").split(",") if z.strip()]
    t = Topic(w["id"], w["title"], w["statement"], aliases)
    parts = re.split(r"(?m)^## ", rest)
    if parts[0].strip():
        raise FormatError(f"{t.id}: text before the first entry")
    seen: set[str] = set()
    for part in parts[1:]:
        id, _, body = part.partition("\n")
        fields, _, text = body.partition("\n\n")
        w = _fields([z for z in fields.split("\n") if z], id,
                    tuple(n for n in FIELDS if n != "id"), tuple(n for n in REQUIRED if n != "id"))
        e = Entry(id=id, **_with_version(w, id), text=text.strip("\n"))
        validate(e)
        if id in seen:
            raise FormatError(f"Duplicate id: {id}")
        seen.add(id)
        t.entries.append(e)
    return t


def render(x: Topic | Document) -> str:
    """Creates the file content and makes sure that reading it gives back exactly the same."""
    if isinstance(x, Document):
        validate(x)
        lines = ["---", "type: document", _line("title", x.title), *_field_lines(x),
                  *([_line("status", x.status)] if x.status else []), "---", ""]
        out = "\n".join(lines) + "\n" + x.text + "\n"
    else:
        head = ["---", "type: topic", _line("id", x.id), _line("title", x.title), _line("statement", x.statement)]
        if x.aliases:
            head.append(_line("aliases", ", ".join(x.aliases)))
        blocks = ["\n".join([*head, "---"])]
        for e in x.entries:
            validate(e)
            block = "\n".join([f"## {e.id}", *_field_lines(e, ("id",))])
            blocks.append(block + (f"\n\n{e.text}" if e.text else ""))
        out = "\n\n".join(blocks) + "\n"
    if parse(out) != x:
        raise FormatError(f"{x.id}: cannot be stored without loss (a line starting with '## ', or blank lines at the ends?)")
    return out
