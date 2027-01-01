"""The second call for the American stocks, twenty minutes before New York opens. Run: python tests/test_preopen.py"""
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import preopen  # noqa: E402
import scan  # noqa: E402

NY, IL = ZoneInfo("America/New_York"), ZoneInfo("Asia/Jerusalem")
ny = lambda m, d, h, mi=0, y=2027: datetime(y, m, d, h, mi, tzinfo=NY)

# 1. When: once, in the last twenty minutes of a day New York trades
assert preopen.due(ny(1, 4, 9, 10), None) == "2027-01-04" and preopen.due(ny(1, 4, 9, 29), {}) == "2027-01-04"
assert [preopen.due(t, {}) for t in (ny(1, 4, 9, 9), ny(1, 4, 9, 30), ny(1, 4, 2), ny(1, 1, 9, 15), ny(1, 2, 9, 15), ny(1, 18, 9, 15))] == [""] * 6, "too early, open, night, a holiday, Saturday, a holiday"
assert preopen.due(ny(1, 4, 9, 15), {"day": "2027-01-04"}) == "" and preopen.due(ny(1, 5, 9, 15), {"day": "2027-01-04"}) == "2027-01-05"
call = lambda d="up", pc=2.0, am="flat", conf=66, **k: dict({"dir": d, "conf": conf, "basis": "outside", "pc": pc, "am": am}, **k)
assert preopen.enough({"a": call(), "b": call(), "c": call()}) and not preopen.enough({"a": call(), "b": call(), "c": call(pc=None), "d": call(pc=None)})

# 2. Judged from the close before to the close after, and the way that was left from the first price
state = preopen.record(None, "2027-01-04", {"a": call("up", lo=-1.0, hi=2.5, pLo=99.0, pHi=102.5), "b": call("down", -3.0, None, lo=-6.0, hi=3.5, pLo=94.0, pHi=103.5), "c": call("flat", 0.1, "up")}, "2027-01-04T14:10:00Z")
bars = [(ny(12, 31, 0, y=2026), 100.0), (ny(1, 4, 0), 103.0)]
assert preopen.grade(state, "a", bars, {"2027-01-04": 102.0}, lambda d: False) == 0, "the close is not settled"
assert preopen.grade(state, "a", bars, {"2027-01-04": 102.0}, lambda d: True) == 1 and preopen.grade(state, "a", bars, {}, lambda d: True) == 0
a = state["rows"][0]
assert a["c"] == 3.0 and a["ok"] and a["amOk"] is False and a["left"] == 0.98, a
preopen.grade(state, "b", bars, {"2027-01-04": 105.0}, lambda d: True)
assert state["rows"][1]["ok"] is False and "amOk" not in state["rows"][1] and state["rows"][1]["left"] == -1.9
assert preopen.morning(state) == "", "one of them is still open"
preopen.grade(state, "c", [(bars[0][0], 100.0), (bars[1][0], 101.0)], {}, lambda d: True)
assert preopen.score(state["rows"]) == {"n": 3, "ok": 2, "amN": 2, "amOk": 1, "both": 2, "wayN": 2, "way": 2, "changed": 2, "inN": 2, "in": 1}, preopen.score(state["rows"])
line = preopen.morning(state)
assert "בתוך הטווח שנמסר אז: 1 מתוך 2 סגירות" in line and "pLo" not in state["rows"][0] and "lo" not in state["rows"][2], line
assert "(4.1)" in line and "2 מתוך 3 נכונות" in line and "תחזית הבוקר של אותו יום: 1 מתוך 2" in line and preopen.morning(state) == "", line
many = None
for i in range(200):
    many = preopen.record(many, f"d{i:03d}", {k: call() for k in "abcdefgh"}, "x")
assert len(many["rows"]) == preopen.KEEP and many["day"] == "d199"
# a session of which the source has no bar yet waits for it
late = preopen.record(None, "2027-01-05", {"a": call()}, "x")
assert preopen.grade(late, "a", bars, {}, lambda d: True) == 0 and "ok" not in late["rows"][0]

# 3. What the owner reads
study = {"outside": {"8": {"hitAll": 59.9, "left": {"n": 1171, "share": 49.8, "avg": 0.1}}, "night": {"hitAll": 49.6}}}
text = preopen.message({"amd": call("up", 2.1, "flat", 76, lo=-1.0, hi=4.0, pLo=443.5, pHi=1489.25), "nvda": call("flat", 0.1, "flat", 55, basis="base"), "pltr": call("down", None, "down", 58, basis="filing"), "ktos": call("up", 0.2, "up", 47, basis="base")},
                       {"amd": "AMD", "nvda": "NVIDIA", "pltr": "פלנטיר", "ktos": "קרטוס"}, ny(1, 4, 9, 10), study, [], scan.pct)
