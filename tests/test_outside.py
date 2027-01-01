"""Prices outside regular hours in New York: shown, alerted once, and kept out of everything else. Run: python tests/test_outside.py"""
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import outside  # noqa: E402
import scan  # noqa: E402

NY = ZoneInfo("America/New_York")
at = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=NY)

# 1. Which part of the day, and the last price since the close
assert [outside.phase(at(22, h, m)) for h, m in ((3, 59), (4, 0), (9, 29), (9, 30), (15, 59), (16, 0), (19, 59), (20, 0))] == \
    ["", "pre", "pre", "day", "day", "post", "post", ""] and outside.phase(at(26, 12)) == ""
# the exchange's own calendar for 2025 to 2027, as published
closed = lambda y: sorted(d.isoformat()[5:] for d in outside.calendar(y)[0])
assert closed(2025) == ["01-01", "01-20", "02-17", "04-18", "05-26", "06-19", "07-04", "09-01", "11-27", "12-25"]
assert closed(2026) == ["01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"]
assert closed(2027) == ["01-01", "01-18", "02-15", "03-26", "05-31", "06-18", "07-05", "09-06", "11-25", "12-24"]
short = lambda y: sorted(d.isoformat()[5:] for d in outside.calendar(y)[1])
assert short(2025) == ["07-03", "11-28", "12-24"] and short(2026) == ["11-27", "12-24"] and short(2027) == ["11-26"]
assert [outside.phase(at(24, h)) for h in (8, 12, 13, 16, 17)] == ["pre", "day", "post", "post", ""] and not outside.phase(at(25, 12))
# ... and what is measured by its close: when a call is judged, which session reacts to a filing, and what the summary says
assert [outside.close_hour(at(d, 0).date()) for d in (23, 24, 28)] == [16, 13, 16]
assert scan._close_time(at(24, 0), "") == at(24, 13) and scan._settled_time(at(24, 0), "") == at(24, 13, 35) and scan._close_time(at(23, 0), "") == at(23, 16)
sessions = [at(d, 0).toordinal() for d in (23, 24, 28)]
assert [scan.fmodel.reacting_session(sessions, at(d, h).isoformat()) for d, h in ((23, 15), (23, 16), (24, 12), (24, 14), (25, 9))] == [0, 1, 1, 2, 2]
note = lambda d, h: "".join(scan.trading_note(datetime(2026, 12, d, h, tzinfo=scan.IL)))
assert note(23, 9) == note(28, 22) == "" and "ייסגר היום מוקדם, ב-20:00" in note(24, 9) and "נסגר היום מוקדם, ב-20:00" in note(24, 22)
assert "בניו יורק אין מסחר היום" in note(25, 9) and "היום אין מסחר" in note(26, 13) and "היום אין מסחר" in note(27, 22)
sunday = scan.digest([{"id": "a", "name": "אלפא", "changePct": -4.2, "barDate": "2026-12-24"}], [], datetime(2026, 12, 27, 9, tzinfo=scan.IL))
assert "היום אין מסחר" in sunday and "עוד לא נפתחו" not in sunday, sunday
week = [(at(21, 15, 45), 100.0), (at(21, 16), 101.0), (at(21, 19, 45), 103.0), (at(22, 4), 104.0), (at(22, 8), 105.0), (at(22, 8, 15), 95.0)]
got = outside.latest(week, "2026-12-21", 100.0, at(22, 8, 5))
assert (got["k"], got["p"], got["pc"], got["held"], got["t"]) == ("pre", 105.0, 5.0, 4.0, at(22, 8, 5)), got
assert outside.latest(week, "2026-12-21", 100.0, at(22, 8, 20))["held"] == 0, "one trade the other way is not a move"
got = outside.latest(week, "2026-12-21", 100.0, at(22, 2))
assert (got["k"], got["pc"], got["held"], got["t"]) == ("post", 3.0, 1.0, at(21, 20)), got
assert outside.latest(week[:1], "2026-12-21", 100.0, at(21, 17)) is None and outside.latest([], "2026-12-21", 100.0, at(21, 17)) is None
assert outside.latest([(at(21, 17), 300.0)], "2026-12-21", 100.0, at(21, 18)) is None, "a bad print"
assert outside.last_regular(week, "2026-12-21") == 100.0 and outside.last_regular(week, "2026-12-22") is None
word = scan.notify.outside_word
assert word(None, -6.1, 6.0) == "new" and word(None, -5.6, 6.0) == "" and word(None, 2.4, 0.5) == "" and word(None, 2.6, None) == "new"
assert word(-6.1, -9.0, 6.0) == "" and word(-6.1, -12.2, 6.0) == "more" and word(-6.1, 6.1, 6.0) == "turned" and word(None, 8.1, 20.0) == "new"
# the day a price belongs to, the graded moment it is, and the index future since the close
assert [outside.last_session(t) for t in (at(22, 2), at(22, 12), at(22, 16, 5), at(24, 13, 5), at(25, 12), at(27, 22), at(28, 8))] == \
    ["2026-12-21", "2026-12-21", "2026-12-22", "2026-12-24", "2026-12-24", "2026-12-24", "2026-12-24"]
