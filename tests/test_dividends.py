"""Dividends: a drop on the ex-dividend day is no fall. Run: python tests/test_dividends.py

The numbers are those of Dec 25 2026, when Aryt traded for the first time without 2.08 of its 13.02 shekels, rose 2.5%,
and the bot rang "down 14.7%, no reason found"."""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import dividends as D  # noqa: E402
import paper  # noqa: E402
import research  # noqa: E402
import scan  # noqa: E402

UTC = timezone.utc
DIV = 207.62651                                   # agorot, as the feed gives it


def il(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=scan.IL)


# ---- 1. the module by itself
closes = [(il(2026, 12, 22), 12.55), (il(2026, 12, 23), 12.55), (il(2026, 12, 24), 13.02), (il(2026, 12, 25), 11.22)]
net, exs = D.adjust(closes, {"2026-12-25": 2.0763})
assert round((net[-1][1] / net[-2][1] - 1) * 100, 2) == 2.52 and net[-1][1] == 11.22, net
assert [round(a / b, 5) for (_, a), (_, b) in zip(net[:-1], closes[:-1])] == [round(1 - 2.0763 / 13.02, 5)] * 3
last = D.on_last_bar(closes, exs)
assert last == {"d": "2026-12-25", "a": 2.0763, "prev": 13.02, "raw": -13.82, "y": 15.9}, last
assert D.on_last_bar(closes[:-1], exs) is None and D.adjust(closes, {}) == (closes, [])
assert D.adjust(closes, {"2026-12-28": 2.0})[1] == [] and D.adjust(closes, {"2026-12-22": 2.0})[1] == [], "ahead, or before the history"
assert D.adjust(closes, {"2026-12-25": 207.6})[1] == [], "an amount in the wrong unit is not a dividend"
assert D.adjust(closes, {"2026-12-24": 1.0, "2026-12-25": 2.0})[1][0]["bar"] == "2026-12-24"
sunday = D.adjust([(il(2026, 11, 26), 100.0), (il(2026, 11, 30), 95.0)], {"2026-11-29": 5.0})
assert sunday[1][0]["bar"] == "2026-11-30" and abs(sunday[0][0][1] - 95.0) < 1e-9, "a day with no bar: the next session is the first without it"
assert D.factor(exs, "2026-12-24") == exs[0]["k"] and D.factor(exs, "2026-12-25") == 1.0
assert D.merge({"2026-12-25": 2.0763}, {}, "2026-12-27") == {"2026-12-25": 2.0763}, "a dividend stays when the feed loses it"
assert D.merge({"2026-12-25": 2.0763}, {"2026-12-24": 2.08}, "2026-12-27") == {"2026-12-25": 2.08}, "one dividend under two dates"
assert D.merge({"2026-01-05": 1.0}, {}, "2026-12-27") == {}, "an old one is forgotten"
assert D.with_announced({}, {"d": "2026-12-25", "a": 2.076}, "2026-12-25") == {"2026-12-25": 2.076}
assert D.with_announced({}, {"d": "2026-12-28", "a": 2.076}, "2026-12-25") == {}, "not before its day"
assert D.with_announced({"2026-12-25": 2.0763}, {"d": "2026-12-25", "a": 2.076}, "2026-12-25") == {"2026-12-25": 2.0763}
assert D.with_announced({}, {"d": "2026-12-25", "a": None}, "2026-12-25") == {}
mixed = D.same_unit([(1, 280.0), (2, 285.1), (3, 29250.0), (4, 29000.0)])
assert [round(c, 6) for _, c in mixed] == [28000.0, 28510.0, 29250.0, 29000.0], mixed
assert D.same_unit(closes) == closes
ms = int(datetime(2026, 12, 24, 22, tzinfo=UTC).timestamp() * 1000)
page = {"corporateActions": [{"meta": {"eventType": "DIVIDEND", "dateEpochMs": ms, "amount": "2.076"}}],
        "exDividendDate": int(datetime(2026, 12, 25, tzinfo=UTC).timestamp())}
assert D.announced(page, 11.22) == {"d": "2026-12-25", "a": 2.076}, D.announced(page, 11.22)
assert D.announced({"exDividendDate": page["exDividendDate"]}, 11.22) == {"d": "2026-12-25", "a": None}
assert D.announced({}, 11.22) is None
assert D.session_before("2026-12-28") == "2026-12-25"
assert D.session_before("2026-12-28", lambda d: d.isoformat() == "2026-12-25") == "2026-12-24"
cap = (1326848768, "₪")
for title, share in (("שנה אחרי ההנפקה למוסדיים: אושר לארית לחלק עוד 212 מיליון שקל לבעלי המניות", 16),
                     ("בית המשפט אישר לארית תעשיות חלוקת דיבידנד של כ-211.6 מיליון שקל", 16),
                     ("ארית תעשיות תחלק דיווידנד של חצי מיליארד שקל", 38), ("Aryt declares $60 million special dividend", 15),
                     ("ארית: הצבר גדל ל-540 מיליון שקל", None), ("Aryt Industries Ltd's Dividend Analysis", None),
                     ("ארית תחלק דיבידנד אחרי רווח של 50 מיליון שקל", None), ("Aryt pays a dividend after $30 million profit", None),
                     ("המחלקה הביטחונית זכתה ב-100 מיליון שקל", None), ("ארית חילקה את החברה לשתיים", None)):
    got = D.declared(title, cap, 3.27)
    assert (got and round(got)) == share, (title, got)
