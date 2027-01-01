"""Checks for the Tuesday trial of Bank Hapoalim (scanner/tuesday.py). Run: python tests/test_tuesday.py"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
os.environ.pop("GEMINI_API_KEY", None)
import paper  # noqa: E402
import scan  # noqa: E402
import tuesday  # noqa: E402

IL = ZoneInfo("Asia/Jerusalem")


def bar(day, close):
    return datetime.fromisoformat(day).replace(tzinfo=IL), close


# 1. The record: sessions from the start on, each by its own date; writing it again changes nothing
week = [bar("2026-12-31", 76.0), bar("2027-01-01", 77.0), bar("2027-01-04", 75.0), bar("2027-01-05", 76.5), bar("2027-01-06", 76.5), bar("2027-01-07", 75.735)]
st = tuesday.record(None, week)
assert list(st["r"]) == ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"] and st["r"]["2027-01-05"] == 2.0 and st["r"]["2027-01-07"] == -1.0, st
assert tuesday.record(st, week) == st and tuesday.record(tuesday.record(None, week[:4]), week) == st, "a scan more or a scan less is the same record"
# a dividend later in the week scales the closes before it, and no change of a day moves
assert tuesday.record(st, [(t, c * 0.99) for t, c in week[:4]] + [(week[4][0], 76.5)])["r"]["2027-01-05"] == 2.0
# the source corrects a close: the day and the one after it are written again
fixed = tuesday.record(st, week[:3] + [bar("2027-01-05", 75.75), *week[4:]])
assert fixed["r"]["2027-01-05"] == 1.0 and abs(fixed["r"]["2027-01-06"] - 0.9901) < 1e-4 and fixed["r"]["2027-01-07"] == -1.0
# a session the source leaves out for a while keeps its own part, and the next day gets only the rest
gone = tuesday.record(st, [week[2], week[4], week[5]])
assert gone == st, (gone, st)
# older sessions stay when the history at hand no longer reaches them
assert tuesday.record(st, [week[5], bar("2027-01-08", 80.0)])["r"]["2027-01-05"] == 2.0
assert tuesday.record(None, []) == {"v": 1, "r": {}} and tuesday.record(st, week[:1]) == st
print("1 ok: the record")

# 2. The account: bought at the close before a Tuesday, sold at its close
s = tuesday.summary(st)
assert s["tue"] == {"n": 1, "up": 1, "avg": 2.0} and s["rest"]["n"] == 2 and s["worth"]["plain"] == {"tue": 10200, "hold": 10098}, s
assert s["tueFall"]["n"] == 1 and s["tueRise"]["n"] == 0 and s["restRise"]["n"] == 1 and s["restFall"]["n"] == 0, "Jan 7 came after a day that did not move"
buy = 10000 - paper.fee("bank", "ILS", 10000)
sold = buy * 1.02
assert abs(s["worth"]["bank"]["tue"] - (sold - paper.fee("bank", "ILS", sold))) <= 1 and s["worth"]["bank"]["tue"] < s["worth"]["cheap"]["tue"] < 10200
assert s["verdict"] == "early" and s["points"] == [{"d": "2027-01-05", "r": 2.0, "t": 10200, "h": 10200}]
# before anything was traded
empty = tuesday.summary(tuesday.record(None, week[:3]))
assert empty["verdict"] == "wait" and empty["tue"]["n"] == 0 and empty["worth"]["bank"] == {"tue": 10000, "hold": 10000} and empty["points"] == [] and "gap" not in empty
assert tuesday.summary(None)["verdict"] == "wait"
# a Tuesday without trading is no trade; the one after a holiday is bought at Friday's close
hol = tuesday.record(None, [bar("2027-01-04", 100), bar("2027-01-06", 90), bar("2027-01-08", 100), bar("2027-01-12", 101)])
h = tuesday.summary(hol)
assert h["tue"]["n"] == 1 and h["points"][0]["d"] == "2027-01-12" and h["worth"]["plain"]["tue"] == 10100, h
# a source without the first day: the first Tuesday still counts, without a word on how the day before was
late = tuesday.summary(tuesday.record(None, [bar("2027-01-01", 100), bar("2027-01-05", 101)]))
assert late["tue"]["n"] == 1 and late["tueFall"]["n"] == late["tueRise"]["n"] == 0
print("2 ok: the account")


# 3. The verdict, by a bar written before the first trade
def year(tue, rest, n):
    d, c, out = datetime(2027, 1, 4, tzinfo=IL), 100.0, []
    out.append((d, c))
    while sum(x.weekday() == 1 for x, _ in out) < n or out[-1][0].weekday() != 4:
        d += timedelta(days=1)
        if d.weekday() < 5:
            c *= 1 + (tue if d.weekday() == 1 else rest) / 100
            out.append((d, c))
    return tuesday.summary(tuesday.record(None, out))


assert year(1.0, 0.0, 47)["verdict"] == "early" and year(1.0, 0.0, 48)["verdict"] == "yes"
assert year(0.5, 0.1, 48)["verdict"] == "open" and year(0.1, 0.1, 48)["verdict"] == "no" and year(-0.3, 0.1, 48)["gap"] == -0.4
assert len(year(0.1, 0.1, 80)["points"]) == tuesday.NEED + 4 and year(0.1, 0.1, 80)["tue"]["n"] == 80
# it is read once: what comes after the 48th Tuesday moves the averages and not the verdict
first = year(1.0, 0.0, 48)
last = datetime.fromisoformat(first["judged"]["d"]).replace(tzinfo=IL)
d_, c_, seq = datetime(2027, 1, 4, tzinfo=IL), 100.0, [(datetime(2027, 1, 4, tzinfo=IL), 100.0)]
while sum(x.weekday() == 1 for x, _ in seq) < 60:
    d_ += timedelta(days=1)
    if d_.weekday() < 5:
        c_ *= 1 + ((1.0 if d_ <= last else -5.0) if d_.weekday() == 1 else 0.0) / 100
        seq.append((d_, c_))
after = tuesday.summary(tuesday.record(None, seq))
assert after["tue"]["n"] == 60 and after["gap"] < 0 and after["verdict"] == "yes" and after["judged"] == {"d": first["judged"]["d"], "gap": 1.0}, after
assert "judged" not in year(1.0, 0.0, 47)
print("3 ok: the verdict")

# 4. The year it is compared with: once a day, from the daily prices, and never part of the trial
days, closes, d, c = [], [], datetime(2025, 11, 3), 100.0
while d < datetime(2027, 1, 20):
    if d.weekday() < 5:
        c *= 1.01 if d.weekday() == 1 else 0.999
        days.append(d.date().isoformat())
        closes.append(c)
    d += timedelta(days=1)
back = tuesday.look_back(st, {"d": days, "c": closes}, "2027-01-20")
assert back["pastOn"] == "2027-01-20" and back["past"]["first"] == "2026-01-01" and back["past"]["last"] == "2026-12-31" and back["r"] == st["r"], back["past"]
assert back["past"]["tue"]["n"] == 52 and back["past"]["tue"]["avg"] == 1.0 and back["past"]["rest"]["avg"] == -0.1 and back["past"]["gap"] == 1.1
assert tuesday.summary(back)["past"]["worth"]["plain"]["tue"] == round(10000 * 1.01 ** 52) and tuesday.summary(back)["tue"]["n"] == 1
assert tuesday.look_back(back, None, "2027-01-21")["past"] == back["past"], "without prices the last figures stay"
assert "past" not in tuesday.look_back(None, {"d": days[-40:], "c": closes[-40:]}, "x"), "a few weeks are not the year"
print("4 ok: the year before")

# 5. The line of Tuesday evening
say = tuesday.evening(s, "2027-01-05", scan.pct)
assert "+2.0%" in say and "הראשון מתוך 48" in say and "10,200 ₪ לפני עמלות" in say and "10,098 ₪" in say, say
assert tuesday.evening(s, "2027-01-06", scan.pct) == "" and tuesday.evening(empty, "2027-01-05", scan.pct) == "" and tuesday.evening(None, "x", scan.pct) == ""
won = year(1.0, 0.0, 48)
assert tuesday.VERDICT["yes"] in tuesday.evening(won, won["points"][-1]["d"], scan.pct) and "מתוך" not in tuesday.evening(won, won["points"][-1]["d"], scan.pct)
assert "הרף" not in tuesday.evening(after, after["points"][-1]["d"], scan.pct) and "עברו 60 ימי שלישי" in tuesday.evening(after, after["points"][-1]["d"], scan.pct)
print("5 ok: the evening line")

# 6. Through the scans: Monday's close is waited for, a restart in between, Tuesday's evening summary, and the days after
tmp = Path(tempfile.mkdtemp())
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL, scan.research.HOURS = (tmp / f"{x}.json" for x in ("bars", "archive", "model", "hours"))
scan.WATCH = tmp / "watchlist.json"
scan.WATCH.write_text(json.dumps({"stocks": [{"id": "poli", "name": "בנק הפועלים", "nameEn": "Bank Hapoalim", "ticker": "POLI.TA", "category": "banks", "status": "traded", "queries": ["בנק הפועלים"], "match": ["הפועלים"]}]}), encoding="utf-8")
sent = []


def none(*a, **k):
    return None


def refuse(*a, **k):
    raise scan.requests.RequestException("no network here")


scan.requests.get = scan.requests.post = refuse
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = lambda offset: []
scan.fetch_news = scan.fetch_bing = lambda *a, **k: []
scan.fetch_yahoo = scan.fetch_outside = lambda *a: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = lambda: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.fetch_fundamentals = scan.fetch_sentiment = scan.reddit_posts = scan.research.fetch_daily = none
scan.research.fetch_hours = lambda *a: []
PRICES, DIVS = {}, {}


def prices_at(now):
    """The daily bars a feed would show at this moment: today's is there from the open on, and moves until the close."""
    def f(ticker):
        if ticker != "POLI.TA":
            return None
        out = []
        for day, (o, c_) in sorted(PRICES.items()):
            t = datetime.fromisoformat(day).replace(tzinfo=IL)
            if now < t.replace(hour=10):
                break
            out.append((t, (c_ if now >= t.replace(hour=17, minute=40) else o) * 100))
        return (out, "ILA", [], [1000] * len(out), {day: a * 100 for day, a in DIVS.items() if day <= now.date().isoformat()}) if len(out) > 1 else None
    return f


