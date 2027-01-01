"""A stock listed in Tel Aviv and in New York: the live forecast. Run: python tests/test_newyork.py"""
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import model  # noqa: E402
import paper  # noqa: E402
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "תרגום: " + text
scan.fetch_fundamentals = scan.fetch_sentiment = lambda x: None
scan.fetch_news = lambda *a, **k: []
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = lambda: []
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: None
IL, NY = ZoneInfo("Asia/Jerusalem"), ZoneInfo("America/New_York")
HOME_LAST, AWAY_LAST = {"d": date(2026, 12, 14)}, {"d": date(2026, 12, 14)}
JUMP = {"pct": 0.0}          # how far New York ended from the last Tel Aviv close


def weekdays(last, n=62):
    out, d = [], last
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def swing(i):
    return 1.02 if i % 2 else 1 / 1.02


def level(day):
    """The company's price in shekels on a day: up 2%, down 2%."""
    n = (day - date(2026, 1, 1)).days
    return 2800.0 * (1.02 if n % 2 else 1.0)


def prices(ticker):
    if ticker == "ESLT.TA":
        return [(datetime(d.year, d.month, d.day, tzinfo=IL), level(d) * 100) for d in weekdays(HOME_LAST["d"])], "ILA"
    if ticker == "ESLT":
        got = [(datetime(d.year, d.month, d.day, tzinfo=NY), level(d) / 3.5) for d in weekdays(AWAY_LAST["d"])]
        return got[:-1] + [(got[-1][0], got[-1][1] * (1 + JUMP["pct"] / 100))], "USD"
    if ticker == "ILS=X":
        return [(datetime(d.year, d.month, d.day, tzinfo=timezone.utc), 3.5) for d in weekdays(AWAY_LAST["d"])], "ILS"
    d0 = HOME_LAST["d"]
    return [(datetime(d.year, d.month, d.day, 14, tzinfo=timezone.utc), 100.0 * swing(i)) for i, d in enumerate(weekdays(d0))], "USD"


scan.fetch_prices = prices
rng = model.np.random.default_rng(3)
x = rng.normal(0, 0.6, 600)
FIT = model.dual_fit(x, 0.8 * x + rng.normal(0, 0.6, 600))
RULE = {"away": "ESLT", "on": True, "fit": FIT, "used": 337, "usedHit": 65.6, "usedHabit": 54.9, "toOpen": 0.62, "afterOpen": 0.27}
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
public = lambda: json.loads(scan.DATA.read_text(encoding="utf-8"))
elbit = lambda: next(s for s in public()["stocks"] if s["id"] == "eslt")


def fresh(rule):
    scan.STATE.write_text(json.dumps({"seen": ["earlier"], "study": {"dual": {"ESLT.TA": rule}, "trainedOn": "2026-12-15"}}))
    if scan.DATA.exists():
        scan.DATA.unlink()
    sent.clear()


nine = datetime(2026, 12, 15, 7, 1, tzinfo=timezone.utc)           # Tuesday 09:01 in Israel, before Tel Aviv opens
# 1. New York ended 4% above the last close here: the recorded call is "up", says why, and is marked with its own basis.
fresh(RULE)
JUMP["pct"] = 4.0
scan.run(nine)
f = elbit()["forecast"]
assert f["dir"] == "up" and f["basis"] == "newyork" and 55 <= f["confidence"] <= 66 and not f.get("strong"), f    # never surer than its record
assert "בניו יורק" in f["reason"] and "4.0% מעל הסגירה" in f["reason"] and "66%" in f["reason"] and "להדביק את הפער" in f["reason"], f["reason"]
day = [c for c in public()["forecasts"] if c["stockId"] == "eslt" and c["horizonDays"] == 1]
assert len(day) == 1 and day[0]["basis"] == "newyork" and day[0]["dir"] == "up" and day[0]["newsDir"] is None and day[0]["without"] in ("up", "down", "flat"), day
assert elbit()["newYork"]["gap"] == 4.0 and "לפי המחיר בניו יורק" in sent[0], (elbit()["newYork"], sent)
print("1 ok: the call follows New York")

