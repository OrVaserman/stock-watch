"""How the day will end for a stock that stands here now. Run: python tests/test_nowcast.py"""
import json
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import model  # noqa: E402
import nowcast  # noqa: E402

rng = np.random.default_rng(7)
DAYS, d = [], date(2025, 1, 2)
while d < date(2026, 12, 31):
    if d.weekday() < 5:
        DAYS.append(d.isoformat())
    d += timedelta(days=1)


def made(n, drift=0.0):
    """Sessions whose truth is known: every hour moves by itself (drift: a share of the day so far is added to what is left)."""
    bars, ses = {}, {"v": 1, "t": {}}
    for i in range(n):
        ta = i % 2 == 0
        t, c, rows, b, k, sig = f"S{i}.TA" if ta else f"S{i}", 100.0, {}, {"d": [], "o": [], "c": [], "role": "watch" if i < 8 else "peer"}, 8 if ta else 7, rng.uniform(1.2, 3.5)
        for x in DAYS:
            o = c * (1 + rng.normal(0, sig * 0.5) / 100)
            p, row = o, [None] * 9
            for j in range(k):
                p *= 1 + (rng.normal(0, sig * 0.3) + drift * (p / c - 1) * 100 / k) / 100
                row[j] = round(p, 4)
            b["d"].append(x), b["o"].append(o), b["c"].append(p)
            rows[x], c = row, p
        bars[t], ses["t"][t] = b, {"asof": "2026-12-31", "x": rows}
    return ses, bars


# 1. On days that hold nothing but chance it says what is true, and every month by the months before it alone
ses, bars = made(20)
st = nowcast.study(ses, bars)
json.dumps(st)
for m in ("ta", "us"):
    g = st[m]
    assert g["ok"] and g["okHold"] and g["days"] >= nowcast.DAYS_MIN and g["n"] > 3000, g
    assert all(abs(a - b) <= 4 for a, b, n in g["bins"] if n >= 300) and all(77 <= a <= 83 for a, n in g["hold"].values()), (g["bins"], g["hold"])
    last = max(g["right"])
    assert g["right"][0] < 70 < 84 < g["right"][last] and g["brier"][0] < g["brier"][1], g["right"]
assert len(json.dumps(st)) < 16000, "it travels with the page's data"
assert nowcast.study({}, {}) is None and nowcast.study(ses, {}) is None and nowcast.study({"t": {k: v for k, v in list(ses["t"].items())[:2]}}, bars) is None
print("1 ok: on days of chance it says what is true")

# 2. A minute of a session: surer the further it stands and the later it is, the same on both sides, and nothing left at the close
us, END = st["us"], 960
A = lambda minute, move, vol=2.0: nowcast.ahead(us, minute, move, vol, END)
assert A(640, 1.0)["up"] < A(640, 2.5)["up"] and A(640, 1.5)["up"] < A(900, 1.5)["up"] and 45 <= A(700, 0.001)["up"] <= 55
assert abs(A(800, 1.5)["up"] + A(800, -1.5)["up"] - 100) <= 0.2 and A(800, 1.5)["lo"] < 1.5 < A(800, 1.5)["hi"]
wide = lambda minute: A(minute, 1.0)["hi"] - A(minute, 1.0)["lo"]
assert wide(571) > wide(690) > wide(900) > wide(955) > 0 and A(960, 0.4) == {"up": 100.0, "lo": 0.4, "hi": 0.4} and A(960, -0.4)["up"] == 0.0
assert A(660, 1.2)["up"] <= max(A(630, 1.2)["up"], A(690, 1.2)["up"]) + 0.2, "between the two hours around it"
assert nowcast.ahead(us, 800, 1.0, 0.0, END)["up"] >= 99, "a stock that hardly moves"
ta = lambda minute: nowcast.ahead(st["ta"], minute, 1.0, 2.0, 1045)
assert ta(1025) == ta(1040) and ta(1045)["lo"] == 1.0, "the close of Tel Aviv is made in an auction at the very end"
print("2 ok: a minute of a session")

