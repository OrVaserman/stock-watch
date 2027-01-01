"""Fetching without being held: limits, giving up, and a scan on a slow network. Run: python tests/test_net.py"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import net  # noqa: E402

# 1. A function that fetches: its answer, its error, and no answer at all
hold = threading.Event()
runs = []


@net.boxed(0.3)
def fetch(x):
    """doc"""
    runs.append(threading.current_thread())
    if x == "drip":
        hold.wait(20)
    if x == "bad":
        raise ValueError("refused")
    return x * 2


@net.boxed(5)
def both(x):
    return fetch(x) + fetch(x)             # one inside the other: the outer limit holds


def late(x):
    t = time.monotonic()
    try:
        fetch(x)
    except net.Late as exc:
        return round(time.monotonic() - t, 1), str(exc)


assert fetch("a") == "aa" and fetch("b") == "bb" and fetch.__name__ == "fetch" and runs[0] is runs[1], "one thread, whose connections stay open"
assert both("c") == "cccc"
try:
    fetch("bad")
    raise AssertionError("its error is the caller's")
except ValueError as exc:
    assert str(exc) == "refused"
assert late("drip") == (0.3, "no whole answer in 0.3 seconds") and fetch("d") == "dd" and runs[-1] is not runs[0], "another thread takes over"
assert [late("drip")[0] for _ in range(4)] == [0.3, 0.3, 0.3, 0.0], "after three in a row it is not asked again"
assert late("e") == (0.0, "given up for this scan")
net.start()
assert fetch("f") == "ff" and net.spent() == {"fetch": [1, 0.0, 0.0]}, "the next scan begins anew"
hold.set()
print("1 ok: limits")

# 2. Scan by scan on a slow network: the search stops in time and goes on where it stopped; after two such scans, another machine
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
flag = tmp / "flag"
os.environ["RESTART_FLAG"] = str(flag)
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
scan.send_telegram = lambda text: True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "עברית"
scan.fetch_fundamentals = scan.fetch_sentiment = scan.fetch_prices = lambda x: None
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = scan.fetch_outside = lambda *a: []
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
scan.STATE.write_text('{"seen": ["earlier"]}')
stocks = [s["id"] for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]]
owner = {q: s["id"] for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"] for q in s["queries"][:1]}
asked, SLOW = [], [0.02]


def search(query, lang, *a, **k):
    asked.append(query)
    time.sleep(SLOW[0])
    return []


scan.fetch_news = search
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
t = [datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)]


def go():
    t[0] += timedelta(minutes=15)
    asked.clear()
    began = time.monotonic()
    scan.run(t[0])
    return list(dict.fromkeys(owner[q] for q in asked if q in owner)), time.monotonic() - began


scan.NEWS_SECONDS = 0.5
first, _ = go()
at = state()["newsFrom"]
assert first and len(first) < len(stocks) and at in stocks and first == stocks[:len(first)], (first, at)
second, _ = go()
assert second[0] == at and second != first, "the next scan begins with the stock the last one did not get to"
SLOW[0], scan.NEWS_SECONDS = 0, 150
third, _ = go()
assert sorted(third) == sorted(stocks) and state()["newsFrom"] is None and go()[0] == stocks, "on a good network all of them, in their order"
assert not state()["slowScans"] and not flag.exists() and json.loads(scan.DATA.read_text(encoding="utf-8"))["meta"]["took"] >= 0
limit, scan.SLOW_SCAN = scan.SLOW_SCAN, 0
go()
assert len(state()["slowScans"]) == 1 and not flag.exists(), "one slow scan is written down"
go()
assert [r["n"] for r in state()["slowScans"]] == [5, 6] and flag.read_text() == "two slow scans in a row", "two in a row: another machine"
scan.SLOW_SCAN = limit
go()
assert not flag.exists()
print("2 ok: a slow network\nALL OK")