rows = text.split("\n")
assert "עוד 20 דקות" in rows[0] and "AMD" in rows[2] and "עלייה (76%)" in rows[2] and "בבוקר: ללא כיוון" in rows[2] and "+2.1%" in rows[2], rows
assert "סגירה צפויה בין $443.50 ל-$1,489.25" in rows[2] and "סגירה צפויה" not in rows[3], rows
assert "פלנטיר" in rows[3] and "לפני הפתיחה" not in rows[3] and "בבוקר" not in rows[3], rows
assert rows[4].startswith("בשאר המניות אין סימן") and "קרטוס 🟢 47%, NVIDIA ⚪ 55%" in rows[4], rows
assert preopen.worth(study) == (60, 50, 50) and "המשיכה באותו כיוון רק ב-50% מהימים" in rows[5] and "חלק מהתנועה כבר קרה" in preopen.message({"amd": call()}, {}, ny(1, 4, 9, 20), None, [], scan.pct)
assert "ב-60% מהימים" in rows[5] and "ב-50%" in rows[5] and "לא ייעוץ" in rows[5] and "/open off" in rows[5] and "בפועל עד עכשיו" not in text
assert "בפועל עד עכשיו: 12 מתוך 12, ובבוקר 0 מתוך 12" in preopen.message({"amd": call()}, {}, ny(1, 4, 9, 20), study, [dict(call(), d="x", s="amd", c=2.0, ok=True, amOk=False)] * 12, scan.pct)
print("1-3 ok: when, how it is judged, and what is said")

# 4. The coming Monday, scan by scan: the morning's call, the one before the open, the close, and the next morning's line
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
commands = []
scan.fetch_commands = lambda offset: [commands.pop(0)] if commands else []
scan.translate_he = lambda text: "תרגום"
scan.fetch_fundamentals = scan.fetch_sentiment = lambda x: None
scan.fetch_news = lambda *a, **k: []
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
halts = []
scan.fetch_halts = lambda: list(halts)
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
BARS = {"until": date(2026, 12, 31), "moves": {}}          # the last daily bar, and what each ticker did since Dec 31: {day: percent}
EARLY = {"AMD": 4.0, "NVDA": -3.0, "PLTR": 2.5, "AVAV": 0.1, "KTOS": -0.2, "KRMN": 1.5, "ANT": -4.0, "XTND": 6.0, "NQ=F": 0.3}
YOUNG = {"ANT": 29, "XTND": 82}
HOLIDAYS = {date(2026, 11, 26), date(2026, 12, 25), date(2027, 1, 1)}


def prices(ticker):
    ta = ticker.endswith(".TA")
    days, d = [], BARS["until"]
    while len(days) < YOUNG.get(ticker, 90):
        if d.weekday() < 5 and (ta or d not in HOLIDAYS):
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    vals, v = [], 100.0
    for i, x in enumerate(days):
        v *= 1 + (BARS["moves"].get((ticker, x.isoformat()), 0.0) if x > date(2026, 12, 31) else (2.0 if i % 2 else -1.96)) / 100
        vals.append(v)
    intra = [(datetime(x.year, x.month, x.day, 9, 30, tzinfo=NY), val * 0.99) for x, val in list(zip(days, vals))[-4:]] + [(datetime(days[-1].year, days[-1].month, days[-1].day, 15, 45, tzinfo=NY), vals[-1])]
    return [(datetime(x.year, x.month, x.day, tzinfo=IL if ta else NY), val * (100 if ta else 1)) for x, val in zip(days, vals)], "ILA" if ta else "USD", intra if not ta else [], []


asked = []


def out_prices(ticker):
    asked.append(ticker)
    last = prices(ticker)[0][-1][1]
    return [(ny(12, 31, 15, 45, 2026), last)] + ([(ny(1, 4, 8, 45), last * (1 + EARLY[ticker] / 100)), (ny(1, 4, 9, 0), last * (1 + EARLY[ticker] / 100))] if ticker in EARLY and CLOCK[0] >= ny(1, 4, 9, 5) else [])