# 3. What does not hold in the past is not shown: days that turn from one kind into another halfway
half = DAYS[len(DAYS) // 2 + 60]
other, obars = made(20, drift=0.0)
for t, rec in other["t"].items():
    b = obars[t]
    for i, x in enumerate(b["d"]):
        if x > half:                                            # from there on whatever was gained by noon is given back by the close
            row = rec["x"][x]
            k = max(j for j, p in enumerate(row) if p)
            row[1:k] = [b["c"][i] * (1 + 0.03 * (1 if row[j] > b["c"][i] else -1)) for j in range(1, k)]
bad = nowcast.study(other, obars)
assert not bad["us"]["ok"] and not bad["ta"]["ok"], (bad["us"]["bins"], bad["us"]["hold"])
print("3 ok: what does not hold is not shown")

# 4. The days that go in: whole ones alone, with dividends taken out as in the daily prices
t = "S1"
one = {"t": {t: {"x": dict(list(ses["t"][t]["x"].items())[-120:])}, "S3": ses["t"]["S3"]}}
n = len(nowcast.day_rows(one, {t: bars[t]}))
day = DAYS[-5]
row = one["t"][t]["x"][day]
one["t"][t]["x"][day] = row[:4] + [None] * 5                    # the feed stopped at noon: the last price is no close
assert len(nowcast.day_rows(one, {t: bars[t]})) == n - 7
one["t"][t]["x"][day] = [p and p * 1.02 for p in row]           # a dividend paid since: the hours are as they were printed, the daily close is not
a, b = ([r for r in nowcast.day_rows(s, {t: bars[t]}) if r[2] == date.fromisoformat(day).toordinal()] for s in (one, {"t": {t: ses["t"][t]}}))
assert len(a) == len(b) == 7 and all(abs(x[6] - y[6]) < 1e-3 and abs(x[5] - y[5]) < 1e-3 for x, y in zip(a, b))
ord_ = date.fromisoformat(day).toordinal()                       # the day it reacted to its company's results is left out, its own alone
rows = nowcast.day_rows({"t": {k: ses["t"][k] for k in ("S1", "S3")}}, bars, {"S1": {ord_}})
assert {r[3] for r in rows if r[2] == ord_} == {"S3"} and {r[3] for r in rows if r[2] != ord_} == {"S1", "S3"}
# a far move is a group of its own; where there are too few of them, they go by the next smaller one and not by the whole hour
slot, x, u = (np.array(v) for v in zip(*[(1, z, 0.01 * z * k) for z in (0.1, 0.4, 0.9, 1.5, 2.5) for k in range(40 if z == 2.5 else 80)]))
got = nowcast._curves(slot, x, u, np.ones(len(x), bool))[1]
assert len(got) == len(nowcast.SIZES) + 1 == 5 and (got[4] == got[3]).all() and got[3][-1] == np.max(u[x == 1.5]) and not (got[3] == got[2]).all()
print("4 ok: the days that go in")

# 5. The page makes the same sum by itself, from the live price
node, page = shutil.which("node"), (Path(__file__).resolve().parent.parent / "docs" / "index.html").read_text(encoding="utf-8")
body = page[page.index("function aheadNow("):page.index("function exMin(")]
ask = [(m, int(rng.integers(560, st[m]["end"] + 3)), round(float(rng.normal(0, 2.5)), 2), round(float(rng.uniform(0.1, 6)), 3)) for m in ("ta", "us") for _ in range(400)]
ask += [("us", 960, 0.0, 2.0), ("ta", 1045, -1.0, 2.0), ("us", 570, 0.0, 1.0), ("us", 700, 30.0, 1.0)]
if node:
    js = f"{body}\nvar S={json.dumps(st)};console.log(JSON.stringify({json.dumps(ask)}.map(function(a){{return aheadNow(S[a[0]],a[1],a[2],a[3])}})))"
    got = json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout)
    for (m, minute, move, vol), g in zip(ask, got):
        want = nowcast.ahead(st[m], minute, move, vol, st[m]["end"])
        assert abs(g["up"] - want["up"]) < 0.06 and abs(g["lo"] - want["lo"]) < 0.02 and abs(g["hi"] - want["hi"]) < 0.02, (m, minute, move, vol, g, want)
    print("5 ok: the page and the scanner say the same")