# 2. Below: down. Hardly different: the habit speaks, and the gap is still shown.
fresh(RULE)
JUMP["pct"] = -4.0
scan.run(nine)
assert elbit()["forecast"]["dir"] == "down" and "מתחת לסגירה" in elbit()["forecast"]["reason"], elbit()["forecast"]
fresh(RULE)
JUMP["pct"] = 0.2
scan.run(nine)
assert elbit()["forecast"]["basis"] == "base" and elbit()["newYork"]["gap"] == 0.2, elbit()
print("2 ok: both ways, and silent when there is no gap")

# 3. Once Tel Aviv trades, yesterday's New York price is in it already: no call from it, and no reversed one.
fresh(RULE)
JUMP["pct"] = 4.0
HOME_LAST["d"] = date(2026, 12, 15)
scan.run(nine + timedelta(hours=2))
assert elbit()["forecast"]["basis"] == "base" and "newYork" not in elbit(), elbit()
HOME_LAST["d"] = date(2026, 12, 14)
# ... and the same after a day New York was closed
fresh(RULE)
AWAY_LAST["d"] = date(2026, 12, 11)
scan.run(nine)
assert elbit()["forecast"]["basis"] == "base" and "newYork" not in elbit()
AWAY_LAST["d"] = date(2026, 12, 14)
print("3 ok: an old New York price makes no call")

# 4. The rule leaves by itself when the nightly grading no longer has it ahead; the gap is still shown.
fresh(dict(RULE, on=False))
scan.run(nine)
assert elbit()["forecast"]["basis"] == "base" and elbit()["newYork"]["gap"] == 4.0 and "call" not in elbit()["newYork"]
assert scan.dual_rules({"dual": {"ESLT.TA": dict(RULE, on=False)}}) == {} and scan.dual_rules(None) == {}
assert "לא בשימוש" in scan.dual_lines({"dual": {"ESLT.TA": dict(RULE, on=False)}})[0] and "ולא נותן עסקה" in scan.dual_lines({"dual": {"ESLT.TA": RULE}})[0]
seen = [dict(id=str(i), stockId="eslt", at=f"2026-12-{8 + i:02d}T07:01:00Z", horizonDays=1, dir=d, basis="newyork", without="flat", confidence=60,
             priceAt=100.0, priceAfter=100.0 + c, targetDate=f"2026-12-{8 + i:02d}", outcome="correct" if ok else "wrong", chg=0.1)
        for i, (d, c, ok) in enumerate((("up", 2.0, True), ("up", 0.2, False), ("down", -3.0, True)))]
snap = scan.kpi_snapshot(seen, {}, None, [], {}, nine)
assert (snap["nyN"], snap["nyHit"], snap["nyWithout"]) == (3, 2, 1), snap
assert "2 מתוך 3 פגעו, בלי הכלל היו 1" in scan.dual_lines({"dual": {"ESLT.TA": RULE}}, snap)[0]
print("4 ok: switched by the grading, not by hand; the live record is kept beside what would have been said")

# 5. The paper account does not trade it: the move is gone at the price an order would get.
now = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
call = {"id": "eslt-2026-12-15", "stockId": "eslt", "at": "2026-12-15T07:01:00Z", "dir": "up", "confidence": 70, "horizonDays": 1,
        "outcome": None, "priceAt": 2800.0, "newsDir": None}
quote = {"eslt": {"p": 2900.0, "t": "2026-12-15T08:59:00Z", "cur": "ILS"}}


def orders(basis):
    st, _ = paper.step(paper.new_state(now - timedelta(days=1)), [{"id": "eslt", "name": "אלביט", "traded": True}],
                       [dict(call, basis=basis)], quote, 3.5, now)
    return [k for k in st["orders"] if k.endswith("|buy") and not k.startswith("hold")]