assert [outside.moment(at(22, h, 15)) for h in (2, 4, 5, 6, 8, 9, 12, 17)] == ["night", "night", "night", "5", "7", "8", "", "night"]
fut = [(at(21, 15, 30), 99.0), (at(21, 15, 45), 100.0), (at(21, 16), 100.5), (at(22, 1, 45), 98.0)]
assert outside.since_close(fut, "2026-12-21", at(22, 2))[0] == -2.0 and outside.since_close(fut, "2026-12-21", at(21, 16, 10))[0] == 0.5
assert outside.since_close([], "2026-12-21", at(22, 2)) is None and outside.since_close(fut[2:], "2026-12-21", at(22, 2)) is None
print("1 ok: phases, the last price, and what is worth a word")

tmp = Path(tempfile.mkdtemp())
watch = json.loads(Path(scan.WATCH).read_text(encoding="utf-8"))
scan.WATCH = tmp / "watchlist.json"
scan.WATCH.write_text(json.dumps(watch, ensure_ascii=False), encoding="utf-8")
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "תרגום"
scan.fetch_fundamentals = lambda ticker: None
scan.fetch_news = lambda *a, **k: []
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = lambda: []
scan.reddit_posts = lambda terms: None
scan.fetch_sentiment = lambda sym: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None

LAST = {"d": date(2026, 12, 21), "today": 0.0}      # the last daily bar, and its change
OUT = {}                                            # ticker -> [(time, percent from 100)] outside regular hours
asked = []


def prices(ticker):
    """Quiet days of about 1% up and down, then the last bar."""
    days, d = [], LAST["d"]
    while len(days) < 70:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    vals = [101.0 if i % 2 else 100.0 for i in range(len(days) - 1)]
    vals[-1] = 100.0
    ta = ticker.endswith(".TA")
    tz = ZoneInfo("Asia/Jerusalem") if ta else NY
    move = LAST["today"] if not ta and ticker in OUT else 0.1
    vals.append(vals[-1] * (1 + move / 100))
    return [(datetime(x.year, x.month, x.day, tzinfo=tz), v * (100 if ta else 1)) for x, v in zip(days, vals)], "ILA" if ta else "USD", [], []


def out_prices(ticker):
    asked.append(ticker)
    return [(at(21, 15, 45), 100.0)] + [(t, 100.0 * (1 + p / 100)) for t, p in OUT.get(ticker, [])]


scan.fetch_prices, scan.fetch_outside = prices, out_prices
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
public = lambda: json.loads(scan.DATA.read_text(encoding="utf-8"))
stock = lambda sid: next(s for s in public()["stocks"] if s["id"] == sid)
us = [s for s in watch["stocks"] if s.get("status") == "traded" and s.get("ticker") and "." not in s["ticker"]]