# 6. Scan by scan: said at the summaries while a market is open, of the price there is, and judged by the close
import tempfile  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

import scan  # noqa: E402

IL, NY = ZoneInfo("Asia/Jerusalem"), ZoneInfo("America/New_York")
il = lambda d, h, m=2: datetime(2027, 1, d, h, m, tzinfo=IL)
assert scan.whole_session(".TA", il(4, 12)) == ("ta", 722, 1045) and scan.whole_session(".TA", il(8, 12)) is None and scan.whole_session(".TA", il(4, 9)) is None
assert scan.whole_session("", il(4, 17)) == ("us", 602, 960) and scan.whole_session("", il(4, 16)) is None and scan.whole_session("", il(18, 18)) is None and scan.whole_session("", datetime(2026, 12, 24, 18, 0, tzinfo=IL)) is None
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = scan.fetch_halts = lambda *a: []
scan.translate_he = lambda text: "תרגום"
scan.fetch_fundamentals = scan.fetch_sentiment = lambda x: None
scan.fetch_news = scan.fetch_bing = scan.fetch_yahoo = scan.fetch_outside = scan.fetch_maya = lambda *a, **k: []
scan.sec_ciks = lambda: {}
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
NOWT = {"t": il(4, 9), "ta": 0.0, "us": 0.0}


def prices(ticker):
    """Quiet days of 2% up and down, and today's so far."""
    ta = ticker.endswith(".TA")
    zone, unit, out, v, d = IL if ta else NY, 100 if ta else 1, [], 100.0, date(2026, 9, 1)
    while d < date(2027, 1, 4):
        if d.weekday() < 5 and (ta or d not in (date(2027, 1, 1), date(2026, 12, 25), date(2026, 11, 26), date(2026, 9, 7))):
            v *= 1.02 if len(out) % 2 else 1 / 1.0196
            out.append((datetime(d.year, d.month, d.day, tzinfo=zone), v * unit))
        d += timedelta(days=1)
    day = NOWT["t"].astimezone(zone)
    opened = day.hour * 60 + day.minute >= (600 if ta else 570)
    intraday = []
    if opened:
        p = v * (1 + NOWT["ta" if ta else "us"] / 100) * unit
        out.append((datetime(2027, 1, 4, tzinfo=zone), p))
        t = min(NOWT["t"] - timedelta(minutes=17 if ta else 2), datetime(2027, 1, 4, 17, 20, tzinfo=IL) if ta else datetime(2027, 1, 4, 15, 55, tzinfo=NY))
        intraday = [(t, p)]
    return out, "ILA" if ta else "USD", intraday, [], {}


scan.fetch_prices = prices
reach = {"kinds": {"day": [-1.2, 1.2, 900], "weekend": [-1.4, 1.4, 90], "results": [-4.0, 6.0, 90]}, "week": {"ends": [-2.7, 3.1, 900], "endsResults": None, "in": 80.0, "n": 900}, "in": 80.0, "n": 900, "from": "2025-01-02", "by": {}, "kindIn": {}}
STUDY = {"reach": reach, "now": st, "dual": {}, "filings": None, "rates": {}, "ranges": {}, "outside": {}, "resV": scan.RES_V, "trainedOn": "2027-01-04"}
scan.STATE.write_text(json.dumps({"seen": ["earlier"], "study": STUDY}))


def go(t, ta=None, us=None):
    NOWT.update(t=t, **({"ta": ta} if ta is not None else {}), **({"us": us} if us is not None else {}))
    sent.clear()
    scan.run(t.astimezone(timezone.utc))
    d = json.loads(scan.DATA.read_text(encoding="utf-8"))
    return d, "\n\n".join(sent), {s["id"]: s for s in d["stocks"]}