print("1 ok: the ex-dividend day, its amount and its share of the company")


# ---- 2. the price feed: the true dates, also when the ex-dividend day's own bar is missing
class Feed:
    def __init__(self, frame, divs):
        self.frame, self.divs = frame, divs

    def _lazy_load_price_history(self):
        return self

    @property
    def _dividends(self):
        return self.divs


days = pd.DatetimeIndex([t for t, _ in closes])
frame = pd.DataFrame({c: [v * 100 for _, v in closes] for c in ("Open", "High", "Low", "Close")}, index=days)
frame["Volume"], frame["Dividends"] = 1000, [0.0, 0.0, 0.0, DIV]
true = pd.Series([DIV], index=pd.DatetimeIndex([il(2026, 12, 25)]))
hole = frame.iloc[:-1].copy()
hole["Dividends"] = [0.0, 0.0, DIV]                # the library puts it on the row before
assert D.read(Feed(frame, true), frame) == {"2026-12-25": DIV} == D.read(Feed(hole, true), hole)
assert D.read(object(), frame) == {"2026-12-25": DIV}, "without the library's own list: its column"


class FakeTicker(Feed):
    def __init__(self, name):
        super().__init__(frame, true)

    def history(self, **kw):
        assert kw.get("auto_adjust") is False
        return self.frame


import yfinance  # noqa: E402
yfinance.Ticker = FakeTicker
got = research.fetch_daily("ARYT.TA")
assert got["d"][-1] == "2026-12-25" and round((got["c"][-1] / got["c"][-2] - 1) * 100, 2) == 2.52, got
assert got["c"][-1] == 1122.0 and got["o"][-2] == got["c"][-2], got
print("2 ok: years of bars without the dividend, and its true date")

# ---- 3. whole scans
tmp = Path(tempfile.mkdtemp())
watch = {"stocks": [{"id": "aryt", "name": "ארית תעשיות", "nameEn": "Aryt Industries", "ticker": "ARYT.TA", "display": "ARYT",
                     "exchange": "בורסת תל אביב", "currency": "ILS", "category": "defense", "status": "traded", "match": ["ארית", "aryt"]},
                    {"id": "amd", "name": "AMD", "nameEn": "Advanced Micro Devices", "ticker": "AMD", "display": "AMD", "exchange": "NASDAQ",
                     "currency": "USD", "category": "chips", "status": "traded", "match": ["amd", "advanced micro devices"]},
                    {"id": "nvda", "name": "NVIDIA", "nameEn": "NVIDIA Corporation", "ticker": "NVDA", "display": "NVDA", "exchange": "NASDAQ",
                     "currency": "USD", "category": "chips", "status": "traded", "match": ["nvidia"]}], "macro": []}
(tmp / "watchlist.json").write_text(json.dumps(watch, ensure_ascii=False), encoding="utf-8")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "תרגום: " + text[:60]
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.fetch_news = lambda *a, **k: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = lambda: []
scan.reddit_posts = lambda terms: None
scan.fetch_sentiment = lambda sym: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: None
scan.YOUNG_MIN = scan.BASE_MIN

facts = {}                                         # ticker -> what the company's page says
scan.fetch_fundamentals = lambda ticker: facts.get(ticker)
quiet = []                                         # Tel Aviv sessions, Monday to Friday, before the ex-dividend day
d = il(2026, 12, 24)
while len(quiet) < 60:
    if d.weekday() < 5:
        quiet.insert(0, d)
    d -= timedelta(days=1)
base = [12.36 + 0.12 * ((i * 7) % 5) for i in range(len(quiet) - 2)] + [12.84, 13.02]      # a usual day: 2 to 3%


def feed(last, divs, day=None, ticks=None):
    """Prices as the source gives them: Aryt in agorot with its dividends, two quiet stocks in New York."""
    def f(ticker):
        if ticker != "ARYT.TA":
            ny = [(datetime(t.year, t.month, t.day, 5, tzinfo=UTC), 100 + 0.1 * (i % 3)) for i, t in enumerate(quiet)]
            return ny, "USD", [], [1000] * len(ny), {}
        rows = [(t, c * 100) for t, c in zip(quiet, base)] + ([(day or il(2026, 12, 25), last * 100)] if last else [])
        at = [(t, p * 100) for t, p in ticks or []]
        return rows, "ILA", at, [1000] * len(rows), dict(divs)
    return f


def fresh():
    for p in (scan.DATA, scan.STATE, scan.ANALYSIS):
        p.unlink(missing_ok=True)
    scan.STATE.write_text('{"seen": ["earlier"]}')
    sent.clear()
    facts.clear()


