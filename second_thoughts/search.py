"""Search by words, parts of words and meaning. Everything runs locally, without tokens.

The database is only a helper and can be rebuilt from the text files at any time.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import settings  # noqa: F401  load first, it may contain HF_HUB_OFFLINE
from .format import Document, Topic, parse

CHUNK_MAX = 1100
# Both chosen on a German test set, see search_eval/measure.py. The model knows German and English.
SEARCH_MODEL = "jinaai/jina-embeddings-v2-base-de"
WEIGHTS = {"word": 1.0, "part": 1.0, "meaning": 2.0}
_STOPWORDS = set("""a about all also am an and any are as at be because been but by can could did do does for from get
had has have how i if in into is it its just may me more my no not of on one or our out should so some than that the their
them then there these they this to up us was we were what when where which who why will with would you your
aber alle als also auch auf aus bei beim bin bis da damit dann das dass dem den der des
die dies diese dieser doch dort du ein eine einem einen einer eines er es etwas fuer für gab gar gibt haben hat hatte
ich ihr im ist ja jetzt kann kein keine können man mal mehr mein meine meinem meinen mich mir mit muss nach nicht
noch nur ob oder schon sein sich sie sind soll sollen statt über um und uns unser unsere vom von vor war warum
welche welchen welcher welches wenn wer werden wie wieso wir wird wo wurde zu zum zur""".split())

# Second argument: True if it is a question and not content
Embedder = Callable[[list[str], bool], np.ndarray]


@dataclass
class Unit:
    """What counts as one hit: an entry or a section of a document."""
    address: str
    area: str
    path: str
    statement: str
    text: str
    source: str
    date: str
    version: int
    state: str
    also: str = ""


@dataclass
class Hit:
    address: str
    statement: str
    source: str
    date: str
    version: int
    state: str
    points: float


def slug(s: str) -> str:
    s = s.lower().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60].strip("-") or "section"


def sections(text: str) -> list[tuple[list[str], str]]:
    """Splits Markdown at ## and ###. Headings inside code blocks do not count."""
    out: list[tuple[list[str], list[str]]] = [([], [])]
    level2, fence = "", None
    for z in text.split("\n"):
        m = re.match(r"\s*(```+|~~~+)", z)
        if m and (fence is None or (m[1][0] == fence[0] and len(m[1]) >= len(fence))):
            fence = m[1] if fence is None else None
        h = re.match(r"(##|###) (.+)", z) if fence is None else None
        if h:
            if h[1] == "##":
                level2 = h[2].strip()
                headings = [level2]
            else:
                headings = [w for w in (level2, h[2].strip()) if w]
            out.append((headings, []))
        else:
            out[-1][1].append(z)
    return [(w, "\n".join(k).strip()) for w, k in out if w or "\n".join(k).strip()]


def units(x: Topic | Document) -> Iterable[Unit]:
    if isinstance(x, Topic):
        path = " › ".join([x.title, *x.aliases])
        for e in x.entries:
            yield Unit(e.id, e.id.split("/")[0], path, e.statement, e.text, e.source, e.date, e.version, e.state, e.also)
        return
    seen: dict[str, int] = {}
    parts = sections(x.text)
    if not parts or parts[0][0]:  # No text before the first heading: the statement itself still has to be found
        parts.insert(0, ([], ""))
    for headings, text in parts:
        name = slug(headings[-1]) if headings else "start"
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name += f"-{seen[name]}"
        statement = f"{x.title}: {' › '.join(headings)}" if headings else x.statement
        yield Unit(f"{x.id}#{name}", x.id.split("/")[0], " › ".join([x.title, *headings]), statement, text,
                      x.source, x.date, x.version, x.state)


def _chunks(text: str) -> list[str]:
    """Long sections are split for the search by meaning, otherwise their end is lost."""
    parts, current = [], ""
    for z in text.split("\n"):
        while len(z) > CHUNK_MAX:
            if current:
                parts.append(current)
                current = ""
            parts.append(z[:CHUNK_MAX])
            z = z[CHUNK_MAX:]
        if current and len(current) + len(z) > CHUNK_MAX:
            parts.append(current)
            current = ""
        current += z + "\n"
    if current.strip() or not parts:
        parts.append(current)
    return parts


def _words(s: str) -> list[str]:
    w = re.findall(r"[^\W_]+", s.lower())
    return list(dict.fromkeys(x for x in w if x not in _STOPWORDS and (len(x) > 1 or x.isdigit())))


def _stem(w: str) -> str:
    """Roughly cuts off English and German endings: booking, booked -> book."""
    if w.isdigit() or len(w) < 6:
        return w
    return re.sub(r"(ungen|ung|ings|ing|enen|ern|ies|em|en|er|es|ed|e|n|s|y)$", "", w)