d, text, by = go(il(4, 9))
assert "⏱" not in text and not any(s.get("rest") for s in by.values()), "nothing is open yet"
d, text, by = go(il(4, 13), ta=1.5)
r = by["poli"]["rest"]
want = nowcast.ahead(st["ta"], 12 * 60 + 45, by["poli"]["changePct"], by["poli"]["reach"]["v"], 1045)
assert r["up"] == want["up"] > 75 and r["lo"] < 1.5 < r["hi"] and r["d"] == "2027-01-04" and not by["amd"].get("rest"), r
# while it trades a stock's line tells how its day is likely to end, and not the morning's call; the block adds the two prices alone
row = lambda name: next(l for l in text.split("\n") if f"<b>{name}</b>" in l and "%" in l)
assert "🟢 <b>בנק הפועלים</b>" in row("בנק הפועלים"), row("בנק הפועלים")
assert "היום · סיכוי של" in row("בנק הפועלים") and row("בנק הפועלים").endswith("לסיים בעלייה") and "צפויה" not in row("בנק הפועלים") and "ללא כיוון" not in row("בנק הפועלים"), row("בנק הפועלים")
assert "לסיים" not in row("AMD") and re.search(r"\(\d+%\)$", row("AMD")), "its market is not open yet: the morning's call"
assert nowcast.NOTE in text and "לשאר, התחזית היא לפי ההרגל" in text
assert text.count("⏱") == 1 and "⏱ <b>היכן צפויה הסגירה מכאן</b>" in text and "• <b>בנק הפועלים</b>: בין" in text.split("⏱")[1] and "Palantir</b>" not in text.split("⏱")[1], text
assert d["endingLive"] == {"n": 0, "ok": 0, "inN": 0, "in": 0, "said": None} and d["study"]["now"]["us"]["ok"]
d, text, by = go(il(4, 17), ta=-0.9, us=0.1)
block = text.split("⏱")[1]
assert "🔴 <b>בנק הפועלים</b>" in row("בנק הפועלים") and "לסיים בירידה" in row("בנק הפועלים") and "לסיים" in row("Palantir")
assert "בנק הפועלים" in block and "Palantir" in block and by["poli"]["rest"]["up"] < 20 and 40 < by["pltr"]["rest"]["up"] < 62, block
assert not go(il(4, 17, 30), ta=-0.9)[2]["poli"].get("rest"), "the day is over there, though the price is of 17:13"
d, text, by = go(il(4, 18, 30), ta=-0.9)
assert not by["poli"].get("rest")
book = json.loads(scan.STATE.read_text(encoding="utf-8"))["ending"]["rows"]
mine = [x for x in book if x["s"] == "poli"]
assert [(x["t"], x.get("ok"), x["c"]) for x in mine] == [(13, False, -0.9), (17, True, -0.9)] and not any("c" in x for x in book if x["s"] == "pltr"), mine
assert "מכאן ועד הסגירה" not in text
d, text, by = go(il(4, 22), us=-9.0)
sharp = next(t for t in text.split("\n\n") if "⚡" in t and "Palantir" in t)
assert "⏱ מכאן ועד הסגירה: סיכוי של יותר מ-95% לסיים בירידה, במחיר שבין $" in sharp, sharp
assert "בנק הפועלים" not in text.split("⏱")[1] and by["pltr"]["rest"]["up"] < 10 and d["endingLive"]["n"] == sum("ok" in x for x in book) > 5, text.split("⏱")[1]
d, text, by = go(il(4, 23, 55))
done = [x for x in json.loads(scan.STATE.read_text(encoding="utf-8"))["ending"]["rows"] if x["s"] == "pltr"]
assert [x["t"] for x in done] == [17, 22] and done[1]["ok"] and done[1]["c"] == -9.0 and "⏱" not in text, done
# a market in which the past did not bear it out is left alone
NOWT.update(t=il(4, 22, 40), us=2.0)
sure = {"priceAt": scan.iso(il(4, 22, 38)), "barDate": "2027-01-04", "changePct": 2.0, "reach": {"d": "2027-01-04", "v": 2.0, "ref": 100.0}}
assert scan.rest_of_day(sure, "", il(4, 22, 40), STUDY)["up"] > 90 and scan.rest_of_day(sure, "", il(4, 22, 40), dict(STUDY, now=dict(st, us=dict(st["us"], ok=False)))) is None
for spoil in ({"priceAt": scan.iso(il(4, 20))}, {"barDate": "2027-01-01"}, {"reach": {"d": "2027-01-05", "v": 2.0, "ref": 100.0}}, {"reach": None}, {"changePct": None},
              {"reach": {"d": "2027-01-04", "ref": 100.0}}, {"reach": dict(sure["reach"], why="results")}):       # too young; a day of results
    assert scan.rest_of_day(dict(sure, **spoil), "", il(4, 22, 40), STUDY) is None, spoil
