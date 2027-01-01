"""How far the next close may be: the study, the range of a day, and its grade. Run: python tests/test_ranges.py"""
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import model  # noqa: E402
import ranges  # noqa: E402
import scan  # noqa: E402

NY, IL = ZoneInfo("America/New_York"), ZoneInfo("Asia/Jerusalem")
il = lambda m, d, h, mi=0, y=2027: datetime(y, m, d, h, mi, tzinfo=IL)

# 1. Which session a call is about, and what kind of a day it is
day = lambda t, when: scan.coming_session(t, when).isoformat()
assert day("POLI.TA", il(1, 4, 9)) == "2027-01-04" == day("AMD", il(1, 4, 9)) and day("POLI.TA", il(1, 4, 17, 30)) == "2027-01-04", "until the close is final"
assert day("POLI.TA", il(1, 4, 18, 30)) == "2027-01-05" and day("AMD", il(1, 4, 22)) == "2027-01-04" and day("AMD", il(1, 5, 1)) == "2027-01-05"
assert day("POLI.TA", il(1, 1, 15, 30)) == "2027-01-04" and day("AMD", il(1, 1, 9)) == "2027-01-04", "Friday closes early there; New Year in New York"
assert day("AMD", il(1, 2, 12)) == day("POLI.TA", il(1, 3, 12)) == "2027-01-04" and day("AMD", il(1, 18, 9)) == "2027-01-19", "a weekend, a holiday"
assert [ranges.kind_of(*a) for a in (("AMD", 3), ("POLI.TA", 3), ("POLI.TA", 1), ("AMD", 1, "out"))] == ["day", "weekend", "day", "results"]
late, soon = [["2026-02-03T21:16:00Z", "8-K", "2.02,9.01"]] * 4, [["2026-02-03T12:16:00Z", "8-K", "2.02,9.01"]] * 3
assert scan.results_hours({"AMD": {"f": late}, "LMT": {"f": soon}, "NEW": {"f": late[:2]}, "X": {"f": [["2026-02-03T21:16:00Z", "8-K", "5.02"]] * 5}}) == {"AMD": "after", "LMT": "before"}


# 2. The study: made-up stocks, calm and wild, whose days after results and weekends are bigger
def sessions(n, last=date(2026, 12, 31), ta=False):
    out, d = [], last
    while len(out) < n:
        if d.weekday() < 5 and (ta or d not in (date(2026, 12, 25),)):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def made_up(wild=3.0, weekends=1.6):
    rng, book, sec = np.random.default_rng(3), {}, {}
    for k in range(16):
        t, ta, swing = f"T{k}" + (".TA" if k % 4 == 0 else ""), k % 4 == 0, 1 + 0.5 * (k % 7)
        ds = sessions(700, ta=ta)
        told = set(range(60 + k, 700, 63)) if not ta else set()
        r = rng.standard_normal(700) * swing
        for i, d in enumerate(ds):
            r[i] *= wild if i in told else weekends if ta and i and (d - ds[i - 1]).days >= 3 else 1
        c = 100 * np.cumprod(1 + r / 100)
        book[t] = {"d": [d.isoformat() for d in ds], "c": [round(float(x), 4) for x in c], "role": "watch" if k < 8 else "peer"}
        # published at 21:16 in London the day before: after the close in New York
        sec[t] = {"f": [[f"{ds[i - 1].isoformat()}T21:16:00Z", "8-K", "2.02,9.01"] for i in sorted(told)] + [[f"{ds[40].isoformat()}T21:16:00Z", "10-Q", ""]]}
    return {"t": book}, sec