CLOCK = [None]
scan.fetch_prices, scan.fetch_outside = prices, out_prices
public = lambda: json.loads(scan.DATA.read_text(encoding="utf-8"))
private = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
spread = [round(-3 + 6 * i / 100, 3) for i in range(101)]
rec = lambda hit: {"on": True, "of": ["AMD", "NVDA", "PLTR", "AVAV", "KTOS", "KRMN"], "fit": {"beta": [0.95, 0.5], "q": spread}, "used": 1272, "usedHit": 67.1, "usedHabit": 44.1, "hitAll": hit, "habitAll": 47.0, "over": 0.0,
                   "bins": [], "young": {"ANT": {"n": 12, "hit": 83.3, "habit": 66.7, "on": True}, "XTND": {"n": 24, "hit": 45.8, "habit": 54.2, "on": False}}}
STUDY = {"outside": {"night": rec(49.6), "8": rec(59.9)}, "dual": {}, "filings": None, "rates": {}, "resV": scan.RES_V, "trainedOn": "2027-01-04",
         "reach": {"kinds": {"day": [-1.1, 1.2, 30000], "weekend": [-1.4, 1.4, 900], "results": [-4.0, 7.0, 106]}}}
for moment in STUDY["outside"].values():
    moment.update(ends=[[0.0, -1.0, 1.0, 900], [0.2, -1.1, 1.1, 800], [1.0, -1.5, 2.0, 90]], endsResults=[-2.5, 3.0, 49])
scan.STATE.write_text(json.dumps({"seen": ["earlier"], "scanN": 0, "study": STUDY}))


