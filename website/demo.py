"""A memory with made-up content, to look at the web view without setting anything up.

    python -m website.demo                    # http://127.0.0.1:8711, stops with Ctrl+C
    python -m website.demo --port 9000 --address 100.64.0.1

It lives in a temporary folder and is gone afterwards. No model is called, nothing leaves the machine. The demo on the
website is built from the same content, see build.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import threading
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("SECOND_THOUGHTS_SETTINGS", "/dev/null")  # never touch the settings of a real server
os.environ["SECOND_THOUGHTS_OWNER"] = "Alex"
os.environ["SECOND_THOUGHTS_LOCKED"] = ""

from second_thoughts.format import Document, Entry, Topic, render  # noqa: E402
from second_thoughts.inbox import Report  # noqa: E402
from second_thoughts.keys import Keyring  # noqa: E402
from second_thoughts.server import Memory, build_app, check_address  # noqa: E402
from second_thoughts.store import Store  # noqa: E402
from second_thoughts.titles import Titles, _fingerprint  # noqa: E402
from second_thoughts.usage import Usage  # noqa: E402
from second_thoughts.web import AccessLog, Browsers, WebView  # noqa: E402

LISBON, BIKE, GARDEN, DINNER = "lisbon", "bike", "garden", "dinner"
# id, title, statement, source, days ago, proof, topic
ENTRIES = [
    ("lisbon/flight-time", "Flight departure time", "The flight to Lisbon leaves at 9:40.", "checked", 18, "ticket.pdf: departure 9:40", "Travel"),
    ("lisbon/hotel", "Hotel booking", "The hotel in Lisbon still has to be booked.", "owner", 1, "Alex: the hotel is still open", "Hotel"),
    ("lisbon/cabin-bag", "Cabin bag", "One cabin bag is included in the Lisbon tickets.", "owner", 12, "Alex: we only take cabin bags", "Travel"),
    ("lisbon/tram-tickets", "Tram tickets", "A day ticket for the trams in Lisbon is cheaper than four single rides.", "web", 9, "https://example.org/lisbon-trams", "City"),
    ("lisbon/bus-route", "Old bus route", "The airport bus in Lisbon stops at the main square.", "checked", 21, "timetable.pdf, page 2", "City"),
    ("bike/rear-brake", "Rear brake", "The rear brake of the bike is fixed.", "owner", 0, "Alex: the rear brake works again", "Repairs"),
    ("bike/chain-price", "Price of a chain", "A new chain for the bike costs about 25 euros.", "web", 0, "https://example.org/bike-chains", "Parts"),
    ("bike/tyre-size", "Tyre size", "The bike has 28 inch tyres, 37 mm wide.", "checked", 15, "printed on the tyre: 37-622", "Parts"),
    ("garden/sowing", "Sowing dates", "Tomatoes are sown indoors from the middle of March.", "checked", 20, "back of the seed packet", "Plants"),
    ("garden/tomatoes", "Tomato varieties", "The balcony gets two cherry tomatoes and one beef tomato.", "owner", 19, "Alex: two small ones, one big one", "Plants"),
    ("garden/pots", "Pot sizes", "A tomato plant needs a pot with at least 20 liters.", "guess", 28, "", "Plants"),
    ("dinner/menu", "Menu", "There will be lasagna and a chocolate cake.", "owner", 4, "Alex: lasagna, then the chocolate cake", "Food"),
    ("dinner/guests", "Guest list", "Eight guests are coming to the birthday dinner.", "owner", 5, "Alex: we are eight", "People"),
    ("preferences/window-seat", "Window seat", "Alex always wants a window seat.", "owner", 2, "Alex: always book a window seat", "Travel"),
    ("preferences/short-answers", "Short answers", "Alex wants short answers, the result first.", "owner", 26, "Alex: result first, keep it short", "Answers"),
    ("devices/laptop", "Your laptop", "The laptop has 16 GB of RAM.", "owner", 25, "Alex: it has 16", "Laptop"),
    ("knowledge/grill", "How to clean a grill", "A grill is easiest to clean while it is still warm.", "owner", 26, "Alex: clean it while it is warm", "Household"),
    ("health/one", "", "Made-up entry one.", "owner", 14, "", "Notes"),
    ("health/two", "", "Made-up entry two.", "owner", 14, "", "Notes"),
    ("personal/one", "", "Made-up entry three.", "owner", 14, "", "Notes"),
]
PROJECTS = [
    (LISBON, "Trip to Lisbon", "active", 0, "Flights are booked, the hotel is still open.", "## Next steps\n\n- Book a hotel near the river\n- Check the seats\n\n## Dates\n\nFour days in the second week of May."),
    (BIKE, "Bike repair", "active", 2, "The rear brake is fixed, the chain is next.", "## Next steps\n\n- Order a chain\n- Clean the gears"),
    (GARDEN, "Balcony garden", "waiting", 6, "Tomatoes and herbs are planned, sowing starts in March.", "## Next steps\n\n- Get three big pots\n- Sow the tomatoes"),
    (DINNER, "Birthday dinner", "done", 3, "Eight guests, the menu is set.", "## Shopping\n\n- Everything for the lasagna\n- Candles"),
]
WAY = {"preferences": "me", "devices": "me", "health": "me", "personal": "me"}
WAITING = "lisbon/flight-time"
# minutes ago, sender, area, text, source, quote, proof, result, seconds of checking (None = not checked yet)
REPORTS = [
    (5, "phone", LISBON, "There is a hotel near the river with free rooms.", "web", "", "https://example.org/river-hotel", None, None),
    (28, "phone", LISBON, "The flight to Lisbon leaves at 11:00.", "guess", "", "", f"disputed: {WAITING}@2", 14),
    (99, "laptop", LISBON, "Flights are booked, the hotel is still open.\nStatus: active\n\n## Next steps\n\n- Book a hotel near the river\n- Check the seats\n\n## Dates\n\nFour days in the second week of May.", "checked", "", "two tickets in the travel folder", "status updated: lisbon/status@3", 0),
    (194, "laptop", BIKE, "The rear brake is fixed.", "owner", "the rear brake works again", "", "new: bike/rear-brake@1", 11),
    (334, "assistant", BIKE, "A new chain costs about 25 euros.", "web", "", "https://example.org/bike-chains", "new: bike/chain-price@1", 9),
    (1704, "laptop", LISBON, "The hotel still has to be booked.", "owner", "the hotel is still open", "", "new: lisbon/hotel@1", 12),
    (1790, "phone", DINNER, "Alex likes chocolate cake.", "guess", "", "", "already known: dinner/menu", 8),
    (3104, "laptop", "preferences", "Always book a window seat.", "owner", "always book a window seat", "", "new: preferences/window-seat@1", 10),
]
# read, days since, found, days since, per agent
USAGE = {
    WAITING: {"laptop": (24, 0, 12, 0), "phone": (14, 0, 9, 1)}, "lisbon/status": {"phone": (20, 0, 5, 0), "laptop": (14, 0, 4, 1)},
    "preferences/window-seat": {"assistant": (18, 0, 10, 0), "laptop": (9, 1, 8, 1)}, "preferences/short-answers": {"laptop": (25, 0, 4, 2)},
    "bike/rear-brake": {"laptop": (12, 0, 6, 0)}, "dinner/menu": {"phone": (11, 1, 3, 1)}, "lisbon/hotel": {"laptop": (9, 1, 7, 1)},
    "garden/status": {"laptop": (7, 1, 2, 3)}, "bike/status": {"laptop": (6, 2, 4, 2)}, "dinner/guests": {"phone": (6, 3, 1, 3)},
    "dinner/status": {"laptop": (5, 3, 1, 3)}, "lisbon/tram-tickets": {"assistant": (4, 4, 5, 4)}, "devices/laptop": {"laptop": (3, 6, 2, 6)},
    "garden/sowing": {"laptop": (2, 9, 3, 9)}, "bike/chain-price": {"assistant": (1, 0, 2, 0)}, "lisbon/cabin-bag": {"phone": (0, 0, 4, 8)},
    "garden/tomatoes": {"laptop": (1, 12, 1, 12)}, "bike/tyre-size": {"assistant": (0, 0, 2, 15)},
}
LOOKUPS = {"laptop": [0, 0, 0, 5, 2, 0, 7, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 9, 2, 0, 6, 3, 5, 2], "phone": [0, 0, 0, 0, 0, 0, 0, 8, 0, 0, 0, 0, 0, 5, 2, 0, 0, 0, 0, 0, 0, 9, 1, 8],
           "assistant": [6, 3, 0, 0, 4, 0, 0, 0, 0, 0, 0, 9, 2, 0, 0, 0, 0, 8, 9, 0, 0, 0, 0, 0]}


def build(folder: Path, now: datetime) -> tuple[WebView, Keyring, dict[str, str]]:
    """Writes the made-up memory and returns the web view for it, plus one key per agent."""
    def day(n: int) -> str:
        return f"{now - timedelta(days=n):%Y-%m-%d}"

    def put(area: str, name: str, x: Topic | Document) -> None:
        root = folder / "memory" / ("knowledge" if area == "knowledge" else f"{WAY.get(area, 'projects')}/{area}")
        root.mkdir(parents=True, exist_ok=True)
        (root / f"{name}.md").write_text(render(x), encoding="utf-8")

    topics: dict[tuple[str, str], Topic] = {}
    for id, _, statement, source, ago, proof, title in ENTRIES:
        area = id.split("/")[0]
        t = topics.setdefault((area, title), Topic(f"{area}/{title.lower()}-topic", title, title))
        kind = "decision" if area == "preferences" else "fact"
        e = Entry(id, statement, kind, source, day(ago), proof=proof)
        if id == WAITING:
            e.version, e.state = 2, "disputed"
            e.counter_statement, e.counter_source, e.counter_date = "The flight to Lisbon leaves at 11:00.", "guess", day(0)
        t.entries.append(e)
    for (area, title), t in topics.items():
        put(area, title.lower(), t)
    for name, title, status, ago, statement, text in PROJECTS:
        put(name, "status", Document(f"{name}/status", statement, "fact", "owner", day(ago), 3 if name == LISBON else 1, title=title, status=status, text=text))
    for n, (minutes, sender, area, text, source, quote, proof, result, seconds) in enumerate(REPORTS):
        arrived = (now - timedelta(minutes=minutes)).astimezone()
        id = f"inbox/{arrived:%Y-%m-%d}-{sender}-{n:08x}"
        m = Report(id, arrived.isoformat(timespec="seconds"), sender, source, bool(quote), f"{arrived:%Y-%m-%d}", text, area, proof, quote,
                   state="done" if result else "open", result=[result] if result else [])
        file = folder / ("inbox/done/" + m.received[:7] if result else "inbox") / f"{id.split('/')[1]}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(asdict(m), ensure_ascii=False, indent=1), encoding="utf-8")
        if seconds is not None:
            os.utime(file, (arrived.timestamp() + seconds,) * 2)
    for b in (["init", "-q", "-b", "main"], ["config", "user.name", "Demo"], ["config", "user.email", "demo@localhost"], ["add", "-A"], ["commit", "-qm", "Made-up memory"]):
        subprocess.run(["git", "-C", str(folder), *b], check=True)

    beside = folder.with_name(folder.name + "-server")
    beside.mkdir(exist_ok=True, mode=0o700)
    statements = {id: (title, statement) for id, title, statement, *_ in ENTRIES if title}
    (beside / "titles.json").write_text(json.dumps({k: [_fingerprint(s), t] for k, (t, s) in statements.items()}), encoding="utf-8")
    (beside / "usage.json").write_text(json.dumps({"since": day(28), "entries": {
        k: {n: [r, day(rd) if r else "", f, day(fd) if f else ""] for n, (r, rd, f, fd) in v.items()} for k, v in USAGE.items()}}), encoding="utf-8")
    marker = beside / "last-backup"
    marker.touch()
    os.utime(marker, (now.timestamp() - 1500,) * 2)

    lock = threading.Lock()
    store = Store(folder / "memory", beside / "search.db")
    memory = Memory(folder, store, marker)
    memory.usage = Usage(beside / "usage.json")
    keyring = Keyring(beside / "keys.json")
    keys = {"laptop": keyring.new("laptop", full=True, owner=True), "phone": keyring.new("phone", owner=True), "assistant": keyring.new("assistant", web=True)}
    log = AccessLog()
    start = now.timestamp() - 86400
    calls = []
    for name, hours in LOOKUPS.items():
        for hour, count in enumerate(hours):
            for i in range(count):
                n = int(hashlib.sha256(f"{name}{hour}{i}".encode()).hexdigest(), 16)
                calls.append((int((start + hour * 3600 + 120 + n % 3300) * 1000), name, ("search", "read", "status")[n % 3], 20 + n % 60))
    log.calls.extend(sorted(calls))
    return WebView(memory, keyring, Browsers(beside / "browsers.json"), log, Titles(store, beside / "titles.json", lock=lock), lock), keyring, keys


def main() -> None:
    import uvicorn
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8711)
    p.add_argument("--address", default="127.0.0.1", help="only private addresses are accepted")
    a = p.parse_args()
    check_address(a.address)
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    with tempfile.TemporaryDirectory(prefix="second-thoughts-demo-") as d:
        web, keyring, keys = build(Path(d) / "data", datetime.now())
        logging.getLogger("second-thoughts").setLevel(logging.INFO)
        logging.getLogger("second-thoughts").addHandler(web.access_log)
        code = web.browsers.new_code()
        print(f"Made-up memory: http://{a.address}:{a.port}\nCode: {code[:3]} {code[3:]} (valid for 10 minutes, once)\nKey for trying the four commands: {keys['laptop']}", flush=True)
        hosts = [f"{h}:{a.port}" for h in {a.address, "localhost"}]
        uvicorn.run(build_app(web.memory, keyring, hosts, web.lock, web), host=a.address, port=a.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