def fresh(**more):
    scan.STATE.write_text(json.dumps(dict({"seen": ["earlier"], "scanN": 0}, **more)))
    scan.DATA.unlink(missing_ok=True)
    sent.clear()
    asked.clear()


def wide(t):
    """One wide scan: the third of three has every source in it."""
    st = state()
    st["scanN"] = 3 * (st.get("scanN", 0) // 3)
    scan.STATE.write_text(json.dumps(st))
    scan.run(t)


bolts = lambda: [b for t in sent for b in t.split("\n\n") if "⚡" in b]
# the close of Dec 21 is 100 for everyone ("today" 0): AMD is down 5.6% before the open, Nvidia 2%, the market 1%
OUT.update({"AMD": [(at(21, 19, 45), -1.1), (at(22, 7, 15), -5.3), (at(22, 7, 30), -5.6)], "NVDA": [(at(22, 7, 15), -2.0), (at(22, 7, 30), -2.0)],
            "SPY": [(at(22, 7, 15), -1.0), (at(22, 7, 30), -1.0)], "KTOS": [(at(22, 7, 15), 0.1), (at(22, 7, 30), -9.0)]})
early = datetime(2026, 12, 22, 12, 40, tzinfo=timezone.utc)          # 07:40 in New York, 14:40 in Israel

# 2. One alert, with what the sector and the market did; the regular numbers do not move
fresh()
wide(early)
assert len(bolts()) == 1, sent
b = bolts()[0]
assert "AMD" in b and "לפני הפתיחה בניו יורק" in b and "-5.6%" in b and "NVIDIA" in b and "S&amp;P 500" in b and "דליל" in b and "עוד לא נמצאה סיבה" in b, b
assert "חריגה" not in b and "יום מסחר רגיל שלם" in b, b
a = stock("amd")
assert a["outside"]["k"] == "pre" and a["outside"]["pc"] == -5.6 and a["price"] == 100.0 and a["changePct"] == 0.0 and "intraday" not in a, a
assert stock("ktos")["outside"]["pc"] == -9.0, "one odd trade is shown, and not alerted"
assert not state()["unexplained"] and "amd" not in state()["sharp"] and set(asked) - {"SPY", "NQ=F"} == {s["ticker"] for s in us}, asked
assert all("outside" not in s for s in public()["stocks"] if s["id"] in ("poli", "eslt", "elal"))
print("2 ok: one alert before the open, apart from the regular prices")

# 3. Not again while it stays there; again once it grew by another sharp step; at most twice
sent.clear()
wide(early + timedelta(minutes=15))
scan.run(early + timedelta(minutes=20))                              # not a wide scan: nothing is asked, the price stays on the site
assert not bolts() and stock("amd")["outside"]["pc"] == -5.6
OUT["AMD"] += [(at(22, 8, 15), -9.0), (at(22, 8, 30), -9.2)]
wide(datetime(2026, 12, 22, 13, 40, tzinfo=timezone.utc))
assert len(bolts()) == 1 and "התחזקה" in bolts()[0] and "קודם דווח על \u200e-5.6%" in bolts()[0] and "דליל" not in bolts()[0], sent
sent.clear()
OUT["AMD"] += [(at(22, 8, 45), -14.0), (at(22, 9, 0), -14.0)]
wide(datetime(2026, 12, 22, 14, 10, tzinfo=timezone.utc))
assert not bolts()
print("3 ok: no repeats")

# 4. The session opens on the same move: no second alert, and the search for its reason starts. It turns: that is news.
fresh()
del OUT["AMD"][3:]
wide(early)
sent.clear()
LAST.update(d=date(2026, 12, 22), today=-5.8)
day = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
asked.clear()
wide(day)
moved = [b for b in bolts() if "AMD" in b.split("\n")[0]]
assert not moved and "outside" not in stock("amd") and not asked and stock("amd")["changePct"] == -5.8, (moved, asked)
assert [u["id"] for u in state()["unexplained"] if u["stockId"] == "amd"] == ["amd-2026-12-22"], state()["unexplained"]
LAST["today"] = 4.0
sent.clear()
wide(day + timedelta(hours=2))
moved = [b for b in bolts() if "AMD" in b.split("\n")[0]]
assert len(moved) == 1 and "התהפכה" in moved[0] and "דווח על" in moved[0], sent
print("4 ok: the open does not repeat it")

# 5. The evening: after the close, held through the quiet hours, asked once more when the evening is over and then left alone
fresh(quiet="00:00-07:00")
LAST["today"] = 0.0
OUT.clear()
OUT.update({"NVDA": [(at(22, 16, 30), 6.0), (at(22, 16, 45), 6.4)]})
night = datetime(2026, 12, 22, 22, 15, tzinfo=timezone.utc)           # 00:15 in Israel
wide(night)
assert not sent and len(state()["held"]) == 1 and "אחרי הנעילה בניו יורק" in state()["held"][0]["text"], (sent, state()["held"])
wide(datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc))               # 21:00 in New York
asked.clear()
wide(datetime(2026, 12, 23, 3, 0, tzinfo=timezone.utc))
assert set(asked) <= {"NQ=F"} and stock("nvda")["outside"]["k"] == "post" and stock("nvda")["outside"]["pc"] == 6.4, asked
wide(datetime(2026, 12, 23, 5, 5, tzinfo=timezone.utc))               # 07:05 in Israel: one message
assert len(sent) == 1 and sent[0].count("⚡") == 1 and "אחרי הנעילה" in sent[0], sent
sent.clear()
scan.run(datetime(2026, 12, 23, 7, 1, tzinfo=timezone.utc))           # 09:01: the summary
line = next(x for x in sent[0].split("\n") if "NVIDIA" in x)
assert "אחרי הנעילה" in line and "+6.4%" in line and not bolts(), sent
print("5 ok: the evening, the quiet hours and the morning summary")