d, c = datetime(2026, 11, 16), 74.0
while d < datetime(2027, 1, 4):
    if d.weekday() < 5:
        c *= 1.001
        PRICES[d.date().isoformat()] = (c, c)
    d += timedelta(days=1)
PRICES.update({"2027-01-04": (76.0, 75.0), "2027-01-05": (75.2, 76.5), "2027-01-06": (76.0, 76.0), "2027-01-07": (76.0, 75.0),
               "2027-01-08": (75.0, 75.0), "2027-01-11": (75.0, 74.0), "2027-01-13": (75.0, 75.5)})      # Jan 12: no trading


def go(day, h, m=0):
    now = datetime.fromisoformat(day).replace(hour=h, minute=m, tzinfo=IL)
    scan.fetch_prices = prices_at(now)
    n = len(sent)
    scan.run(now.astimezone(timezone.utc))
    state, public = (json.loads(p.read_text(encoding="utf-8")) for p in (scan.STATE, scan.DATA))
    return state["tuesday"], public["tuesday"], sent[n:]


scan.STATE.write_text('{"seen": ["earlier"]}', encoding="utf-8")           # not the bot's first day
tue, pub, _ = go("2026-12-31", 14)
assert tue["r"] == {} and pub["verdict"] == "wait" and pub["worth"]["plain"]["tue"] == 10000, tue
tue, pub, _ = go("2027-01-04", 17, 30)
assert tue["r"] == {}, "Monday's price is not final yet"
tue, pub, _ = go("2027-01-04", 18, 5)
assert list(tue["r"]) == ["2027-01-04"] and pub["tue"]["n"] == 0
tue, pub, said = go("2027-01-05", 13)
assert list(tue["r"]) == ["2027-01-04"] and pub["tue"]["n"] == 0 and "ניסוי" not in "".join(said), "in the middle of Tuesday nothing is booked"
# the run is stopped, and another starts from the files it left; it books Tuesday once, however often it runs
for h in (18, 19, 20):
    tue, pub, said = go("2027-01-05", h, 10)
    assert pub["tue"] == {"n": 1, "up": 1, "avg": 2.0} and pub["worth"]["plain"]["tue"] == 10200 and "ניסוי יום שלישי" not in "".join(said), pub
