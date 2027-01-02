"""The bot's daily look at itself. Run: python tests/test_checkup.py"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import checkup  # noqa: E402
import scan  # noqa: E402

NOW = datetime(2027, 1, 5, 8, 5, tzinfo=timezone.utc)                # Tuesday, 10:05 in Israel
iso = lambda **k: scan.iso(NOW - timedelta(**k))
stock = lambda sid, cur="ILS", bar="2027-01-05", **k: dict({"id": sid, "name": sid.upper(), "status": "traded", "currency": cur, "barDate": bar, "price": 100.0, "changePct": 0.5,
                                                            "fund": {"lo52": 80.0, "hi52": 130.0}, "thesis": {"updatedAt": iso(hours=3)}}, **k)
good = [stock("a"), stock("b"), stock("c"), stock("x", "USD", "2027-01-04"), stock("y", "USD", "2027-01-04"), stock("z", "USD", "2027-01-04"),
        {"id": "p", "name": "Private", "status": "ipo", "thesis": {"updatedAt": iso(hours=3)}}]
calls = [{"id": f"{s['id']}-2027-01-05", "stockId": s["id"], "at": iso(hours=1), "outcome": None, "horizonDays": 1} for s in good if s["status"] == "traded"]
news = [{"stockId": s["id"]} for s in good]


def look(stocks=good, forecasts=calls, state=None, events=news, now=NOW):
    return checkup.look(now, now.astimezone(scan.IL), stocks, forecasts, state or {}, events, {"ynet": "ynet כלכלה"})


ids = lambda found: [i for i, *_ in found]
assert look() == [], look()
swap = lambda k, **new: [dict(s, **new) if s["id"] == k else s for s in good]

# 1. What it sees
assert ids(look(swap("a", barDate="2027-01-04"))) == ["stale-a"] and ids(look(swap("x", barDate=None))) == ["price-x"]
assert "4.1" in look(swap("a", barDate="2027-01-04"))[0][1] and "5.1" in look(swap("a", barDate="2027-01-04"))[0][1]
assert ids(look([dict(s, barDate="2027-01-04") if s["currency"] == "ILS" else s for s in good[:6]])) == [], "a holiday in Tel Aviv: all of them stand still together"
assert ids(look(swap("b", price=60.0))) == ["range-b"] and ids(look(swap("b", price=132.0))) == [], "a new high of the day is not in the facts of the morning yet"
assert ids(look(swap("y", changePct=-45.0))) == ["jump-y-2027-01-04"] and look(swap("y", changePct=-45.0, exDiv={"d": "x"})) == []
assert ids(look(forecasts=calls[1:])) == ["call-a"] and look(forecasts=[], now=NOW - timedelta(days=2)) == [], "no calls on Sunday"
mlk = datetime(2027, 1, 18, 8, 5, tzinfo=timezone.utc)               # New York is closed
fresh = [dict(s, thesis={"updatedAt": scan.iso(mlk)}) for s in good]
assert ids(look(fresh, [], now=mlk)) == ["call-a", "call-b", "call-c"]
old = [{"id": "a-2026-12-28", "stockId": "a", "at": iso(days=8), "outcome": None, "horizonDays": 1}, {"id": "a-w", "stockId": "a", "at": iso(days=8), "outcome": None, "horizonDays": 5}]
assert ids(look(forecasts=calls + old)) == ["grade-a"] and "28.12" in look(forecasts=calls + old)[0][1]
assert ids(look(swap("p", thesis={"updatedAt": iso(hours=60)}))) == ["thesis-p"] and ids(look(events=news[:-1])) == ["silent-p"]
assert ids(look(state={"checkup": {"feeds": {"ynet": 3, "twz": 2}}})) == ["feed-ynet"] and "ynet כלכלה" in look(state={"checkup": {"feeds": {"ynet": 3}}})[0][1]
slow = [{"at": iso(hours=h), "sec": 300 + h} for h in range(1, 5)]
assert ids(look(state={"slowScans": slow})) == ["slow"] and look(state={"slowScans": slow[:3]}) == []
g = checkup.gap([], iso(hours=3), iso(hours=2))
assert g == [{"from": iso(hours=3), "to": iso(hours=2)}] and checkup.gap(g, iso(minutes=15), iso()) == g and checkup.gap(None, None, iso()) == []
assert ids(look(state={"gaps": g})) == ["gap-2027-01-05"] and "בין 07:05 ל-08:05" in look(state={"gaps": g})[0][1], look(state={"gaps": g})
two = look(state={"gaps": g + [{"from": iso(hours=6), "to": iso(hours=5)}]})[0][1]
assert two.endswith("ועוד הפסקה אחת כזאת.") and look(state={"gaps": g * 3})[0][1].endswith("ועוד 2 הפסקות כאלה."), two
assert ids(look(state={"study": {"trainedOn": "2027-01-02"}})) == ["study"] and "מ-2.1" in look(state={"study": {"trainedOn": "2027-01-02"}})[0][1] and look(state={"study": {"trainedOn": "2027-01-03"}}) == []
assert ids(look(state={"unsent": [{"at": iso(hours=2)}]})) == ["unsent"] and look(state={"unsent": [{"at": iso(minutes=10)}]}) == []
graded = lambda inside, n=100: [{"id": str(i), "stockId": "a", "at": iso(days=2), "outcome": "correct", "horizonDays": 1, "in": i < inside} for i in range(n)]
assert look(forecasts=calls + graded(80)) == [] and "צר מדי" in look(forecasts=calls + graded(60))[0][1] and "רחב מדי" in look(forecasts=calls + graded(95))[0][1] and look(forecasts=calls + graded(30, 50)) == []
assert checkup.feeds({"ynet": 2, "twz": 5}, {"ynet": {"s": "error"}, "twz": {"s": "ok"}, "axios": {"s": "error"}, "x": {"s": "no-key"}}) == {"ynet": 3, "axios": 1}

# 2. Said once, again after a week, anew when it went away and came back; many of a kind in one line
found = look(forecasts=[], events=news[:-1])
new, book = checkup.step({}, found, "2027-01-05")
text = checkup.message(new, scan.esc)
assert text.count("•") == 1 and "לא נרשמה הבוקר תחזית ל-6 מניות: A, B, C, X, Y ועוד 1." in text and "דבר אחד לא תקין" in text and "Private" not in text, text
assert any("Private" in line for line in book["items"]) and len(book["items"]) == 2, book
assert checkup.step(book, found, "2027-01-06")[0] == [] and len(checkup.step(book, found, "2027-01-12")[0]) == 6
_, gone = checkup.step(book, [], "2027-01-06")
assert gone["told"] == {} and len(checkup.step(gone, found, "2027-01-07")[0]) == 6 and checkup.message([], scan.esc) == ""
two = checkup.message(checkup.step({}, look(forecasts=calls[2:]), "2027-01-05")[0], scan.esc)
assert two.count("•") == 2 and "ל-A." in two, two
assert checkup._to("בנק הפועלים") == "לבנק הפועלים"
print("1-2 ok: what it sees, and how it is said")

# 3. In the scan: once a day from ten o'clock on
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = scan.fetch_halts = scan.fetch_outside = scan.fetch_yahoo = lambda *a: []
scan.translate_he = lambda text: "תרגום"
scan.fetch_fundamentals = scan.fetch_sentiment = scan.fetch_prices = scan.reddit_posts = lambda x: None
scan.fetch_news = scan.fetch_bing = lambda *a, **k: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {"status": {"ynet": {"s": "error", "why": "HTTP 403"}}}, {"ynet": {"s": "error", "why": "HTTP 403"}})
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
scan.STATE.write_text('{"seen": ["earlier"]}')


def go(t):
    sent.clear()
    scan.run(t)
    return json.loads(scan.DATA.read_text(encoding="utf-8")), json.loads(scan.STATE.read_text(encoding="utf-8")), "\n".join(sent)


d, s, text = go(NOW - timedelta(minutes=30))
assert "בדיקה עצמית" not in text and d["checkup"] == {"at": None, "items": None} and not s["gaps"]
d, s, text = go(NOW)
assert "🔧 <b>בדיקה עצמית</b>" in text and "אין מחיר ל-14 מניות" in text and d["checkup"]["at"] and s["checkup"]["feeds"] == {"ynet": 1}, text
d, s, text = go(NOW + timedelta(hours=2))
assert "בדיקה עצמית" not in text and len(s["gaps"]) == 1 and s["checkup"]["day"] == "2027-01-05"
d, s, text = go(NOW + timedelta(days=1))
assert "אין מחיר" not in text and "לא הייתה סריקה" in text and s["checkup"]["feeds"] == {"ynet": 2}, text
print("3 ok: once a day, and what is new\nALL OK")