# 6. The summary writer gets it under its own name, and a source that fails changes nothing
seen = {}
scan.llm_ready = lambda: True
scan.ask_model = lambda models, system, user, **k: seen.update(system=system, user=user) or None
scan.digest([dict(stock("nvda"), barDate="2026-12-22"), dict(stock("amd"), barDate="2026-12-22")], [], datetime(2026, 12, 23, 7, 1, tzinfo=timezone.utc))
facts = {f["id"]: f for f in json.loads(seen["user"])["stocks"]}
assert facts["nvda"]["after_close_pct"] == 6.4 and "after_close_pct" not in facts["amd"] and "after_close_pct" in seen["system"], facts
scan.llm_ready, scan.ask_model = lambda: False, lambda *a, **k: None


def broken(ticker):
    raise RuntimeError("feed down")


scan.fetch_outside = broken
fresh()
wide(datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc))
assert all("outside" not in s for s in public()["stocks"]) and not bolts() and stock("nvda")["price"] == 100.0
print("6 ok: the summary, and a feed that is down")

# 7. The daily call of 09:00: from the evening's move and the index futures, where the nightly grading has it ahead
q = [round(float(v), 4) for v in scan.fmodel.np.quantile(scan.fmodel.np.random.default_rng(2).normal(0, 0.8, 4000), scan.fmodel.np.linspace(0, 1, 101))]
REC = {"on": True, "fit": {"beta": [0.8, 0.3], "q": q}, "over": 3.0, "used": 830, "usedHit": 53.6, "usedHabit": 44.3}
scan.fetch_outside = out_prices
LAST.update(d=date(2026, 12, 22), today=0.0)
OUT.clear()
OUT.update({"NVDA": [(at(22, 16, 30), -4.0), (at(22, 19, 45), -4.2)]})


def book(ticker):                       # the index future: 100 at the close of Dec 22, then down one percent
    asked.append(ticker)
    if ticker == "NQ=F":
        return [(at(22, 15, 45), 100.0), (at(23, 1, 30), 99.0)]
    return [(t, p) for t, p in out_prices(ticker)]