def aryt(res):
    return next(s for s in res["stocks"] if s["id"] == "aryt")


def go(now):
    n = len(sent)
    res, _ = scan.run(now)
    return res, [t for t in sent[n:] if "ארית" in t]


friday = datetime(2026, 12, 25, 8, 15, tzinfo=UTC)     # 10:15 in Israel
eve = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

# 3a. the dividend is in the feed from the start: no fall is reported, and the day itself is explained, once
fresh()
scan.fetch_prices = feed(None, {})
go(eve)
scan.fetch_prices = feed(11.22, {"2026-12-25": DIV})
res, told = go(friday)
a = aryt(res)
assert a["changePct"] == 2.52 and a["price"] == 11.22 and a["exDiv"]["raw"] == -13.82, (a["changePct"], a["price"], a.get("exDiv"))
assert a["divs"] == [{"d": "2026-12-25", "a": 2.076, "k": 0.84053}] and a["history"][-2]["p"] == 13.02, "the chart keeps the real prices"
assert len(told) == 1 and "יום האקס" in told[0] and "+2.5%" in told[0] and "⚡" not in told[0] and "❓" not in told[0], told
assert "13.02" in told[0] and "2.08" in told[0]
st = json.loads(scan.STATE.read_text(encoding="utf-8"))
assert not [u for u in st["unexplained"] if u["stockId"] == "aryt"], st["unexplained"]
res, told = go(friday + timedelta(minutes=5))
assert not told, told
print("3a ok: the drop of the ex-dividend day is explained, not reported as a fall")

# 3b. the feed lists it only after the bot rang: the alert is taken back, once, and stays taken back when the feed loses it
fresh()
scan.fetch_prices = feed(None, {})
go(eve)
scan.fetch_prices = feed(11.11, {})
res, told = go(friday)
assert len(told) == 1 and "-14.7%" in told[0] and aryt(res)["changePct"] == -14.67, told
scan.fetch_prices = feed(11.22, {"2026-12-25": DIV})
res, told = go(friday + timedelta(minutes=10))
assert len(told) == 1 and "תיקון" in told[0] and "-14.7%" in told[0] and "+2.5%" in told[0], told
st = json.loads(scan.STATE.read_text(encoding="utf-8"))
u = [u for u in st["unexplained"] if u["stockId"] == "aryt"][-1]
assert u["exDiv"] == 1 and "דיבידנד" in u["explainedBy"], u
scan.fetch_prices = feed(11.22, {})
res, told = go(friday + timedelta(minutes=20))
assert not told and aryt(res)["changePct"] == 2.52, (told, aryt(res)["changePct"])
print("3b ok: a false alert is taken back once, and the dividend is remembered")

# 3c. the company's page announces it first: told the day before, and the day itself is right with no word from the feed
fresh()
facts["ARYT.TA"] = {"div": {"d": "2026-12-25", "a": 2.076}, "marketCap": 1326848768, "currency": "ILA"}
scan.fetch_prices = feed(None, {})
res, told = go(eve)
assert len(told) == 1 and "יום האקס" in told[0] and "מחר" in told[0] and "15.9%" in told[0], told
res, told = go(eve + timedelta(minutes=5))
assert not told, told
scan.fetch_prices = feed(11.22, {})
res, told = go(friday)
assert aryt(res)["changePct"] == 2.52 and not [t for t in told if "⚡" in t], (aryt(res)["changePct"], told)
print("3c ok: the owner is told the day before")

# 3d. a small dividend changes nothing the owner hears, and a real fall on such a day still rings, net of it
fresh()
scan.fetch_prices = feed(None, {})
go(eve)
scan.fetch_prices = feed(13.05, {"2026-12-25": 3.0})
res, told = go(friday)
assert aryt(res)["changePct"] == 0.46 and not told, (aryt(res)["changePct"], told)
fresh()
scan.fetch_prices = feed(None, {})
go(eve)
scan.fetch_prices = feed(9.90, {"2026-12-25": DIV})
res, told = go(friday)
assert len(told) == 1 and "⚡" in told[0] and "-9.5%" in told[0] and "אחרי ניכוי דיבידנד" in told[0], told
print("3d ok: small dividends are silent, a real fall is reported without the dividend")

# 3e. calls: a call for a fall is not right because of the dividend, and one judged before it was known is judged again
fresh()
scan.fetch_prices = feed(None, {})
go(eve)
raw = json.loads(scan.DATA.read_text(encoding="utf-8"))
call = {"id": "aryt-2026-12-25", "stockId": "aryt", "at": "2026-12-25T06:00:00Z", "dir": "down", "confidence": 47, "horizonDays": 1,
        "targetDate": "2026-12-25", "priceAt": 13.02, "signal": "momentum"}