_, _, said = go("2027-01-05", 22, 5)
assert "".join(said).count("ניסוי יום שלישי") == 1 and "10,200 ₪ לפני עמלות" in "".join(said), said
_, _, said = go("2027-01-05", 22, 10)
assert "ניסוי" not in "".join(said)
_, pub, said = go("2027-01-06", 22, 5)
assert "ניסוי יום שלישי" not in "".join(said) and pub["rest"]["n"] == 1
_, pub, said = go("2027-01-12", 22, 5)             # a Tuesday the exchange is closed, after two days nobody looked
assert pub["tue"]["n"] == 1 and pub["rest"]["n"] == 4 and "ניסוי יום שלישי" not in "".join(said), pub
_, pub, _ = go("2027-01-13", 22, 5)
assert pub["tue"]["n"] == 1 and pub["rest"]["n"] == 5 and pub["restFall"]["n"] == 3, pub
# its dividend day falls on a Tuesday: 75 opens and closes without the 0.75 it pays, and the day is what the rest did
PRICES.update({"2027-01-14": (75.5, 75.0), "2027-01-15": (75.0, 75.0), "2027-01-18": (75.0, 75.0), "2027-01-19": (74.25, 74.9925), "2027-01-20": (75.0, 74.9925)})
DIVS["2027-01-19"] = 0.75
tue, pub, said = go("2027-01-19", 22, 5)
assert tue["r"]["2027-01-19"] == 1.0 and pub["tue"]["n"] == 2 and pub["worth"]["plain"]["tue"] == 10302 and "+1.0%" in "".join(said), (tue["r"], pub["worth"])
tue, pub, _ = go("2027-01-20", 22, 5)
assert tue["r"]["2027-01-19"] == 1.0 and tue["r"]["2027-01-18"] == 0.0 and tue["r"]["2027-01-05"] == 2.0, "nor does it move the days before it"
# a stock taken off the list, or a broken record, stops nothing else
real = tuesday.record
tuesday.record = lambda *a: 1 / 0
kept = json.loads(scan.STATE.read_text(encoding="utf-8"))["tuesday"]
tue, pub, _ = go("2027-01-21", 12)
assert tue["r"] == kept["r"] and pub["tue"]["n"] == 2
tuesday.record = real
print("6 ok: through the scans")
print("tuesday checks passed")