scan.fetch_outside = book
nine = datetime(2026, 12, 23, 7, 1, tzinfo=timezone.utc)              # 09:01 in Israel, 02:01 in New York
fresh(study={"outside": {"night": REC, "7": dict(REC, usedHit=64.0)}, "dual": {}, "trainedOn": "2026-12-23"})
scan.OUT_LIVE = False
wide(nine)                                                            # switched off: the price is shown, the habit makes the call
assert stock("nvda")["outside"]["pc"] == -4.2 and all(s["forecast"]["basis"] == "base" for s in public()["stocks"] if "forecast" in s)
assert state()["future"]["pc"] == -1.0 == round((state()["future"]["p"] / state()["future"]["p0"] - 1) * 100, 3), "the future is followed already, with its two prices, to be compared with the history"
scan.OUT_LIVE = True
fresh(study={"outside": {"night": REC, "7": dict(REC, usedHit=64.0)}, "dual": {}, "trainedOn": "2026-12-23"})
wide(nine)
f = stock("nvda")["forecast"]
assert f["basis"] == "outside" and f["dir"] == "down" and f["confidence"] <= 85 and "אחרי הנעילה" in f["reason"] and "-4.2%" in f["reason"] and "830" in f["reason"], f
assert "הנאסד״ק" in f["reason"] and "-1.0%" in f["reason"] and state()["future"]["pc"] == -1.0 and state()["future"]["after"] == "2026-12-22"
rec = [c for c in public()["forecasts"] if c["stockId"] == "nvda" and c["horizonDays"] == 1]
assert len(rec) == 1 and rec[0]["basis"] == "outside" and rec[0]["without"] in ("up", "down", "flat") and "לפי המסחר מחוץ לשעות" in sent[0], (rec, sent[:1])
assert stock("amd")["forecast"]["basis"] == "base", "no evening trade of its own: the rule was never graded on the futures alone"
assert stock("poli")["forecast"]["basis"] == "base"
# before the open the shown forecast moves on with the price; the recorded one stays
OUT["NVDA"] += [(at(23, 8, 0), 3.4), (at(23, 8, 15), 3.5)]
wide(datetime(2026, 12, 23, 13, 20, tzinfo=timezone.utc))
f = stock("nvda")["forecast"]
assert f["dir"] == "up" and "לפני הפתיחה" in f["reason"] and "64%" in f["reason"], f
rec = [c for c in public()["forecasts"] if c["stockId"] == "nvda" and c["horizonDays"] == 1]
assert len(rec) == 1 and rec[0]["dir"] == "down"
# through the session it stands; after the settled close the evening speaks again
shown = f["at"]
LAST.update(d=date(2026, 12, 23), today=2.0)
wide(datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc))
assert stock("nvda")["forecast"]["at"] == shown and "outside" not in stock("nvda")
wide(datetime(2026, 12, 23, 21, 50, tzinfo=timezone.utc))             # 16:50 in New York
assert stock("nvda")["forecast"]["at"] > shown, stock("nvda")["forecast"]
# without a grade that holds, or with neither price, the habit speaks
fresh(study={"outside": {"night": dict(REC, on=False)}, "dual": {}, "trainedOn": "2026-12-23"})
LAST.update(d=date(2026, 12, 22), today=0.0)
wide(nine)
assert all(s["forecast"]["basis"] == "base" for s in public()["stocks"] if "forecast" in s)
calm = [(nine, 100.0 + i % 2) for i in range(70)]
one = {"k": "post", "p": 95.0, "pc": -5.0}
assert scan.early_call({"night": REC}, nine, calm, one, -1.0)["call"] == "down"
assert scan.early_call({"night": REC}, nine, calm, {}, -1.0) is None and scan.early_call({"night": REC}, nine, calm, one, None) is None
graded = {"night": dict(REC, of=["NVDA"])}
assert scan.early_call(graded, nine, calm, one, -1.0, "ANT") is None, "a young stock that was not graded at all"
assert scan.early_call(graded, nine, calm, one, -1.0, "NVDA")["call"] == "down"
month_old = {"night": dict(REC, of=["NVDA"], young={"ANT": {"n": 5, "hit": 80.0, "habit": 60.0, "on": True}, "XTND": {"n": 24, "hit": 45.8, "habit": 54.2, "on": False}})}
got = scan.early_call(month_old, nine, calm[-29:], one, -1.0, "ANT")
assert got["call"] == "down" and got["young"] == 29 and "נסחרת רק 29 ימים" in scan.early_words(got) and "נסחרת רק" not in scan.early_words(scan.early_call(month_old, nine, calm, one, -1.0, "NVDA"))
assert scan.early_call(month_old, nine, calm[-15:], one, -1.0, "ANT") is None, "three weeks are not yet a usual day"
assert scan.early_call(month_old, nine, calm, one, -1.0, "XTND") is None, "its own calls fell behind its habit"
line = scan.early_lines({"outside": {"night": REC}}, {"outN": 4, "outHit": 3, "outWithout": 1})[0]
assert "53.6% מול 44.3%" in line and "3 מתוך 4 פגעו, בלי הכלל היו 1" in line and "לא בשימוש" in scan.early_lines({"outside": {"night": dict(REC, on=False)}})[0]
print("7 ok: the daily call, the update before the open, and the session")