bars, sec = made_up()
reacts = model.results_sessions(bars, sec)
assert reacts["T0.TA"] == set() and len(reacts["T1"]) == 11 and date.fromisoformat(bars["t"]["T1"]["d"][61]).toordinal() in reacts["T1"]
st = ranges.study(bars, reacts)
json.dumps(st)
assert 77 <= st["in"] <= 83 and st["n"] > 3000 and set(st["by"]) == {t for t, b in bars["t"].items() if b["role"] == "watch"}, st
low, high, n = st["kinds"]["day"]
assert -1.6 < low < -1.1 and 1.1 < high < 1.6 and st["kinds"]["results"][1] > 2 * high and st["kinds"]["weekend"][1] > 1.2 * high, st["kinds"]
assert all(70 <= share <= 90 for share, n in st["kindIn"].values()) and st["kindIn"]["results"][1] >= 40, st["kindIn"]
blind = ranges.study(bars)                      # without the days of results the ordinary ends have to hold them too
assert "results" not in blind["kinds"] and ranges.study({"t": {}}) is None and ranges.study({"t": {"T1": bars["t"]["T1"]}}) is None
week = st["week"]                               # five such days: wider than one, and a week with results in it wider still
assert 75 <= week["in"] <= 85 and week["n"] > 3000 and 2 * high < week["ends"][1] < 3.5 * high and week["endsResults"][1] > 1.3 * week["ends"][1], week
assert blind["week"]["endsResults"] is None and ranges.week({"t": {"T1": bars["t"]["T1"]}}) is None
print("1-2 ok: sessions, kinds of days, the study, the week")

# 3. The range of one day
rec = {"ends": [[0.0, -1.0, 1.0, 900], [0.2, -1.1, 1.1, 800], [1.0, -1.5, 2.0, 90]], "endsResults": [-2.5, 3.0, 49], "fit": {"beta": [0.8, 0.5], "q": []}}
E = lambda *a, **k: ranges.expected(st, 2.0, *a, **k)
assert E("day") == {"lo": round(2 * low, 2), "hi": round(2 * high, 2), "why": "day"}
assert E("day", rec, 0.1, 0.0)["why"] == "day" and E("day", rec, 0.1, 0.0)["hi"] - E("day", rec, 0.1, 0.0)["lo"] == 4.0
big = E("day", rec, 6.0, 0.5)
assert big["why"] == "outside" and big["lo"] > -1.0 and big["hi"] - big["lo"] == 7.0, big
assert E("day", rec, None, 0.5) == E("day") and E("day", {}, 6.0, 0.5) == E("day"), "without a price outside hours it goes by the days before"
assert E("results", rec, 6.0, 0.0)["why"] == "results" and round(E("results", rec, 6.0, 0.0)["hi"] - E("results", rec, 6.0, 0.0)["lo"], 2) == 11.0 and E("results")["hi"] > 2 * E("day")["hi"]
assert E("results", dict(rec, endsResults=None), 6.0, 0.0) is None and ranges.expected({}, 2.0, "day") is None and ranges.expected({"kinds": {}}, 2.0, "weekend") is None
dual = {"fit": {"beta": 0.5, "q": [round(-2 + 4 * i / 100, 3) for i in range(101)]}}
assert E("day", dual=dual, gap=4.0) == {"lo": round(2 - 1.6 * 2, 2), "hi": round(2 + 1.6 * 2, 2), "why": "newyork"}
closes = lambda n=64, last=date(2027, 1, 1), step=(2.0, -1.9): [(datetime(d.year, d.month, d.day, tzinfo=IL), 100.0 * (1.02 if i % 2 else 1.0)) for i, d in enumerate(sessions(n, last, True))]
study = {"reach": st, "outside": {"night": dict(rec, of=["AMD"], young={"ANT": {"on": True}, "XTND": {"on": False}})}}
R = lambda t, results="", now=il(1, 4, 9), n=64, **k: scan.reach_now(t, closes(n), now, study, results, **k)
got = R("POLI.TA")
assert got["d"] == "2027-01-04" and got["why"] == "weekend" and got["pLo"] < got["ref"] < got["pHi"] and abs(got["pHi"] / got["ref"] - 1 - got["hi"] / 100) < 1e-3, got
assert R("POLI.TA", now=il(1, 4, 20))["d"] == "2027-01-05" and R("POLI.TA", None) is None and R("POLI.TA", n=15) is None
out = dict(own=5.0, future=0.3)
assert R("AMD", **out)["why"] == R("ANT", **out)["why"] == "outside" and R("XTND", **out) == R("XTND"), "one whose price outside hours says nothing goes by its days"
assert R("AMD", "out", **out)["hi"] != R("AMD", "due", **out)["hi"] == R("AMD", "due")["hi"], "results that are not out yet are not in the price either"
assert scan.reach_now("AMD", closes(), il(1, 4, 9), {}) is None
running = closes() + [(datetime(2027, 1, 4, tzinfo=IL), 150.0)]
assert scan.reach_now("POLI.TA", running, il(1, 4, 12), study) == R("POLI.TA", now=il(1, 4, 12)), "today's unfinished bar is not in it"