class Search:
    def __init__(self, database: str | Path, embedder: Embedder | None = None, model: str = ""):
        self.db = sqlite3.connect(database, check_same_thread=False)
        self.embedder, self.model = embedder, model
        self.weights = dict(WEIGHTS)
        self.damping = 20  # small: a first place in one list counts a lot
        self.db.executescript("""
            create table if not exists unit(
              nr integer primary key, address text unique, area text, statement text, source text,
              date text, version int, state text, content text);
            create virtual table if not exists word using fts5(
              path, text, tokenize="unicode61 remove_diacritics 0");
            create virtual table if not exists part using fts5(content, tokenize="trigram");
            create table if not exists chunk(nr int, hash text);
            create index if not exists chunk_nr on chunk(nr);
            create table if not exists vector(model text, hash text, v blob, primary key(model, hash));
        """)
        self._meaning: tuple[np.ndarray, np.ndarray] | None = None

    def rebuild(self, folder: str | Path) -> int:
        """Reads all files. Meanings that were already calculated are used again."""
        files = [d for d in sorted(Path(folder).rglob("*.md"))
                   if d.relative_to(folder).parts[0] != "archive"]
        return self.fill([e for d in files for e in units(parse(d.read_text(encoding="utf-8")))])

    def fill(self, everything: list[Unit]) -> int:
        texts: dict[str, str] = {}
        with self.db:
            for t in ("unit", "word", "part", "chunk"):
                self.db.execute(f"delete from {t}")
            for nr, e in enumerate(everything, 1):
                self.db.execute("insert into unit values(?,?,?,?,?,?,?,?,?)", (
                    nr, e.address, e.area, e.statement, e.source, e.date, e.version, e.state, e.text))
                head = f"{e.area} › {e.path}" + (f" ({e.also})" if e.also else "")
                self.db.execute("insert into word(rowid,path,text) values(?,?,?)", (nr, f"{head} {e.statement}", e.text))
                self.db.execute("insert into part(rowid,content) values(?,?)", (nr, f"{head} {e.statement}\n{e.text}"))
                for s in _chunks(e.text):
                    full = f"{head}\n{e.statement}\n{s}".strip()
                    h = hashlib.sha256(full.encode()).hexdigest()
                    texts[h] = full
                    self.db.execute("insert into chunk values(?,?)", (nr, h))
        if self.embedder:
            known = {h for (h,) in self.db.execute("select hash from vector where model=?", (self.model,))}
            missing = [h for h in texts if h not in known]
            for i in range(0, len(missing), 64):
                part = missing[i:i + 64]
                v = self.embedder([texts[h] for h in part], False).astype(np.float32)
                with self.db:
                    self.db.executemany("insert into vector values(?,?,?)",
                                        [(self.model, h, z.tobytes()) for h, z in zip(part, v)])
        self._meaning = None
        return len(everything)

    def _vectors(self) -> tuple[np.ndarray, np.ndarray]:
        if self._meaning is None:
            z = self.db.execute("select s.nr, v.v from chunk s join vector v on v.hash=s.hash and v.model=?",
                                (self.model,)).fetchall()
            m = np.array([np.frombuffer(b, np.float32) for _, b in z]) if z else np.zeros((0, 1), np.float32)
            self._meaning = np.array([n for n, _ in z], dtype=int), m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
        return self._meaning

    def search(self, query: str, count: int = 10, areas: Iterable[str] | None = None,
               for_sorter: bool = False, only_documents: bool = False) -> list[Hit]:
        """areas=None means all, an empty list means none.

        The sorter only sees entries, but invalid ones too. Everyone else never sees invalid ones."""
        where = "instr(address, '#') = 0" if for_sorter else "state <> 'invalid'"
        if only_documents:
            where += " and instr(address, '#') > 0"
        b = None if areas is None else list(areas)
        if b is not None:
            where += f" and area in ({','.join('?' * len(b))})"
        allowed = {n for (n,) in self.db.execute(f"select nr from unit where {where}", b or [])}
        if not allowed:
            return []
        rankings: dict[str, list[int]] = {}
        w = _words(query)
        if w:
            q = " OR ".join(f'"{_stem(x)}"*' for x in w)
            rankings["word"] = [n for (n,) in self.db.execute(
                "select rowid from word where word match ? order by bm25(word, 3.0, 1.0)", (q,))]
            long = [_stem(x) for x in w if len(_stem(x)) >= 4]
            if long:
                q = " OR ".join(f'"{x}"' for x in long)
                rankings["part"] = [n for (n,) in self.db.execute(
                    "select rowid from part where part match ? order by bm25(part)", (q,))]
        if self.embedder:
            nrs, m = self._vectors()
            if len(nrs):
                f = self.embedder([query], True)[0]
                p = m @ (f / max(np.linalg.norm(f), 1e-9))
                rankings["meaning"] = list(dict.fromkeys(int(nrs[i]) for i in np.argsort(-p)))
        points: dict[int, float] = {}
        for name, items in rankings.items():
            for rank, nr in enumerate([n for n in items if n in allowed][:100]):
                points[nr] = points.get(nr, 0) + self.weights[name] / (self.damping + rank)
        best = sorted(points, key=lambda n: (-points[n], n))[:count]
        return [Hit(*self.db.execute(
            "select address,statement,source,date,version,state from unit where nr=?", (n,)).fetchone(),
            round(points[n], 4)) for n in best]

    def content(self, address: str) -> str | None:
        z = self.db.execute("select content from unit where address=?", (address,)).fetchone()
        return z[0] if z else None


# Some models expect a fixed prefix: (for questions, for content)
PREFIXES = {
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
    "google/embeddinggemma-300m": ("task: search result | query: ", "title: none | text: "),
    "Qwen/Qwen3-Embedding-0.6B-Q": (
        "Instruct: Given a question, retrieve notes that answer it\nQuery: ", ""),
}


MODELS = Path(__file__).resolve().parent.parent / "models"


def local_model(name: str, threads: int | None = None) -> Embedder:
    from fastembed import TextEmbedding
    # If the model is already there as its own folder, nothing is loaded. Otherwise fastembed downloads it here on first start
    folder = MODELS / name.split("/")[-1]
    m = TextEmbedding(name, threads=threads, cache_dir=str(MODELS),
                      specific_model_path=str(folder) if folder.is_dir() else None)
    prefix = PREFIXES.get(name, ("", ""))

    def embed_texts(texts: list[str], query: bool) -> np.ndarray:
        v = prefix[0] if query else prefix[1]
        return np.array(list(m.embed([v + t for t in texts], batch_size=8)))
    return embed_texts