# the chance borne out and the two prices not: the chance alone is told, kept and judged
half = scan.rest_of_day(sure, "", il(4, 22, 40), dict(STUDY, now=dict(st, us=dict(st["us"], okHold=False))))
assert set(half) == {"up", "at", "d"} and half["up"] > 90, half
assert scan.ending_block([{"name": "א", "focus": True, "currency": "USD", "changePct": 2.0, "rest": half}], True) == "", "no two prices, and the chance was told"
text = scan.ending_block([{"name": "א", "focus": True, "currency": "USD", "changePct": 2.0, "rest": half}])
assert "לסיים בעלייה" in text and "סגירה צפויה" not in text and "במחיר שבין" not in nowcast.line(half, None) and nowcast.line(half, None).endswith("לסיים בעלייה."), text
book = nowcast.record(None, [{"d": "2027-01-04", "s": "a", "t": 22, "mv": 2.0, "up": half["up"]}])
nowcast.grade(book, "a", [(il(1, 0), 100.0), (il(4, 0), 101.0)], lambda d: True)
assert book["rows"][0]["ok"] and "in" not in book["rows"][0] and nowcast.score(book) == {"n": 1, "ok": 1, "inN": 0, "in": 0, "said": half["up"]}
assert scan.rest_of_day(sure, "", il(4, 22, 40), None) is None and scan.rest_of_day({}, "", il(4, 22, 40), STUDY) is None
# beside today's move a call says which day it is for: this morning's, where nothing can be said of the rest of the day, or the next session's
bare = dict(sure, id="a", name="א", currency="USD", forecast={"dir": "down", "confidence": 46, "basis": "base"}, barDate="2027-01-04")
of = lambda when, **k: next(l for l in scan.digest([dict(bare, **k)], [], when).split("\n") if "<b>א</b>" in l)
assert of(il(4, 22, 1)).endswith("היום · בבוקר: צפויה לרדת (46%)") and of(il(4, 23, 30), reach={"d": "2027-01-05"}).endswith("היום · ליום המסחר הבא: צפויה לרדת (46%)")
assert of(il(4, 22, 1), rest=half).endswith("לסיים בעלייה") and of(il(5, 9, 1), reach={"d": "2027-01-05"}).endswith("+2.0%\u200e · צפויה לרדת (46%)"), of(il(5, 9, 1), reach={"d": "2027-01-05"})
real_ask, real_ready = scan.ask_model, scan.llm_ready
given = []
scan.llm_ready = lambda: True
scan.ask_model = lambda kind, system, user, **k: given.append(json.loads(user)) or {"top": "יום רגוע.", "lines": [{"stock": "א", "text": "עלתה."}]}
one = dict(sure, id="a", name="א", focus=True, currency="USD", forecast={"dir": "down", "confidence": 46, "basis": "base"}, rest=half)
text = scan.digest([one], [], il(4, 22, 1))
assert nowcast.NOTE not in text and given[0]["stocks"][0]["chance_now"] == nowcast.words(half["up"]) and "forecast" not in given[0]["stocks"][0] and "לסיים בעלייה" in scan.ending_block([one], nowcast.NOTE in text)
scan.ask_model, scan.llm_ready = real_ask, real_ready
print("6 ok: said while it is open, judged by the close")
print("ALL OK")