# 8. On a holiday in New York no call is recorded for its stocks: the next day's is about the same session.
at_nine = lambda d: datetime(2026, 12, d, 7, 1, tzinfo=timezone.utc)
assert outside.closed_today(at_nine(25)) and not any(outside.closed_today(at_nine(d)) for d in (23, 24, 26, 27, 28))
scan.OUT_LIVE = False
LAST.update(d=date(2026, 12, 24), today=0.0)
calls = lambda day: {c["stockId"] for c in public()["forecasts"] if c["horizonDays"] == 1 and c["at"].startswith(f"2026-12-{day}")}
for day in (24, 25, 28):
    fresh()
    scan.run(at_nine(day))
    assert "poli" in calls(day) and ("nvda" in calls(day)) == (day != 25), (day, calls(day))
print("8 ok: a holiday in New York")

# 9. The markets in one line of every summary.
BENCH = {"^TA125.TA": {"2026-12-22": 100.0, "2026-12-23": 100.4}, "^GSPC": {"2026-12-21": 100.0, "2026-12-22": 99.7}}
FUT = {"after": "2026-12-22", "pc": 0.12, "t": "2026-12-23T10:50:00Z"}
one = scan.market_line(BENCH, FUT, datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc))[0].replace("\u200e", "")          # 13:00 in Israel
assert one == "📊 ת״א-125 +0.4% היום | S&amp;P 500 -0.3% ביום המסחר האחרון | החוזים העתידיים על הנאסד״ק +0.1% מאז הנעילה בניו יורק", one
nine_ = scan.market_line({k: {d: v for d, v in s.items() if d < "2026-12-23"} | {"2026-12-20": 100.0} for k, s in BENCH.items()}, FUT, datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc))[0]
assert nine_.count("ביום המסחר האחרון") == 1 and "היום |" not in nine_ and "ת״א-125" in nine_ and "S&amp;P 500" in nine_, nine_       # said once for both
assert "נאסד״ק" not in scan.market_line(BENCH, FUT, datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc))[0], "New York is open: the index speaks for itself"
assert "נאסד״ק" not in scan.market_line(BENCH, dict(FUT, t="2026-12-23T04:00:00Z"), datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc))[0]    # hours old
assert scan.market_line({}, {}, nine) == [] and scan.digest([], [], nine, ["📊 x"]).split("\n")[1] == "📊 x"
print("9 ok: the markets in one line")
print("ALL OK")
