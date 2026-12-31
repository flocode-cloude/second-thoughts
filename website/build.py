"""Builds the website in docs/ from page.html, and the demo in docs/demo/ from the real web view.

    python -m website.build https://github.com/flocode-cloude/second-thoughts

Both are single files without a server, without cookies and without calls to other machines.
"""
from __future__ import annotations

import base64
import json
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from website import demo
from second_thoughts import web

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / "docs"
REPO = "https://github.com/flocode-cloude/second-thoughts"
NOW = datetime(2026, 6, 15, 15, 50)  # fixed, so that the same input always gives the same demo. The page moves it to today


def _font(file: Path) -> str:
    return "data:font/woff2;base64," + base64.b64encode(file.read_bytes()).decode()


def _data() -> str:
    """What the real server would answer for the made-up memory."""
    with tempfile.TemporaryDirectory() as d:
        view, _, _ = demo.build(Path(d) / "data", NOW)
        real, web.time = web.time, SimpleNamespace(time=NOW.timestamp)
        try:
            data = view.data()
        finally:
            web.time = real
        entries = {e["id"]: view.entry(e["id"]) for b in data["areas"] for e in b.get("entries", [])}
    data["devices"] = [{"name": "Laptop", "since": "2026-05-26"}, {"name": "Phone", "since": "2026-06-03"}]
    now = data["now"]
    for m in data["reports"]:
        m["at"] -= now
    data["calls"] = [[t - now, *rest] for t, *rest in data["calls"]]
    data.update(now=0, me="Laptop")
    # "<" would end the script early
    return json.dumps({"day": f"{NOW:%Y-%m-%d}", "data": data, "entries": entries}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def build(repo: str = REPO) -> None:
    if not re.fullmatch(r"https://[\w./-]+", repo):
        raise SystemExit("Expected an address like https://github.com/flocode-cloude/second-thoughts")
    sans = _font(web.PAGE / "font.woff2")
    page = (HERE / "page.html").read_text(encoding="utf-8")
    for a, b in (("@@F1@@", sans.partition(",")[2]), ("@@F2@@", _font(HERE / "fonts" / "sometype-mono.woff2").partition(",")[2]), ("@@REPO@@", repo.rstrip("/"))):
        page = page.replace(a, b)
    (DOCS / "demo").mkdir(parents=True, exist_ok=True)
    (DOCS / "index.html").write_text(page, encoding="utf-8", newline="\n")

    fake = (HERE / "demo.js").read_text(encoding="utf-8").replace("@@DATA@@", _data())
    view = (web.PAGE / "index.html").read_text(encoding="utf-8")
    for a, b in (("url(/font.woff2)", f"url({sans})"), ("<title>Second Thoughts.</title>", "<title>Second Thoughts. Demo of the web view</title>"),
                 ("<body>", (HERE / "demo-note.html").read_text(encoding="utf-8")), ("<script>", f"<script>{fake}</script>\n<script>")):
        assert view.count(a) == 1, a
        view = view.replace(a, b)
    (DOCS / "demo" / "index.html").write_text(view, encoding="utf-8", newline="\n")
    (DOCS / ".nojekyll").touch()
    (DOCS / "font-licenses.txt").write_text("\n\n".join((HERE / "fonts" / f"{n}-license.txt").read_text(encoding="utf-8").strip()
                                                         for n in ("host-grotesk", "sometype-mono")) + "\n", encoding="utf-8")
    print(f"docs/index.html {len(page) // 1024} KB, docs/demo/index.html {len(view) // 1024} KB, repository {repo}")


if __name__ == "__main__":
    build(*sys.argv[1:2])