raw["forecasts"] = [call] + [f for f in raw["forecasts"] if f["id"] != call["id"]]
scan.DATA.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
one = lambda r: next(f for f in r["forecasts"] if f["id"] == call["id"])
scan.fetch_prices = feed(11.22, {})
res, _ = go(datetime(2026, 12, 25, 13, 0, tzinfo=UTC))
assert one(res)["outcome"] == "correct", one(res)
scan.fetch_prices = feed(11.22, {"2026-12-25": DIV})
res, _ = go(datetime(2026, 12, 25, 13, 5, tzinfo=UTC))
f = one(res)
assert f["outcome"] == "wrong" and f["priceAt"] == 10.94 and f["div"] == 2.076, f
assert any(x["id"].startswith("l-fix-dividend") for x in res["lessons"])
res, _ = go(datetime(2026, 12, 25, 13, 10, tzinfo=UTC))
assert one(res) == f and sum(x["id"].startswith("l-fix-dividend") for x in res["lessons"]) == 1, "judged again once"
print("3e ok: calls are judged without the dividend")

# ---- 4. the paper account: the dividend is paid, less a quarter, and every line adds up to the value
now = datetime(2026, 12, 23, 9, tzinfo=UTC)
acc = paper.new_state(now)
stocks = [{"id": "aryt", "name": "ארית", "traded": True}, {"id": "amd", "name": "AMD", "traded": True}]
quote = lambda t, p, q: {"aryt": {"p": p, "t": paper.iso(t), "cur": "ILS"}, "amd": {"p": q, "t": paper.iso(t), "cur": "USD"}}


def adds_up(state, key):
    names = {s["id"]: s["name"] for s in stocks}
    x = paper.account(state["strategies"][key], paper.STRATEGIES[key], names, state["fx"], 2026, [])
    total = x["start"] + x["realizedGross"] + x["openPnl"] + x["dividends"] + x["adjust"] - x["fees"]
    assert abs(total - x["value"]) < 0.03, (key, total, x["value"])
    assert abs(x["cash"] + x["invested"] + x["held"] - x["shortDebt"] - x["value"]) < 0.03, (key, x)
    return x


acc, _ = paper.step(acc, stocks, [], quote(now, 13.02, 100.0), 3.3, now)
qty = acc["strategies"]["hold"]["pos"]["aryt"]["qty"]
before = adds_up(acc, "hold")
day = datetime(2026, 12, 25, 9, tzinfo=UTC)
divs = {"aryt": [("2026-12-25", 2.0763)]}
acc, _ = paper.step(acc, stocks, [], quote(day, 11.22, 100.0), 3.3, day, divs=divs)
x = adds_up(acc, "hold")
gross = round(qty * 2.0763, 2)
assert abs(x["dividends"] - 0.75 * gross) < 0.02 and x["ledger"][0]["side"] == "dividend", (x["dividends"], gross, x["ledger"][0])
assert abs((x["value"] - before["value"]) - (qty * (11.22 - 13.02) + 0.75 * gross)) < 0.05
acc, _ = paper.step(acc, stocks, [], quote(day, 11.22, 100.0), 3.3, day + timedelta(minutes=5), divs=divs)
acc, _ = paper.step(acc, stocks, [], quote(day, 11.22, 100.0), 3.3, day + timedelta(minutes=9), divs={"aryt": [("2026-12-24", 2.08)]})
assert adds_up(acc, "hold")["dividends"] == x["dividends"], "paid once, also when the feed moves the day"
late = paper.new_state(day)
late, _ = paper.step(late, stocks, [], quote(day, 11.22, 100.0), 3.3, day, divs=divs)
late, _ = paper.step(late, stocks, [], quote(day, 11.22, 100.0), 3.3, day + timedelta(minutes=5), divs=divs)
assert adds_up(late, "hold")["dividends"] == 0, "bought on the ex-dividend day: not entitled"
shut = day + timedelta(hours=9)                    # the market is shut, and the closing auction's price has come in
acc, _ = paper.step(acc, stocks, [], quote(day, 11.40, 101.0), 3.3, shut, divs=divs)
adds_up(acc, "hold")
print("4 ok: the paper account gets the dividend, and its lines add up to its value")

# ---- 5. a headline that names a big dividend is weighed by its share of the company
fresh()
scan.CAPS.clear()
scan.CAPS.update(aryt=(1326848768, "₪"), fx=3.27)
item = {"title": "שנה אחרי ההנפקה למוסדיים: אושר לארית לחלק עוד 212 מיליון שקל לבעלי המניות", "source": "ביזפורטל", "url": "", "at": eve}
e = scan.build_event(watch["stocks"][0], item, "x1", "ארית", "google", eve, scan.COMPANY_RULES, ["ארית"], quality=0.9)
assert e["weight"] == 4 and e["rule"] == "dividend" and e["dir"] == 0 and e["important"] and "16%" in e["effect"], e
small = dict(item, title="ארית תחלק דיבידנד של 5 מיליון שקל לבעלי המניות")
assert scan.build_event(watch["stocks"][0], small, "x2", "ארית", "google", eve, scan.COMPANY_RULES, ["ארית"], quality=0.9)["weight"] == 1
by_id = {s["id"]: s for s in watch["stocks"]}