def go(t, n=None):
    """A scan at t; n: its place among three (0 is a wide one)."""
    CLOCK[0] = t
    if n is not None:
        st = private()
        st["scanN"] = 3 * (st.get("scanN", 0) // 3) + n
        scan.STATE.write_text(json.dumps(st))
    sent.clear()
    asked.clear()
    scan.run(t.astimezone(timezone.utc))
    return "\n\n".join(sent)


go(datetime(2027, 1, 4, 9, 1, tzinfo=IL), 0)
mine = lambda: {c["stockId"]: c for c in public()["forecasts"] if c["horizonDays"] == 1 and c["at"].startswith("2027-01-04")}
morning_calls = {k: v["dir"] for k, v in mine().items()}
assert {"amd", "ant", "xtnd", "poli"} <= set(morning_calls) and public()["preopen"]["total"]["n"] == 0
assert "עוד 20 דקות" not in go(datetime(2027, 1, 4, 16, 5, tzinfo=IL), 1)
# a scan that is not a wide one still asks for the fresh prices, and the message goes out at once
text = go(datetime(2027, 1, 4, 16, 10, tzinfo=IL), 1)
assert {"AMD", "ANT", "NQ=F"} <= set(asked) and "עוד 20 דקות נפתח המסחר בניו יורק" in text, (asked, text[:300])
st = private()["preopen"]
late_calls = {r["s"]: r for r in st["rows"]}
assert st["day"] == "2027-01-04" and set(late_calls) == {"amd", "nvda", "pltr", "avav", "ktos", "krmn", "ant", "xtnd"}, late_calls.keys()
assert late_calls["amd"]["dir"] == "up" and late_calls["nvda"]["dir"] == "down" and late_calls["ant"]["dir"] == "down" and late_calls["ant"]["basis"] == "outside", late_calls
assert late_calls["xtnd"]["basis"] == "base" and late_calls["xtnd"]["pc"] == 6.0, "its own record with the rule is behind its habit"
# its range stands around the price of this minute, and the morning's stays with the morning's call
early_r, late_r = mine()["amd"], late_calls["amd"]
assert early_r["rw"] == "day" and early_r["lo"] < 0 < early_r["hi"] and late_r["lo"] > early_r["lo"] and late_r["hi"] > early_r["hi"] and "סגירה צפויה בין $" in text, (early_r, late_r)
assert late_calls["xtnd"]["lo"] == mine()["xtnd"]["lo"] and next(s for s in public()["stocks"] if s["id"] == "amd")["reach"]["lo"] == early_r["lo"]
assert {k: v["am"] for k, v in late_calls.items()} == {k: morning_calls[k] for k in late_calls} and "AMD" in text and "בבוקר" in text
assert {k: v["dir"] for k, v in mine().items()} == morning_calls, "the morning's calls stay as they were"
assert "דקות נפתח" not in go(datetime(2027, 1, 4, 16, 15, tzinfo=IL), 2) and len(private()["preopen"]["rows"]) == 8, "once a day"
# the session, and its settled close
BARS["until"] = date(2027, 1, 4)
BARS["moves"].update({("AMD", "2027-01-04"): 5.0, ("NVDA", "2027-01-04"): -2.0, ("PLTR", "2027-01-04"): -1.0, ("AVAV", "2027-01-04"): 0.2, ("KTOS", "2027-01-04"): 0.3, ("KRMN", "2027-01-04"): 2.0, ("ANT", "2027-01-04"): -3.0, ("XTND", "2027-01-04"): 1.0})
go(datetime(2027, 1, 4, 20, 0, tzinfo=IL), 0)
assert not any("ok" in r for r in private()["preopen"]["rows"]), "not before the close is settled"
go(datetime(2027, 1, 4, 23, 50, tzinfo=IL), 0)
done = {r["s"]: r for r in private()["preopen"]["rows"]}
assert all("ok" in r for r in done.values()) and done["amd"]["ok"] and done["nvda"]["ok"] and done["ant"]["ok"] and not done["pltr"]["ok"] and done["amd"]["c"] == 5.0, done
assert done["amd"]["left"] == 1.01, "from the first quarter of an hour to the close"
assert all(r["in"] is (r["lo"] <= r["c"] <= r["hi"]) for r in done.values()) and public()["preopen"]["total"]["inN"] == 8 and "in" in mine()["amd"]
total = public()["preopen"]["total"]
assert total["n"] == 8 and total["amN"] == 8 and len(public()["preopen"]["last"]) == 8 and public()["preopen"]["test"] == {"late": 60, "morning": 50, "left": None}, public()["preopen"]
text = go(datetime(2027, 1, 5, 9, 1, tzinfo=IL), 0)
assert f"התחזית שלפני הפתיחה בניו יורק (4.1): {total['ok']} מתוך 8 נכונות" in text and f"בתוך הטווח שנמסר אז: {total['in']} מתוך 8 סגירות" in text, text[:600]
assert "התחזית שלפני הפתיחה בניו יורק (4.1)" not in go(datetime(2027, 1, 5, 13, 1, tzinfo=IL), 0)
# switched off: no message, the calls are still made and judged
commands.append((5, "/open off"))
said = []
scan.say = lambda text: said.append(text)
go(datetime(2027, 1, 5, 15, 0, tzinfo=IL), 1)
assert "כבויה" in said[0] and private()["preopen"]["off"] is True
for k in ("AMD", "NVDA", "PLTR", "AVAV"):
    EARLY[k] = 1.0
real = out_prices
scan.fetch_outside = lambda t: [(ny(1, 4, 15, 45), prices(t)[0][-1][1]), (ny(1, 5, 9, 0), prices(t)[0][-1][1] * 1.02)]
assert "דקות נפתח" not in go(datetime(2027, 1, 5, 16, 10, tzinfo=IL), 1) and private()["preopen"]["day"] == "2027-01-05" and len(private()["preopen"]["rows"]) == 16
# with no prices of this morning nothing is called, and the next scan tries again
st = private()
st["preopen"].update(day="2027-01-04", off=False, rows=st["preopen"]["rows"][:8])
st["outside"] = {}
scan.STATE.write_text(json.dumps(st))
scan.fetch_outside = lambda t: []
go(datetime(2027, 1, 5, 16, 10, tzinfo=IL), 1)
assert private()["preopen"]["day"] == "2027-01-04" and len(private()["preopen"]["rows"]) == 8
scan.fetch_outside = lambda t: [(ny(1, 4, 15, 45), prices(t)[0][-1][1]), (ny(1, 5, 9, 15), prices(t)[0][-1][1] * 1.02)]
assert "עוד 10 דקות נפתח" in go(datetime(2027, 1, 5, 16, 20, tzinfo=IL), 1)
print("4 ok: the coming Monday, scan by scan")

# 5. A halt of trading rings once, though the source lists it in every scan
halts.append({"ticker": "AMD", "at": ny(1, 5, 11, 2), "why": "T1", "back": None})
assert "⏸️" in go(datetime(2027, 1, 5, 18, 5, tzinfo=IL), 0) and "⏸️" not in go(datetime(2027, 1, 5, 18, 10, tzinfo=IL), 1) and "⏸️" not in go(datetime(2027, 1, 5, 18, 15, tzinfo=IL), 2)
halts[0] = dict(halts[0], why="T3", back=ny(1, 5, 12, 0))
assert "▶️" in go(datetime(2027, 1, 5, 18, 20, tzinfo=IL), 0) and "▶️" not in go(datetime(2027, 1, 5, 18, 25, tzinfo=IL), 1)
assert public()["meta"]["sources"]["more"]["halts"] == {"s": "ok", "items": 1, "new": 0}
print("5 ok: a halt rings once\nALL OK")