# the week: five sessions from the coming one, and the company's results inside it or not
W = lambda suffix, *due, day=date(2027, 1, 4): scan.results_within(suffix, day, due)
assert not W("", None, None) and W("", "2027-01-04", "after") and W("", "2027-01-08", "before") and W("", "2027-01-08", None)
assert not W("", "2027-01-08", "after") and not W("", "2027-01-09", None) and not W("", "2027-01-03", "after") and W("", "2027-01-11", "before", day=date(2027, 1, 5))
assert W("", "2027-01-21", "after", day=date(2027, 1, 15)) and not W("", "2027-01-22", "after", day=date(2027, 1, 15)), "Jan 18 is a holiday in New York"
assert W(".TA", "2027-01-06", None) is None and W(".TA", "2027-01-20", None) is False
w = R("AMD")["week"]
assert w["lo"] < R("AMD")["lo"] < 0 < R("AMD")["hi"] < w["hi"] and abs(w["pHi"] / R("AMD")["ref"] - 1 - w["hi"] / 100) < 1e-3, w
assert R("AMD", due=("2027-01-05", "after"))["week"]["hi"] > 1.3 * w["hi"] and R("AMD", "out")["week"] == R("AMD", due=("2027-01-05", "after"))["week"]
assert R("AMD", due=("2027-02-02", "after"))["week"] == w and "week" not in R("POLI.TA", due=("2027-01-06", None)) and "week" in R("POLI.TA", due=("2027-03-06", None))

# 4. Graded with the call, against the same close
f = {"stockId": "amd", "at": "2027-01-04T07:00:00Z", "dir": "up", "horizonDays": 1, "priceAt": 100.0, "lo": -2.0, "hi": 3.0}
for price, inside in ((102.9, True), (103.1, False), (98.0, True), (97.9, False)):
    scan.grade_extras(f, 100.0, price, 1)
    assert f["in"] is inside, price
plain = {"dir": "up"}
scan.grade_extras(plain, 100.0, 101.0, 1)
far = {"dir": "up", "horizonDays": 5, "lo": -5.0, "hi": 6.0}
scan.grade_extras(far, 100.0, 105.5, 5)
assert "in" not in plain and far["in"] and ranges.score([f, dict(f, **{"in": True}), plain, far]) == {"n": 2, "in": 1, "weekN": 1, "weekIn": 1}
money = [{"id": "poli", "name": "בנק הפועלים", "focus": True, "currency": "ILS", "reach": got}, {"id": "amd", "name": "AMD", "currency": "USD", "reach": got}]
text = scan.reach_block(money, [dict(f, targetDate="2027-01-01", **{"in": True}), dict(f, targetDate="2027-01-01", **{"in": False}), dict(f, targetDate="2026-12-31", **{"in": True})], il(1, 4, 9))
assert "בנק הפועלים: בין" in text and "AMD" not in text and "אחרי סוף שבוע" in text and "ב-1.1 נפלו בתוך הטווח 1 מתוך 2 סגירות" in text, text
assert scan.reach_block(money, [], il(1, 5, 9)) == "" and "נפלו בתוך" not in scan.reach_block(money, [], il(1, 4, 9))
print("3-4 ok: the range of a day, and its grade")