def read_as(answer, **ev):
    """What is stored of one headline when the reader answers this about it."""
    scan.READ_IDS.clear()
    scan.ask_model = lambda *a, **k: {"items": [dict({"i": 0, "relevant": True, "dir": 1, "weight": 1, "type": "other", "why": "מה קרה.",
                                                      "effect": "השפעה.", "size": 1, "horizon": "days", "kind": "fact", "subject": 2}, **answer)]}
    st = by_id[ev.pop("sid")]
    event = scan.build_event(st, {"title": ev["title"], "source": "Reuters", "url": "", "at": eve}, "r1", "q", "google", eve,
                             scan.COMPANY_RULES, st["match"], quality=0.9)
    out = scan.refine_with_model([event], by_id, granted=1)
    scan.ask_model = lambda *a, **k: None
    return out[0]


scan.BUDGET["used"] = 0
e = read_as({"he": item["title"]}, sid="aryt", title=item["title"])
assert e["classifiedBy"] == "model" and e["weight"] == 4 and e["dir"] == 0 and e["important"] and e["size"] == 0, e
e = read_as({"he": item["title"], "kind": "recap"}, sid="aryt", title=item["title"])
assert e["weight"] == 1 and not e["important"], "the story told again does not ring"
print("5 ok: a payout of a sixth of the company rings")

# ---- 6. the Hebrew headline names the company the English one names
amd, nvda = by_id["amd"], by_id["nvda"]
t = "Mizuho Securities Maintains Advanced Micro Devices(AMD.US) With Buy Rating, Raises Target Price to $620"
assert scan.wrong_name(t, "מיזוהו שומרת על המלצת קנייה לאנבידיה ומעלה את מחיר היעד ל-620 דולר", amd) == "אנבידיה"
assert not scan.wrong_name(t, "מיזוהו שומרת על המלצת קנייה ל-AMD ומעלה את מחיר היעד ל-620 דולר", amd)
assert scan.wrong_name("Aryt Industries Ltd's Dividend Analysis", "ניתוח מדיניות דיבידנד של עשות אשקלון.", by_id["aryt"]) == "עשות"
assert not scan.wrong_name("Aryt Industries Ltd's Dividend Analysis", "ניתוח הדיבידנד של ארית", by_id["aryt"])
assert scan.wrong_name("Nvidia Partnership Could Be A Game Changer For Zeta", "שיתוף פעולה עם פליר עשוי לשנות את התמונה עבור זיטה", nvda) == "פליר"
assert not scan.wrong_name("Nvidia's Oldest Ally: Super Micro Employees Allegedly Involved", "עובדי סופרמיקרו מעורבים לכאורה בהברחת שבבים", nvda), \
    "a firm the English names too"
assert not scan.wrong_name("Jensen Huang Texted Lutnick Over Nvidia Licenses", "ג'נסן הואנג מדווח על אובדן מכירות", nvda), "left out is not wrong"
karman = {"name": "Karman", "nameEn": "Karman Holdings", "match": ["karman"], "display": "KRMN"}
assert not scan.wrong_name("Karman Holdings Shares Rise 8.04%, Lockheed a client", "מניית קארמן הולדינגס עולה ב-8%, בואינג לקוחה", karman), "one name in two spellings"
assert not scan.wrong_name("אלביט זכתה בחוזה", "אלביט זכתה בחוזה", amd)
assert scan.clean_he("אופנהיימר מעלה את ההמלצה לאדבנסד מיקרו דבייס; קארמן עולה") == "אופנהיימר מעלה את ההמלצה ל-AMD; קרמן עולה"
assert scan.he_name(amd) == "AMD" and scan.he_name(nvda) == "אנבידיה" and scan.he_name(by_id["aryt"]) == "ארית תעשיות"
e = read_as({"he": "מיזוהו מעלה את מחיר היעד לאנבידיה ל-620 דולר"}, sid="amd", title=t)
assert "titleHe" not in e, "left for the free translation, which keeps names"
e = read_as({"he": "מיזוהו מעלה את מחיר היעד ל-AMD ל-620 דולר"}, sid="amd", title=t)
assert e["titleHe"].startswith("מיזוהו")
# one stored before the check is translated again, once
scan.fetch_prices = feed(None, {})
go(eve)
raw = json.loads(scan.DATA.read_text(encoding="utf-8"))
raw["updates"] = [{"id": "o1", "stockId": "amd", "at": "2026-12-24T09:00:00Z", "foundAt": "2026-12-24T09:05:00Z", "type": "news", "rule": "analyst",
                   "label": "המלצת אנליסטים", "classifiedBy": "model", "title": t, "titleHe": "מיזוהו מעלה את מחיר היעד לאנבידיה ל-620 דולר",
                   "summary": "ס.", "impact": "up", "dir": 1, "weight": 3, "quality": 0.7, "important": False, "source": "Moomoo", "url": "", "subject": 2}]