assert orders("news") and not orders("newyork") and not orders("outside") and not orders("base"), (orders("news"), orders("newyork"))
print("5 ok: a forecast, not a trade")

# 6. The morning's call stands while its session trades, and a call from two sessions ago does not.
fresh(RULE)
JUMP["pct"] = 4.0
scan.run(nine)
HOME_LAST["d"] = date(2026, 12, 15)                                # today's bar has opened here, New York has not
scan.run(nine + timedelta(hours=3))
f = elbit()["forecast"]
assert f["basis"] == "newyork" and f["dir"] == "up" and f["at"] == scan.iso(nine) and "newYork" not in elbit(), f
AWAY_LAST["d"] = date(2026, 12, 15)                                # both trade: still the morning's call
JUMP["pct"] = 1.4
scan.run(datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc))
assert elbit()["forecast"]["at"] == scan.iso(nine) and "newYork" not in elbit(), elbit()["forecast"]
for _ in range(3):                                                 # New York's bars come with the wide scans
    scan.run(datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc))   # 18:00 in Israel: closed here, open there
f = elbit()["forecast"]
assert f["basis"] == "newyork" and f["at"] > scan.iso(nine) and elbit()["newYork"]["gap"] == 1.4 and "1.4%" in f["reason"], (f, elbit().get("newYork"))
assert sum(c["stockId"] == "eslt" and c["horizonDays"] == 1 for c in public()["forecasts"]) == 1
HOME_LAST["d"] = date(2026, 12, 17)                                # two sessions later, after two days without a scan
scan.run(datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc))
assert elbit()["forecast"]["basis"] == "base", elbit()["forecast"]
late = [c for c in public()["forecasts"] if c["stockId"] == "eslt" and c["at"] >= "2026-12-17"]
assert late and all(c["basis"] == "base" for c in late), late
HOME_LAST["d"] = AWAY_LAST["d"] = date(2026, 12, 14)
ask = public()["meta"]["newYork"]["ESLT.TA"]
assert ask["day"] == "2026-12-15" and ask["got"], ask              # the site can say whether New York's price arrives
print("6 ok: the morning's call stands until the close")

# 7. The feed had New York's last session at night and lost it by the morning: the call is made from it all the same.
fresh(RULE)
JUMP["pct"] = 4.0
scan.run(nine - timedelta(hours=8))                                # 01:01 in Israel
assert public()["meta"]["newYork"]["ESLT.TA"]["day"] == "2026-12-14"
LOST = {"on": True}
scan.fetch_prices = lambda ticker: (lambda got: (got[0][:-1],) + got[1:] if LOST["on"] and ticker == "ESLT" else got)(prices(ticker))
for i in range(3):                                                 # a wide scan among them
    scan.run(nine + timedelta(minutes=5 * i))
f = elbit()["forecast"]
assert f["basis"] == "newyork" and f["dir"] == "up" and elbit()["newYork"]["gap"] == 4.0, (f, elbit().get("newYork"))
assert public()["meta"]["newYork"]["ESLT.TA"] == {"got": public()["meta"]["newYork"]["ESLT.TA"]["got"], "day": "2026-12-14"}
fresh(RULE)                                                        # never seen: no call from an older price
scan.run(nine)
assert elbit()["forecast"]["basis"] == "base" and "newYork" not in elbit()
book = scan.kept_book(([(datetime(2026, 12, 11, tzinfo=NY), 800.0)], "USD", [(datetime(2026, 12, 14, 15, 45, tzinfo=NY), 812.0)]), {"d": ["2026-12-11"], "c": [790.0]})
assert book == {"d": ["2026-12-11", "2026-12-14"], "c": [800.0, 812.0]}, book      # the feed's own bar wins; the 15-minute series fills
print("7 ok: a session the feed lost overnight is kept")
print("ALL OK")