# 5. Scan by scan: given with the call of the morning, standing until the close, graded after it
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = scan.fetch_halts = lambda *a: []
scan.translate_he = lambda text: "תרגום"
scan.fetch_fundamentals = scan.fetch_sentiment = lambda x: None
scan.fetch_news = lambda *a, **k: []
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = scan.fetch_outside = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
LAST = {"day": date(2026, 12, 31), "move": 0.0}


def prices(ticker):
    ta = ticker.endswith(".TA")
    ds = [d for d in sessions(200, LAST["day"], ta) if d >= date(2026, 9, 1) and (ta or d != date(2027, 1, 1))]
    vals, v = [], 100.0
    for i, d in enumerate(ds):
        v *= 1 + (LAST["move"] if d == date(2027, 1, 4) else 2.0 if i % 2 else -1.96) / 100
        vals.append(v)
    return [(datetime(d.year, d.month, d.day, tzinfo=IL if ta else NY), x * (100 if ta else 1)) for d, x in zip(ds, vals)], "ILA" if ta else "USD", [], [], {}


scan.fetch_prices = prices
scan.STATE.write_text(json.dumps({"seen": ["earlier"], "study": {"reach": st, "dual": {}, "filings": None, "rates": {}, "ranges": {}, "outside": {}, "resV": scan.RES_V, "trainedOn": "2027-01-04"}}))


def go(t):
    sent.clear()
    scan.run(t.astimezone(timezone.utc))
    return json.loads(scan.DATA.read_text(encoding="utf-8")), "\n\n".join(sent)


LAST["day"] = date(2027, 1, 1)
d, text = go(il(1, 4, 9, 1))
stock = lambda d, sid: next(s for s in d["stocks"] if s["id"] == sid)
call = lambda d, sid: next(f for f in d["forecasts"] if f["id"] == f"{sid}-2027-01-04")
far = next(f for f in d["forecasts"] if f["id"] == "poli-2027-01-04-w")
assert call(d, "poli")["rw"] == "weekend" and call(d, "amd")["rw"] == "day" and far["lo"] < call(d, "poli")["lo"] and far["hi"] > call(d, "poli")["hi"] and "rw" not in far
was = stock(d, "poli")["reach"]
assert was["d"] == "2027-01-04" and was["lo"] == call(d, "poli")["lo"] and "📐" in text and text.count("• בנק הפועלים: בין") == 1 and "Palantir: בין" in text, text
LAST.update(day=date(2027, 1, 4), move=2.5)
d, text = go(il(1, 4, 13, 1))
assert {k: stock(d, "poli")["reach"][k] for k in ("lo", "hi", "d", "pLo")} == {k: was[k] for k in ("lo", "hi", "d", "pLo")} and "📐" not in text, "it stands while the session runs, and is said once"
d, _ = go(il(1, 4, 18, 30))
f = call(d, "poli")
assert f["outcome"] and f["in"] is (f["lo"] <= 2.5 <= f["hi"]) and "in" not in call(d, "amd") and stock(d, "poli")["reach"]["d"] == "2027-01-05" and stock(d, "amd")["reach"]["d"] == "2027-01-04", f
assert d["reachLive"]["n"] == sum("in" in x for x in d["forecasts"]) >= 5
d, text = go(il(1, 5, 9, 1))
assert call(d, "amd")["in"] is (call(d, "amd")["lo"] <= 2.5 <= call(d, "amd")["hi"]) and "ב-4.1 נפלו בתוך הטווח" in text, text[-900:]
print("5 ok: given in the morning, graded in the evening\nALL OK")