scan.DATA.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
calls = []
scan.translate_he = lambda text: calls.append(text) or "מיזוהו מעלה את מחיר היעד של AMD ל-620 דולר"
res, _ = go(eve + timedelta(minutes=5))
res, _ = go(eve + timedelta(minutes=10))
e = next(e for e in res["updates"] if e["id"] == "o1")
assert e["titleHe"].startswith("מיזוהו מעלה את מחיר היעד של AMD") and e["heBy"] == "machine" and len(calls) == 1, (e, calls)
print("6 ok: a headline is not shown under another company's name")

# ---- 7. nor with the Hebrew of another item, nor with a word that says something else
china, other = "China Vows Retaliation Against US Chip Export Controls", "אנבידיה תספק שבבים בהיקף של 250 מיליארד דולר לספייס אקס ב-2027"
assert scan.misfit(china, other) == "other" and not scan.misfit(china, "סין מבטיחה תגובה להגבלות השבבים של ארה״ב") and not scan.misfit("Musk orders chips", other, "SpaceX to buy Nvidia chips for $250 billion")
assert scan.misfit("NVDA Tightens Chip Export Controls on Neocloud Partners", "אנתרופיק מהדקת את בקרת הייצוא של שבבים") == "name"
assert not scan.misfit("Nvidia, AMD slide as Anthropic funding fears grow", "אנבידיה יורדת") and not scan.misfit("Tech stocks slide", "מניות אנבידיה ואפל יורדות"), "left out, or told of more, is not in another's place"
assert not scan.misfit("Anduril awarded $1.8B U.S. Army task", "אנדוריל זכתה בחוזה של 1.8 מיליארד דולר") and not scan.misfit("Palantir up 9x", "פלנטיר עלתה פי 9")
assert not scan.misfit("Penalties up twentyfold", "הקנסות יזנקו פי 20") and not scan.misfit("Shares worth $1,684,080 sold", "נמכרו מניות ב-1.7 מיליון דולר") and not scan.misfit("Fed to speak at 2 PM", "הפד ידבר ב-14:00")
assert scan.misfit(t, "מיזוהו מעלה את מחיר היעד לאנבידיה ל-620 דולר", st=amd) == "name" and not scan.misfit("אלביט זכתה", "אלביט זכתה ב-500 מיליון דולר")
e = read_as({"he": other, "why": "ספייס אקס תרכוש שבבים.", "effect": "חיובי לאנבידיה."}, sid="nvda", title="Nvidia supplier vows retaliation against export controls")
assert "titleHe" not in e and not e["summary"] and "effect" not in e, e
chip = "Huang tells Senate panel he believes Nvidia chips are reaching China through smuggling"
e = read_as({"he": "הואנג: שנאים של אנבידיה מגיעים לסין בהברחה", "why": "דליפת השנאים והשבבים לסין.", "effect": "לחץ על המניה."}, sid="nvda", title=chip)
assert e["titleHe"] == "הואנג: שבבים של אנבידיה מגיעים לסין בהברחה" and e["summary"] == "דליפת השבבים לסין.", e
assert "שנאים" in scan.right_word("מחסור בשנאים", "GE Vernova transformers sold out as chip plants grow") and scan.right_word("אנדוריל זכתה בחוזק תמיכה", "Anduril awarded task") == "אנדוריל זכתה בחוזה תמיכה"
assert scan.right_word("פלנטיר תומכת בחוזק במדד", "Palantir holds up the index") == "פלנטיר תומכת בחוזק במדד" and scan.right_word(None, "") is None
said = "העדפה של הנהלת אנבידיה בנושא זליגת שבבים לסין מעידה על אתגרים באכיפה"
assert scan.right_word(said, "Huang tells Senate panel in testimony") == said.replace("העדפה", "עדות") and scan.right_word(said, "Huang favours local buyers") == said
alert = "ג'נסן הואנג העיד בפני סנאט ארה״ב\n💡 " + said
assert scan.right_word(alert, alert) == alert.replace("העדפה", "עדות"), "one that waits for the morning is known by its own text"
assert scan.right_word("פרשת הפרטיות של קלאוד מחמירה, משתמשים בקלאוד", "Anthropic's Claude privacy row deepens") == "פרשת הפרטיות של Claude מחמירה, משתמשים ב-Claude"
assert scan.right_word("גוגל קלאוד צמחה", "Google Cloud grew") == "גוגל קלאוד צמחה"
assert scan.right_word("מחיר היעד של מני עת AMD עשוי להגיע", "") == "מחיר היעד של מניית AMD עשוי להגיע" and scan.right_word("מני כהן מונה עת פרש", "") == "מני כהן מונה עת פרש"
# a letter left standing alone: a stutter, a prefix parted from its word, a word cut short; a letter that counts something stays, and so does a doubt
for was, now_ in (("וחתמה על ע עסקה בשווי 44.6 מיליארד דולר", "וחתמה על עסקה בשווי 44.6 מיליארד דולר"), ("בזמן ש לקוחות אנבידיה בוחנים חלופות", "בזמן שלקוחות אנבידיה בוחנים חלופות"),
                  ("לאחר שהסמנכ״ל ט כי השוק יגיע ל-3 טריליון", "לאחר שהסמנכ״ל טען כי השוק יגיע ל-3 טריליון"), ("הביקוש חסר ה תקדים", "הביקוש חסר התקדים")):
    assert scan.right_word(was, "") == now_, scan.right_word(was, "")
for same in ("שלב ב בפרויקט", "קבוצה א זכתה במכרז", "סדרה ב נסחרת", "השפעה שלילית על ס השבבים", "בנק הפועלים ב-3.5%", "אבן ד ..."):
    assert scan.right_word(same, "") == same, scan.right_word(same, "")
assert scan.trim_lessons([{"id": "l-1", "at": "2027-01-02T00:00:00Z", "what": "הסמנכ״ל ט כי השוק יגדל"}])[0]["what"] == "הסמנכ״ל טען כי השוק יגדל"
# one published in Hebrew: the reader's wording of it, or the headline itself when a word went wrong on the way
for title, he, want in (("מבזק גלובס: ירידה ברווחי אל-על", "ירידה ברוחי אל על", "מבזק גלובס: ירידה ברווחי אל-על"),
                        ("בנק הפועלים בתוכנית התייעלות דרמטית: מאות עובדים ילכו הביתה", "בנק הפועלים בתוכנית התייעלות דרמטית ומא עובדים ילכו הביתה", "בנק הפועלים בתוכנית התייעלות דרמטית: מאות עובדים ילכו הביתה"),
                        ("בנק הפועלים יפטר 700 עובדים - שוק ההון - TheMarker", "בנק הפועלים יפטר 700 עובדים במסגרת התייעלות", "בנק הפועלים יפטר 700 עובדים במסגרת התייעלות"),
                        ("נגיד בנק ישראל הודיע בהפתעה גמורה לאיזנקוט על התפטרותו", "נגיד בנק ישראל התפטר מתפקידו", "נגיד בנק ישראל התפטר מתפקידו")):
    assert scan.own_hebrew(title, he) == want, scan.own_hebrew(title, he)
# an Israeli paper's headline is left in its own words; a machine's from abroad, a cut one and an empty one are not
for title, source, he, want in (
        ('ירידה חדה בשקל - הדולר מזנק מעל ל-3.37 שקלים, היורו ל-3.565 ש\'', "כלכליסט", "ירידה חדה בשקל מול הדולר והיורו", "ירידה חדה בשקל - הדולר מזנק מעל ל-3.37 שקלים, היורו ל-3.565 ש'"),
        ('מפעל אלתא יועתק למיקום חדש באשדוד ב-4 מיליארד שקל - כלכליסט', "כלכליסט", "מפעל אלתא יועתק לאשדוד", "מפעל אלתא יועתק למיקום חדש באשדוד ב-4 מיליארד שקל"),
        ('ישראל וארה"ב תקפו באיראן; עשרות טילים שוגרו לישראל', "גלובס", "ישראל וארה״ב תקפו", "ישראל וארה״ב תקפו באיראן; עשרות טילים שוגרו לישראל"),
        ("רוסיה ואוקראינה הכריזו על הפסקת אש לקראת השנה החדשה.", "Vietnam.vn", "רוסיה ואוקראינה על הפסקת אש בשנה החדשה", "רוסיה ואוקראינה על הפסקת אש בשנה החדשה"),
        ("אל על מסיימת לשדרג את מטוסי...", "ynet", "אל על סיימה לשדרג את מטוסיה", "אל על סיימה לשדרג את מטוסיה"), ("זה קרה הלילה", "ynet", "אל על ביטלה טיסות", "אל על ביטלה טיסות")):
    assert scan.own_hebrew(title, he, source) == want, scan.own_hebrew(title, he, source)
assert scan.OUTLET_HE.sub("", "הנגיד פורש: מה יעשו המשקיעים? - שוק ההון - TheMarker") == "הנגיד פורש: מה יעשו המשקיעים?" and scan.OUTLET_HE.sub("", "הדולר נחלש - והשקל מתחזק") == "הדולר נחלש - והשקל מתחזק"
# an alert that waited through the night with such a word in it goes out without it
raw = json.loads(scan.STATE.read_text(encoding="utf-8"))
raw["held"] = [{"at": "2026-12-25T01:00:00Z", "w": 4, "text": "🔴 <b>NVIDIA</b> · הצהרת הנהלה\n<b>שנאים של אנבידיה מגיעים לסין</b>"}]
scan.STATE.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
go(datetime(2026, 12, 25, 7, 2, tzinfo=scan.IL))
text = "\n".join(sent)
assert "שבבים של אנבידיה מגיעים לסין" in text and "שנאים" not in text, text
# and so does one that was stored before
raw = json.loads(scan.DATA.read_text(encoding="utf-8"))
raw["updates"].append(dict(raw["updates"][0], id="old1", at="2026-12-25T04:00:00Z", foundAt="2026-12-25T04:05:00Z", title=chip, titleHe="שנאים של אנבידיה מגיעים לסין", summary="השנאים מגיעים."))
scan.DATA.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
res, _ = go(datetime(2026, 12, 25, 7, 7, tzinfo=scan.IL))
e = next(e for e in res["updates"] if e["id"] == "old1")
assert e["titleHe"] == "שבבים של אנבידיה מגיעים לסין" and e["summary"] == "השבבים מגיעים.", e
print("7 ok: nor with another item's words")

# ---- 7. what a company's analysis rests on
now = datetime(2026, 12, 25, 13, tzinfo=UTC)
scan.CAPS.clear()
scan.CAPS.update(aryt=(1326848768, "₪"), fx=3.27)
ev = lambda i, sid, at, title, w, **k: dict({"id": i, "stockId": sid, "at": at + "T09:00:00Z", "title": title, "weight": w, "dir": 0, "rule": "other",
                                            "label": "", "quality": 0.9, "source": "ביזפורטל"}, **k)
events = [ev("a", "aryt", "2026-12-18", "מניית ארית תעשיות: שער, גרף, חדשות ודוחות", 1), ev("b", "amd", "2026-12-24", "AMD wins a contract", 4),
          ev("m1", "macro", "2026-12-24", "Congress passes chip export curbs", 5, effects={"chips": -1, "defense": 0}),
          ev("m2", "macro", "2026-12-23", "Israel raises its defense budget by 30 billion", 4, effects={"defense": 1})]
archive = [ev("c", "aryt", "2026-12-17", item["title"], 1), ev("d", "aryt", "2026-12-01", "ארית מדווחת על ירידה חדה במכירות וברווח", 3, rule="earnings", dir=-1),
           ev("e", "aryt", "2026-11-18", "ארית עם הזמנה נוספת ממשרד הביטחון ב-27 מיליון שקל; הצבר מגיע ל-550 מיליון", 2, rule="contract"),
           ev("f", "aryt", "2026-11-18", "ארית תעשיות: הזמנה חדשה ממשרד הביטחון ב-27 מיליון שקל, הצבר ל-550 מיליון", 2, rule="contract"),
           ev("g", "aryt", "2026-03-01", "ארית ברבעון שיא", 4)]
n = scan.thesis_news(by_id["aryt"], events, archive, by_id, now)
assert [r["headline"] for r in n["own_recent"]] == [item["title"]] and n["own_recent"][0]["weight"] == 4, n["own_recent"]
assert len(n["own_earlier"]) == 2 and n["own_earlier"][0]["kind"] == "דוחות ותחזיות", n["own_earlier"]
assert [r["headline"] for r in n["general"]] == ["Israel raises its defense budget by 30 billion"] and n["general"][0]["dir"] == 1, n["general"]
f = scan.tidy_facts({"pe": 35.7, "fpe": 5878.1, "currency": "ILA"})
assert "fpe" not in f and f["pe"] == 35.7
assert scan.tidy_facts({"pe": 280.0, "fpe": 30.2, "currency": "USD"})["fpe"] == 30.2 and "fpe" not in scan.tidy_facts({"fpe": -376.6, "currency": "USD"})
fig = scan.thesis_figures({"marketCap": 1326848768, "pe": 5.27, "hi52": 72.99, "target": 22.44}, 11.22, "ILS")
assert fig == {"profit_multiple": 5.3, "analysts_target": 22.44, "market_value": "1.33 ₪ billion", "target_vs_price_pct": 100, "below_year_high_pct": 85}, fig
asked = []
scan.ask_model = lambda models, system, user, **k: asked.append((system, json.loads(user))) or {"score": 10, "summary": "ניתוח.", "bull": [], "bear": [], "watch": []}
analysis = {"aryt": {"summary": "ישן", "updatedAt": scan.iso(now), "source": "model", "v": 0}}
real, scan.llm_ready = scan.llm_ready, lambda: True
out = [{"id": "aryt", "price": 11.22, "currency": "ILS", "changePct": 2.52, "history": [{"t": "", "p": 13.02}, {"t": "", "p": 11.22}],
        "divs": [{"d": "2026-12-25", "a": 2.076, "k": 0.84053}]}]
ok = scan.daily_thesis(watch["stocks"][:1], out, events, [], analysis, now, {"aryt": ("ARYT.TA", [(t, c) for t, c in net])}, lambda: archive, {})
assert ok and analysis["aryt"]["v"] == scan.THESIS_V and analysis["aryt"]["summary"] == "ניתוח.", "one that late_retell asked for is written again the same day"
user = asked[0][1]
assert user["price_stats"]["change_1d_pct"] == 2.52 and user["price_stats"]["high_3m"] == 11.22, user["price_stats"]
assert user["dividends"] == [{"ex_day": "2026-12-25", "pct_of_price": 15.9}] and user["own_earlier"] and "recent_headlines" not in user
assert not scan.daily_thesis(watch["stocks"][:1], out, events, [], analysis, now, None, lambda: archive, {}) and len(asked) == 1, "once a day"
scan.llm_ready = real
print("7 ok: an analysis rests on the company's own reports")
print("ALL OK")
