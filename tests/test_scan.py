"""Offline check of the scanner logic with made-up data. Run: python tests/test_scan.py"""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
import shutil  # noqa: E402
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"   # tests never touch the real list
scan.fetch_commands = lambda offset: []
scan.DATA = tmp / "data.json"
scan.ANALYSIS = tmp / "analysis.json"
scan.STATE = tmp / "state.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.translate_he = lambda text: "תרגום: " + text[:20]          # the free translation service, faked
scan.fetch_fundamentals = lambda ticker: {"marketCap": 5e9, "pe": 20.5, "hi52": 9000 if ticker.endswith(".TA") else 150,
                                          "lo52": 5000 if ticker.endswith(".TA") else 80, "earnings": "2027-02-10"}


scan.fetch_bing = lambda q, lang: []        # the second news index and the ticker feeds, tested in part 8
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}                 # outside sources are faked in part 6; the rest of the tests never call them
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})   # the feeds and keyed sources are tested in test_sources.py
scan.fetch_halts = lambda: []
scan.YOUNG_MIN = scan.BASE_MIN   # the made-up 30-session prices below predate the young-listing habit; it is tested in part 12
scan.reddit_posts = lambda terms: None
scan.research.BARS = tmp / "bars.json"       # the evidence files and their price source, faked
scan.research.ARCHIVE = tmp / "archive.json"
scan.research.MODEL = tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: {"d": [f"2026-{m:02d}-{d:02d}" for m in (9, 10) for d in range(1, 29)],
                                             "o": [100.0] * 56, "h": [101.0] * 56, "l": [99.0] * 56, "c": [100.5] * 56, "v": [1000] * 56}


def n1(res):
    return len([f for f in res["forecasts"] if f.get("horizonDays", 1) == 1])

n_traded = sum(s.get("status") == "traded" for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"])
day1 = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)   # Monday, 13:00 in Israel
day2 = day1 + timedelta(days=1)


def bars(end, last):
    base = [100 + i * 0.2 for i in range(29)] + [last]
    day = end.replace(hour=0, minute=0)          # daily bars are stamped at the start of their day
    return [(day - timedelta(days=29 - i), v) for i, v in enumerate(base)]


def fake_prices(last_poli, last_ant, end):
    def f(ticker):
        if ticker.endswith(".TA"):
            return [(t, c * 100) for t, c in bars(end, last_poli)], "ILA"   # agorot, like Yahoo
        return bars(end, last_ant), "USD"
    return f


def fake_news(now):
    def f(query, lang):
        if query == "Anthropic":
            return [{"title": "Anthropic wins contract worth $2 billion with US agency", "source": "Reuters",
                     "url": "https://example.com/a", "at": now - timedelta(hours=2)},
                    {"title": "Anthropic beats estimates and raises guidance", "source": "Bloomberg",
                     "url": "https://example.com/b", "at": now - timedelta(hours=3)},
                    {"title": "Unrelated headline about cooking", "source": "Blog",
                     "url": "https://example.com/c", "at": now - timedelta(hours=1)}]
        if query == "בנק ישראל ריבית":
            return [{"title": "בנק ישראל הוריד את הריבית ב-0.25%", "source": "גלובס",
                     "url": "https://example.com/d", "at": now - timedelta(hours=1)}]
        return []
    return f


scan.fetch_sentiment = lambda sym: (40, 20)
scan.ask_model = lambda *args, **kw: None   # part 1: no language model, keyword rules only

# day 1
scan.fetch_prices = fake_prices(105.8, 106.0, day1)
scan.fetch_news = fake_news(day1)
res, msg = scan.run(day1)
st = {s["id"]: s for s in res["stocks"]}
assert abs(st["poli"]["price"] - 105.8) < 0.01, "agorot must be converted to shekels"
assert st["ant"]["forecast"]["dir"] == "up", st["ant"]["forecast"]
assert st["poli"]["forecast"]["dir"] in ("flat", "down")
assert "price" not in st["rafael"] and "forecast" not in st["rafael"]
titles = [e["title"] for e in res["updates"]]
assert "Unrelated headline about cooking" not in titles
assert any(e["important"] for e in res["updates"])
assert n1(res) == n_traded and len(res["forecasts"]) == 2 * n_traded and "הופעל" in msg and len(sent) == 1, "the first run sends one hello, not a flood"
n_events = len(res["updates"])

# same hour again: nothing new, no duplicate events or forecasts
res, msg = scan.run(day1 + timedelta(minutes=30))
assert len(res["updates"]) == n_events and n1(res) == n_traded

# a feed read whole: a name match no rule recognises is not kept while the model is away, and is offered again;
# one a rule recognises is kept like any searched headline; a backlog id handed over is remembered
t35 = day1 + timedelta(minutes=35)
amd = next(x for x in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"] if x["id"] == "amd")
def feed_items(*a, **k):
    mk = lambda title: scan.build_event(amd, {"title": title, "summary": "", "source": "PR Newswire", "url": "", "at": t35},
                                        scan.event_id("amd", title), "", "prnewswire", t35, scan.COMPANY_RULES, ["amd"], 0.9)
    return ([mk("AMD to present at an investor conference in January"), mk("AMD awarded contract worth $900 million by cloud provider")],
            ["backlog-id"], {"status": {"prnewswire": {"s": "ok", "items": 2, "new": 2}}}, {"prnewswire": {"s": "ok", "items": 2, "new": 2}})
scan.run(day1 + timedelta(minutes=32))            # the feeds are read on the wide scans: every third one
scan.extra_sources = feed_items
res, msg = scan.run(t35)
got = [e for e in res["updates"] if e.get("via") == "prnewswire"]
assert [e["rule"] for e in got] == ["contract"] and all("snippet" not in e for e in res["updates"]), got
saved = json.loads(scan.STATE.read_text(encoding="utf-8"))
assert "backlog-id" in saved["seen"] and got[0]["id"] in saved["seen"]
assert scan.event_id("amd", "AMD to present at an investor conference in January") not in saved["seen"], "unread: the next scan retries it"
assert res["meta"]["sources"]["more"]["prnewswire"]["new"] == 2 and saved["more"]["status"]["prnewswire"]["s"] == "ok"
rd = res["model"]["reader"]
assert rd["readToday"] == 0 and rd["lostToday"] == 0 and rd["cap"] == scan.MODEL_DAILY_CAP - scan.JUDGE_DAILY - scan.MODEL_RESERVE, rd   # the feed item waits; it is not given up
assert (rd["readCalls"], rd["backfillCalls"], rd["otherCalls"], rd["capTotal"]) == (0, 0, 0, scan.MODEL_DAILY_CAP) and rd["lostRepToday"] == 0, rd
assert set(saved["calls"]) == {"day"} and saved["calls"]["day"], saved["calls"]      # no model answered: nothing to count yet
n_events = len(res["updates"])
scan.extra_sources = lambda *a, **k: ([], [], {}, {})

# day 2: ANT rose 2%, so yesterday's "up" forecast is correct
scan.fetch_prices = fake_prices(105.9, 108.2, day2)
scan.fetch_news = lambda q, lang: []
res, msg = scan.run(day2)
f1 = [f for f in res["forecasts"] if f["id"] == "ant-2026-12-07"][0]
assert f1["outcome"] is None, "a forecast is not judged while the next session is still trading"
assert n1(res) == 2 * n_traded
res, msg = scan.run(day2 + timedelta(hours=12))             # after that session closed
f1 = [f for f in res["forecasts"] if f["id"] == "ant-2026-12-07"][0]
assert f1["outcome"] == "correct" and f1["priceAfter"] == 108.2, f1
pub = json.loads(scan.DATA.read_text(encoding="utf-8"))
assert "seen" not in pub and "tgOffset" not in pub, "bookkeeping must stay out of the file the site downloads"
assert "seen" in json.loads(scan.STATE.read_text(encoding="utf-8"))
json.loads(scan.DATA.read_text(encoding="utf-8"))
# every headline has a Hebrew version and an explanation; company facts arrive in shekels
assert all(e.get("titleHe") for e in pub["updates"]), [e["title"] for e in pub["updates"] if not e.get("titleHe")]
assert all(e.get("summary") for e in pub["updates"] if e["stockId"] != "macro")
poli = next(s for s in pub["stocks"] if s["id"] == "poli")
assert poli["fund"]["hi52"] == 90 and poli["fund"]["earnings"] == "2027-02-10", poli.get("fund")
assert pub["meta"]["telegram"] in ("no-token", "waiting-start", "connected")
print("rules-only checks passed")
print("ANT forecast:", st["ant"]["forecast"])
print("POLI forecast:", st["poli"]["forecast"])


# ---- part 2: with the language model (faked here) ----------------------------
import os  # noqa: E402
os.environ["GEMINI_API_KEY"] = "test"
scan.DATA = tmp / "data2.json"
scan.STATE = tmp / "state2.json"
scan.ANALYSIS = tmp / "analysis2.json"
calls = []


def fake_model(models, system, user, max_tokens=0):
    calls.append(system[:20])
    if system is scan.SEARCH_TERMS_SYSTEM:
        return {"queries": ["Claude AI model"], "aliases": ["Claude Opus", "stock"]}
    if system is scan.POSTMORTEM_SYSTEM:
        return {}
    if system is scan.DIGEST_SYSTEM:
        return {"text": "סיכום לדוגמה שכתב המודל."}
    if system is scan.THESIS_SYSTEM:
        return {"score": 35, "summary": "ניתוח לדוגמה.", "bull": ["א"], "bear": ["ב"], "watch": ["ג"]}
    items = []
    for it in json.loads(user):
        h = it["headline"]
        if "denies" in h:        # keyword rules would call this a positive deal
            items.append({"i": it["i"], "relevant": True, "type": "deal", "dir": -1, "weight": 3, "why": "העסקה הוכחשה.",
                          "he": "אנתרופיק מכחישה דיווח על שיחות רכישה", "effect": "ירידה קלה אם השוק ציפה לעסקה.",
                          "size": 1, "horizon": "days"})
        elif "Rafael Nadal" in h:  # same name, different subject
            items.append({"i": it["i"], "relevant": False, "type": "other", "dir": 0, "weight": 1, "reason": ""})
        elif it["company"] == "macro":
            items.append({"i": it["i"], "relevant": True, "type": "macro", "dir": 0, "weight": 4, "reason": "הנגיד רמז על הקלה.",
                          "effects": {"banks": -1, "ai": 1, "tech": 1, "defense": 0}})
        else:
            items.append({"i": it["i"], "relevant": True, "type": "other", "dir": 0, "weight": 1, "reason": "אזכור שגרתי."})
    return {"items": items}


def news2(query, lang):
    t = day1 - timedelta(hours=1)
    if query == "Anthropic":
        return [{"title": "Anthropic denies report of acquisition talks", "source": "Reuters", "url": "https://example.com/e", "at": t}]
    if query == "Rafael Advanced Defense Systems":
        return [{"title": "Rafael Nadal opens new academy", "source": "Reuters", "url": "https://example.com/f", "at": t}]
    if query == "בנק ישראל ריבית":   # phrasing no keyword rule covers
        return [{"title": "הנגיד: התנאים מבשילים להקלה מוניטרית", "source": "גלובס", "url": "https://example.com/g", "at": t}]
    return []


scan.ask_model = fake_model
scan.fetch_news = news2
scan.fetch_prices = fake_prices(105.8, 106.0, day1)
res, msg = scan.run(day1)
ev = {e["title"]: e for e in res["updates"]}
assert ev["Anthropic denies report of acquisition talks"]["dir"] == -1
assert ev["Anthropic denies report of acquisition talks"]["classifiedBy"] == "model"
den = ev["Anthropic denies report of acquisition talks"]
assert den["titleHe"].startswith("אנתרופיק") and den["effect"] and den["summary"] == "העסקה הוכחשה." and den["size"] == 1
assert den["expect"] == {"src": "model", "size": 1, "horizon": "days"}, den.get("expect")
assert not any("Nadal" in t for t in ev), "irrelevant headline must be dropped"
macro = ev["הנגיד: התנאים מבשילים להקלה מוניטרית"]
assert macro["effects"]["banks"] == -1 and macro["important"]
st = {s["id"]: s for s in res["stocks"]}
assert st["poli"]["forecast"]["score"] < 0 < 1, st["poli"]["forecast"]
assert sum("thesis" in s for s in res["stocks"]) == min(len(res["stocks"]), scan.THESIS_MAX_PER_RUN)
for k in range(1, 8):                                # the next runs finish the companies left over
    res, msg = scan.run(day1 + timedelta(minutes=5 * k))
    if all("thesis" in s for s in res["stocks"]):
        break
assert all("thesis" in s and s["thesis"]["source"] == "model" for s in res["stocks"])
res, msg = scan.run(day1 + timedelta(minutes=45))        # a wide scan re-reads stored headlines once
watched = (scan.CLASSIFY_SYSTEM[:20], scan.THESIS_SYSTEM[:20])
n_calls = len([c for c in calls if c in watched])
res, msg = scan.run(day1 + timedelta(minutes=50))
assert len([c for c in calls if c in watched]) == n_calls, "rejected headlines and today's analysis must not be sent to the model again"

# a fresh analysis written by Claude is not overwritten by the free model
an = json.loads(scan.ANALYSIS.read_text(encoding="utf-8"))
an["ant"] = dict(an["ant"], source="claude", summary="ניתוח של Claude")
scan.ANALYSIS.write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")
res, msg = scan.run(day2)
st = {s["id"]: s for s in res["stocks"]}
assert st["ant"]["thesis"]["summary"] == "ניתוח של Claude" and st["poli"]["thesis"]["updatedAt"].startswith("2026-12-08")

# without the rules fallback the same denial would have been read as positive
r = scan.match_rule("Anthropic to acquire coding startup", scan.COMPANY_RULES, ["anthropic"])
assert r and r["type"] == "deal" and r["dir"] == 1

# headlines the keyword rules used to misread
M = scan.COMPANY_RULES
assert scan.match_rule("Cathie Wood Buys Tesla Stock After SpaceX Merger Talks Collapse — Ark Sells Nvidia, Adds AMD Shares", M, ["amd"]) is None
r = scan.match_rule("למרות הדיווחים על פריצת דרך: אל על דוחה את החזרה לדובאי לפברואר", M, ["אל על"])
assert r and r["dir"] == -1, r
assert scan.match_rule("Nourished by Time and more write open letter to Pioneer Works following Palantir party", M, ["palantir"]) is None
assert scan.match_rule("Mizuho Reiterates Outperform Rating on AeroVironment (AVAV)", M, ["aerovironment"])["weight"] == 1
assert scan.match_rule("AeroVironment deep dive: Strong backlog drive outlook upgrades", M, ["aerovironment"]) is None
assert scan.match_rule("Piper Sandler raises Palantir price target to $231, maintains Overweight", M, ["palantir"])["weight"] == 2
r = scan.match_rule("AMD Acquires Poland-Based Robot Simulation Firm Robotec.ai", M, ["amd"])
assert r and r["type"] == "deal"
assert scan.match_rule("Amodei backs a conditional global pause on AI", M, ["anthropic"], ["Dario Amodei"])["dir"] == -1

# the same story from several outlets is one story
evs = [{"id": "a", "stockId": "ant", "at": "2026-12-09T08:00:00Z", "title": "Anthropic bars Claude use for new methods to break encryption"},
       {"id": "b", "stockId": "ant", "at": "2026-12-09T09:00:00Z", "title": "Anthropic restricts Claude AI models from being used to break cryptography"},
       {"id": "c", "stockId": "ant", "at": "2026-12-09T10:00:00Z", "title": "Anthropic to prohibit using Claude for work on breaking cryptography"},
       {"id": "d", "stockId": "ant", "at": "2026-12-09T11:00:00Z", "title": "Claude helped find dwarf planet candidate"}]
scan.group_stories(evs, {"ant": ["anthropic", "claude"]})
assert evs[2]["story"] == evs[1]["story"] and evs[3]["story"] == "d", [e["story"] for e in evs]
print("model checks passed")


# ---- part 3: leader statements, unexplained moves, learning, Telegram commands -------------
scan.ask_model = lambda *a, **k: None
os.environ.pop("GEMINI_API_KEY", None)
scan.DATA = tmp / "data3.json"
scan.STATE = tmp / "state3.json"
scan.STATE.write_text('{"seen": ["earlier"]}')            # not a first run
scan.ANALYSIS = tmp / "analysis3.json"
sent.clear()
t0 = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def news3(query, lang):
    if query == "Dario Amodei":   # found only through the leader search
        return [{"title": "Amodei backs a conditional global pause on AI development in post on X", "source": "Reuters",
                 "url": "https://example.com/x", "at": t0 - timedelta(hours=1)}]
    return []


scan.fetch_news = news3
scan.fetch_prices = fake_prices(105.8, 106.0, t0)
res, msg = scan.run(t0)
ev = [e for e in res["updates"] if e["stockId"] == "ant"]
assert ev and ev[0]["type"] == "statement" and ev[0]["dir"] == -1 and ev[0]["important"], ev
assert "Amodei" in msg, "a leader statement must reach the alert"
assert res["lessons"][0]["id"] == "l-2026-12-07-leader-statement"

# a 5% drop with no stored reason is flagged, then explained by a boosted search, which becomes a lesson
scan.DATA = tmp / "data4.json"
scan.STATE = tmp / "state4.json"
scan.STATE.write_text('{"seen": ["earlier"]}')            # not a first run
sent.clear()
scan.fetch_news = lambda q, lang: []


def drop(ticker):
    b = bars(t0, 106.0)
    b[-1] = (b[-1][0], b[-2][1] * 0.95) if ticker == "KTOS" else b[-1]
    return b, "USD", [(t0 - timedelta(minutes=15 * i), 100.0) for i in range(5)][::-1]


scan.fetch_prices = drop
res, msg = scan.run(t0)
assert any(u["stockId"] == "ktos" for u in res["unexplained"]) and "לא נמצאה סיבה" in msg
assert next(s for s in res["stocks"] if s["id"] == "ktos")["intraday"], "intraday bars must be stored"


def late(query, lang):
    if query == "Kratos Defense & Security Solutions stock falls":
        return [{"title": "Kratos shares fall after Pentagon probe into drone contract", "source": "Reuters",
                 "url": "https://example.com/k", "at": t0}]
    return []


scan.fetch_news = late
res, msg = scan.run(t0 + timedelta(minutes=10))     # not a "full" scan, but the open move forces the wider search
u = next(u for u in res["unexplained"] if u["stockId"] == "ktos")
assert u.get("explainedBy"), u
assert res["lessons"][0]["stockId"] == "ktos" and "stock falls" in res["learnedQueries"]["ktos"][0]

# learned weights: a signal type that keeps missing counts for less, one that keeps hitting counts for more
assert scan.learned_mult({}, "deal") == 1.0
assert 0.7 < scan.learned_mult({"deal": {"n": 3, "ok": 0}}, "deal") < 0.85, "three misses say little"
assert scan.learned_mult({"deal": {"n": 10, "ok": 2}}, "deal") < 0.75
assert scan.learned_mult({"deal": {"n": 10, "ok": 8}}, "deal") > 1.25
assert scan.learned_mult({"deal": {"n": 200, "ok": 20}}, "deal") < 0.25, "a signal that keeps missing fades out; no floor keeps it alive"

# Telegram: add, remove, list
scan.DATA = tmp / "data5.json"
scan.STATE = tmp / "state5.json"
scan.fetch_commands = lambda offset: [] if offset >= 3 else [(1, "/add NVIDIA"), (2, "/remove Karman"), (3, "/list")]
scan.fetch_symbol = lambda name: {"symbol": "NVDA", "name": "NVIDIA Corporation", "exchange": "NASDAQ"}
scan.fetch_news = lambda q, lang: []
scan.fetch_prices = fake_prices(105.8, 106.0, t0)
res, msg = scan.run(t0)
wl = json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]
ids = [s["id"] for s in wl]
assert "nvda" in ids and "krmn" not in ids and res["tgOffset"] == 3
assert any(s["id"] == "nvda" and "price" in s for s in res["stocks"])
res, msg = scan.run(t0 + timedelta(minutes=10))
assert [s["id"] for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]] == ids, "commands must not repeat"
print("learning checks passed")


# ---- part 4: the scanner improves its own settings and writes its own lessons ---------------
st = {"id": "x", "name": "X", "category": "tech"}
days = [t0 - timedelta(days=60 - i) for i in range(60)]
closes = [(d, 100 * 1.01 ** i) for i, d in enumerate(days)]                      # rises 1% every day
evs = [{"stockId": "x", "at": scan.iso(d + timedelta(hours=10)), "dir": 1, "weight": 4, "quality": 1.0,
        "rule": "contract", "label": "c", "title": "t"} for d in days]
calls, hits, n_days = scan.backtest(dict(scan.DEFAULT_PARAMS), [(st, closes)], evs, {})
assert calls > 30 and hits == calls, (calls, hits)                                  # a good signal replays as correct
evs_bad = [dict(e, dir=-1) for e in evs]
calls, hits, _ = scan.backtest(dict(scan.DEFAULT_PARAMS), [(st, closes)], evs_bad, {})
assert calls > 30 and hits == 0                                                     # a wrong one replays as wrong

real_backtest = scan.backtest
scan.backtest = lambda params, hist, events, weights: (60, 42, 500) if params["threshold"] == 2.0 else (60, 30, 500)
ls = []
new, info = scan.tune(dict(scan.DEFAULT_PARAMS), [(st, closes)], evs, {}, ls, t0)
assert new["threshold"] == 2.0 and info["acc"] == 70 and ls and ls[0]["auto"], (new, info, ls)
scan.backtest = lambda params, hist, events, weights: (60, 32, 500) if params["threshold"] == 2.0 else (60, 30, 500)
new, info = scan.tune(dict(scan.DEFAULT_PARAMS), [(st, closes)], evs, {}, [], t0)
assert new == scan.DEFAULT_PARAMS, "a small edge must not change the settings"
scan.backtest = lambda params, hist, events, weights: (12, 12, 500) if params["threshold"] == 2.0 else (60, 30, 500)
new, info = scan.tune(dict(scan.DEFAULT_PARAMS), [(st, closes)], evs, {}, [], t0)
assert new == scan.DEFAULT_PARAMS, "too few cases must not change the settings"
scan.backtest = real_backtest

ls, w = [], {"deal": {"n": 10, "ok": 2}, "contract": {"n": 3, "ok": 3}}
scan.weight_lessons(w, ls, t0)
assert len(ls) == 1 and "נמוך" in ls[0]["title"] and w["deal"]["band"] == "low"
scan.weight_lessons(w, ls, t0)
assert len(ls) == 1, "the same lesson is not written twice"

fc = [{"dir": "up", "confidence": 65, "outcome": "wrong"}] * 8 + [{"dir": "up", "confidence": 65, "outcome": "correct"}] * 3 \
   + [{"dir": "down", "confidence": 45, "outcome": "correct"}] * 5 + [{"dir": "down", "confidence": 45, "outcome": "wrong"}] * 2
ls, m = [], {}
assert scan.calibrate(fc, m, ls, t0) == 55 and ls and scan.make_forecast(8, [], None, t0, 55)["confidence"] == 55
# one story reported by many outlets counts once, not many times
one = [dict(evs[-1], at=scan.iso(t0 - timedelta(hours=2)))]
many = one * 8
s1 = scan.score_stock(st, one, None, None, None, t0)[0]
s8 = scan.score_stock(st, many, None, None, None, t0)[0]
assert s1 < s8 < 1.5 * s1, (s1, s8)
print("self-improvement checks passed")


# ---- part 5: the scanner measures how prices really reacted to each kind of news -------------
scan.REACT.clear()
react = {}
mon = datetime(2026, 11, 2, tzinfo=timezone.utc)
days_ = [mon + timedelta(days=i) for i in range(40) if (mon + timedelta(days=i)).weekday() < 5]
closes = []
price = 100.0
evs = []
for i, d in enumerate(days_):
    if i % 3 == 1:   # a contract story in the morning, and the stock beats the market by 2% that day
        evs.append({"id": f"c{i}", "stockId": "x", "at": scan.iso(d + timedelta(hours=13)), "rule": "contract",
                    "dir": 1, "source": "Reuters", "classifiedBy": "model", "title": "t"})
        price *= 1.02
    closes.append((d, price))
bench = {"^GSPC": {d.date().isoformat(): 100.0 for d in days_}}
now5 = days_[-1] + timedelta(hours=23)
scan.update_reactions(evs, {"x": ("X", closes)}, bench, react, now5)
st = react["byType"]["contract"]
assert st["n"] == len(evs) and st["hit"] == st["n"] and abs(st["sum"] / st["n"] - 2.0) < 0.05, st
n_before = st["n"]
scan.update_reactions(evs, {"x": ("X", closes)}, bench, react, now5)
assert react["byType"]["contract"]["n"] == n_before, "a reaction is counted once"
scan.REACT.update(react)
# the +2% came on the announcement day and nothing followed: a call made the next morning has nothing left
# to catch, so this kind of news earns no extra weight in forecasts, however reliable the first reaction is
assert react["byTypeC"]["contract"]["hit"] == 0 and scan.reaction_mult("x", "contract") == 1.0, react.get("byTypeC")
ex = scan.expectation({"stockId": "x", "rule": "contract", "dir": 1})
assert ex["src"] == "learned" and ex["hit"] == 100 and abs(ex["avg"] - 2.0) < 0.05, ex
# a kind of news that keeps being followed by the opposite move loses weight
bad = {"byType": {"deal": {"n": 40, "dir": 30, "hit": 6, "opp": 20, "sum": -21.0, "abs": 40.0}},
       "byTypeC": {"deal": {"n": 30, "dir": 30, "hit": 6, "opp": 24, "sum": -15.0, "abs": 30.0},
                   "contract": {"n": 30, "dir": 30, "hit": 24, "opp": 6, "sum": 15.0, "abs": 30.0},
                   "product": {"n": 3, "dir": 3, "hit": 0, "opp": 3, "sum": -2.0, "abs": 2.0}}}
scan.REACT.clear()
scan.REACT.update(bad)
assert scan.reaction_mult("y", "deal") < 0.7 and scan.reaction_mult("y", "contract") > 1.3
assert scan.reaction_mult("y", "product") == 1.0, "three cases do not move the weight"
assert scan.hit_rate({"n": 50, "hit": 0, "opp": 0})[0] == 0.5, "news without a direction says nothing about direction"
lessons = []
scan.reaction_lessons(lessons, now5)
assert lessons and "פחות מהצפוי" in lessons[0]["title"], lessons
# a kind hovering at the line does not write its lesson again, and a newer count replaces the older lesson
scan.REACT.clear()
scan.REACT.update({"byType": {"deal": {"n": 40, "dir": 36, "hit": 23, "opp": 13, "sum": 20.0, "abs": 40.0}}})     # 64%
lessons = []
scan.reaction_lessons(lessons, now5)
assert [x["id"] for x in lessons] == ["l-react-deal-strong-36"] and scan.REACT["bands"]["deal"] == "strong"
scan.REACT["byType"]["deal"].update(hit=23, opp=15)                                                                  # 60.5%: still strong
scan.reaction_lessons(lessons, now5)
assert scan.REACT["bands"]["deal"] == "strong" and len(lessons) == 1
scan.REACT["byType"]["deal"].update(hit=25, opp=15)                                                                  # 62.5%: no second lesson
scan.reaction_lessons(lessons, now5)
assert len(lessons) == 1, [x["id"] for x in lessons]
scan.REACT["byType"]["deal"].update(hit=20, opp=20)                                                                  # 50%: clearly mid now
scan.reaction_lessons(lessons, now5)
assert scan.REACT["bands"]["deal"] == "mid" and len(lessons) == 1
scan.REACT["byType"]["deal"].update(hit=30, opp=15)                                                                  # 67%: strong again, one lesson
scan.reaction_lessons(lessons, now5)
assert [x["id"] for x in lessons] == ["l-react-deal-strong-45"], [x["id"] for x in lessons]
scan.REACT.clear()
print("reaction checks passed")


# ---- part 6: official filings, Reddit spikes, earnings alerts, weekly report ---------------
FORM4 = """<?xml version="1.0"?><ownershipDocument><aff10b5One>0</aff10b5One>
<reportingOwner><reportingOwnerId><rptOwnerName>SU LISA T</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>Chair &amp; CEO</officerTitle></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable><nonDerivativeTransaction><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>10000</value></transactionShares><transactionPricePerShare><value>150.5</value></transactionPricePerShare></transactionAmounts>
</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
t4 = scan.parse_form4(FORM4)
assert t4["owner"] == "Su Lisa T" and t4["role"] == "Chair & CEO" and t4["buy"] == 1_505_000 and not t4["plan"], t4
now6 = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
scan.fetch_sec_filings = lambda cik: [
    {"accessionNumber": "0000002488-26-000101", "filingDate": "2026-12-09", "acceptanceDateTime": "2026-12-09T13:05:00.000Z",
     "form": "4", "primaryDocument": "xslF345X05/wk-form4.xml", "items": ""},
    {"accessionNumber": "0000002488-26-000100", "filingDate": "2026-12-08", "acceptanceDateTime": "2026-12-08T21:10:00.000Z",
     "form": "8-K", "primaryDocument": "d8k.htm", "items": "5.02,9.01"},
    {"accessionNumber": "0000002488-26-000090", "filingDate": "2026-11-20", "acceptanceDateTime": "2026-11-20T21:10:00.000Z",
     "form": "8-K", "primaryDocument": "d8k.htm", "items": "2.02"}]
scan.fetch_form4 = lambda cik, f: t4
amd = {"id": "amd", "name": "AMD", "nameEn": "Advanced Micro Devices", "ticker": "AMD"}
evs = scan.sec_events(amd, 2488, set(), now6)
assert len(evs) == 2, evs
buy = next(e for e in evs if e["rule"] == "insider")
assert buy["dir"] == 1 and buy["important"] and "1.5 מיליון דולר" in buy["titleHe"] and buy["quality"] == 1.0, buy
k8 = next(e for e in evs if e["source"] == "SEC 8-K")
assert "שינוי בהנהלה" in k8["titleHe"], k8

posts = [{"title": "AMD calls printing, to the moon", "selftext": ""}] * 12 + [{"title": "PLTR puts", "selftext": ""}]
c = scan.reddit_counts(posts, [{"id": "amd", "display": "AMD", "nameEn": "Advanced Micro Devices"},
                               {"id": "pltr", "display": "PLTR", "nameEn": "Palantir Technologies"}])
assert c["amd"] == {"count": 12, "bull": 12, "bear": 0} and c["pltr"]["count"] == 1 and c["pltr"]["bear"] == 1, c

# a full run: Reddit spike against a quiet baseline, an earnings preview the evening before, the weekly report on Saturday
scan.DATA = tmp / "data6.json"
scan.STATE = tmp / "state6.json"
sat = datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc)          # Saturday 21:00 in Israel
quiet = {"amd": {"days": {"2026-12-09": 2, "2026-12-10": 3, "2026-12-11": 2}}}
scan.STATE.write_text(json.dumps({"seen": ["x"], "reddit": quiet, "scanN": 0}), encoding="utf-8")
scan.sec_ciks = lambda: {"AMD": 2488}
scan.fetch_sec_filings = lambda cik: []
scan.reddit_posts = lambda terms: posts
scan.fetch_fundamentals = lambda ticker: {"earnings": "2026-12-13", "epsEst": 1.21, "revEst": 9.5e9, "hi52": 150, "lo52": 80}
scan.fetch_news = lambda q, lang: []
scan.fetch_prices = fake_prices(105.8, 106.0, sat)
sent.clear()
res, msg = scan.run(sat)
spike = [e for e in res["updates"] if e["rule"] == "social"]
assert spike and spike[0]["stockId"] == "amd" and spike[0]["dir"] == 1, spike
assert next(s for s in res["stocks"] if s["id"] == "amd")["reddit"]["count"] == 12
assert "דוחות מחר" in msg and "1.21" in msg, msg
assert "סיכום שבועי" in msg and res["weeklySent"]
assert json.loads(scan.DATA.read_text(encoding="utf-8"))["meta"]["sources"]["sec"] == "ok"
res, msg = scan.run(sat + timedelta(minutes=5))
assert "סיכום שבועי" not in (msg or "") and "דוחות מחר" not in (msg or ""), "each alert once"
print("sources checks passed")

scan.DATA = tmp / "data7.json"
scan.STATE = tmp / "state7.json"
scan.STATE.write_text(json.dumps({"seen": ["x"], "scanN": 0}), encoding="utf-8")
scan.fetch_fundamentals = lambda ticker: {"earnings": "2026-12-10"}
scan.reddit_posts = lambda terms: None
res, msg = scan.run(sat)
assert "סיכום דוחות" in msg, msg
note = next(s for s in res["stocks"] if s["id"] == "amd")["earningsNote"]
assert note["kind"] == "post" and isinstance(note["move"], float), note
print("earnings recap checks passed")

scan.DATA = tmp / "data8.json"
scan.STATE = tmp / "state8.json"
calm = {"days": {"2026-12-09": 5.0, "2026-12-10": 6.0, "2026-12-11": 4.0}}
scan.STATE.write_text(json.dumps({"seen": ["x"], "scanN": 0, "social": {"amd": calm}}), encoding="utf-8")
scan.fetch_sentiment = lambda sym: (60, 20, 40.0, 15, 2) if sym == "AMD" else (10, 6, 5.0, 3, 3)
res, msg = scan.run(sat)
soc = [e for e in res["updates"] if e["rule"] == "social" and e["source"] == "Stocktwits"]
assert len(soc) == 1 and soc[0]["stockId"] == "amd" and soc[0]["dir"] == 1 and soc[0]["important"], soc
assert next(s for s in res["stocks"] if s["id"] == "amd")["social"]["rate"] == 40.0
print("social checks passed")


# ---- part 7: actions from the site's buttons, price alerts, muted stocks, the model's digest ------
import base64  # noqa: E402
code = base64.urlsafe_b64encode("בנק לאומי".encode()).decode().rstrip("=")
assert scan.deep_link("add_" + code) == "/add בנק לאומי"
assert scan.deep_link("pa_amd_u_450p5") == "/alert amd above 450.5"
assert scan.deep_link("mute_pltr") == "/mute pltr" and scan.deep_link("rm_elal") == "/remove elal"
assert scan.deep_link("nonsense") == ""
scan.DATA = tmp / "data9.json"
scan.STATE = tmp / "state9.json"
scan.STATE.write_text(json.dumps({"seen": ["x"], "scanN": 0}), encoding="utf-8")
scan.fetch_sentiment = lambda sym: (40, 20)
_real_bot_name = scan.bot_name
scan.bot_name = lambda state, today: "test_bot"
scan.fetch_commands = lambda offset: [] if offset >= 2 else [(1, "/start pa_amd_u_100"), (2, "/start mute_pltr")]
sent.clear()
res, msg = scan.run(sat)
wl = {s["id"]: s for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]}
assert wl["pltr"].get("muted") is True
assert "AMD</b> עלתה מעל \u200e100" in msg, msg                      # price 106 is above 100: fires at once, and only once
assert not wl["amd"].get("alerts"), wl["amd"]
pub = json.loads(scan.DATA.read_text(encoding="utf-8"))
assert pub["meta"]["bot"] == "test_bot" and next(s for s in pub["stocks"] if s["id"] == "pltr")["muted"]
scan.fetch_commands = lambda offset: []
print("actions checks passed")


# ---- part 8: wider search, late finds, post-mortems of confident misses -----------------------
scan.DATA = tmp / "data10.json"
scan.STATE = tmp / "state10.json"
scan.STATE.write_text(json.dumps({"seen": ["x"], "scanN": 0}), encoding="utf-8")
scan.fetch_news = lambda q, lang: []
scan.fetch_bing = lambda q, lang: [{"title": "Elbit Systems wins $1.2 billion contract from European customer", "source": "Reuters",
                                    "url": "https://example.com/eb", "at": sat - timedelta(hours=6)}] if "אלביט" in q or "Elbit" in q else []
scan.fetch_yahoo = lambda t: [{"title": "Palantir (PLTR) wins Army contract", "source": "Yahoo Finance", "url": "https://example.com/p",
                               "at": sat - timedelta(minutes=20)}] if t == "PLTR" else []
res, msg = scan.run(sat)
eb = [e for e in res["updates"] if e["stockId"] == "eslt" and "1.2 billion" in e["title"]]
assert eb and eb[0]["via"] == "bing" and eb[0]["important"], eb
assert any(e["stockId"] == "pltr" and e["via"] == "yahoo" for e in res["updates"])
late = [x for x in res["lessons"] if x["id"].startswith("l-late-")]
assert late and late[0]["sig"] == 2 and late[0]["cat"] == "search", late
pub = json.loads(scan.DATA.read_text(encoding="utf-8"))
assert pub["search"]["engines"]["bing"]["new"] >= 1 and pub["search"]["found"] is None and "lagN" not in pub["search"], pub["search"]

# a query that keeps finding nothing is tried less often
qs = scan.queries_for({"id": "x", "name": "X", "queries": ["a", "b"]}, True, [], (), {"x|b": [40, 0]}, scan_n=4)
assert qs == ["a", "X CEO", 'מנכ"ל X'], qs

# a confident miss is examined and writes a significant lesson; the misleading signal is weighed down for that
# stock only when several misses agree, because one miss is not evidence
scan.ADJ.clear()
scan.ADJ_VOTES.clear()
lessons = []
f = {"id": "amd-2026-12-10", "stockId": "amd", "at": scan.iso(sat - timedelta(days=1)), "dir": "up", "confidence": 64,
     "priceAt": 100.0, "priceAfter": 94.0, "outcome": "wrong", "resolvedAt": scan.iso(sat), "horizonDays": 1, "signal": "contract"}
scan.post_mortems([f], [], {"amd": {"name": "AMD"}}, lessons, sat)
assert lessons and lessons[0]["cat"] == "miss" and lessons[0]["sig"] == 3 and not scan.ADJ, (lessons, scan.ADJ)
assert scan.ADJ_VOTES == {"amd|contract": -1} and "החטאה אחת אינה ראיה" in lessons[0]["fix"]
for k in (11, 12):
    scan.post_mortems([dict(f, id=f"amd-2026-12-{k}")], [], {"amd": {"name": "AMD"}}, lessons, sat)
assert scan.ADJ["amd"]["contract"] == 0.85 and scan.ADJ_VOTES["amd|contract"] == 0 and len(lessons) == 3, (scan.ADJ, scan.ADJ_VOTES)
scan.ADJ.clear()
scan.ADJ_VOTES.clear()
print("search and post-mortem checks passed")


# ---- part 9: readable Telegram messages -------------------------------------------------------
assert scan.clean_he("עלולה להוجא כספים מאנווידיה ואמודאי") == "עלולה להוא כספים מאנבידיה ואמודיי"
assert scan.bare_title("Indian shares open flat after Fed rate hike - Reuters", "Reuters") == "Indian shares open flat after Fed rate hike"
assert scan.clip("מילה " * 100, 30).endswith("…") and len(scan.clip("מילה " * 100, 30)) <= 31
assert scan.rtl("Nscale מקפיאה\n+5%").split("\n")[1].startswith(scan.RLM), "every line must start right-to-left"
assert scan.esc("<b>&") == "&lt;b&gt;&amp;"
sent.clear()
blocks = [f"<b>התראה {i}</b>\n" + "טקסט " * 300 for i in range(5)]
assert scan.send_all(blocks) == [] and len(sent) > 1 and all(len(m) <= scan.TG_MAX for m in sent)
assert all(m.count("<b>") == m.count("</b>") for m in sent), "an alert must never be split in the middle"
print("telegram format checks passed")


# ---- part 10: the daily improvement report and the paper portfolio --------------------------
scan.DATA = tmp / "data10.json"
scan.STATE = tmp / "state10.json"
scan.ANALYSIS = tmp / "analysis10.json"
scan.ask_model = lambda *args, **kw: None
scan.fetch_news = lambda q, lang: []
d1 = datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc)
scan.fetch_prices = fake_prices(105.8, 106.0, d1)
scan.run(d1)
scan.fetch_prices = fake_prices(106.9, 108.2, d1 + timedelta(days=1))
scan.run(d1 + timedelta(days=1))
sent.clear()
res, msg = scan.run(d1 + timedelta(days=1, hours=9))          # 22:00 in Israel
assert msg and "שיפור יומי" in msg and "מטרה למחר" in msg and "כללים נאיביים" in msg, msg
pub = json.loads(scan.DATA.read_text(encoding="utf-8"))
k = pub["kpi"][-1]
assert k["n"] >= 1 and "baseUp" in k and "edge" in k, k
assert pub["paper"]["strategies"]["hold"]["name"] and not pub["paper"]["judging"]
assert "paper" not in pub or "orders" not in pub["paper"], "the simulator's bookkeeping stays private"
assert "paper" in json.loads(scan.STATE.read_text(encoding="utf-8"))
assert all("chg" in f for f in pub["forecasts"]), "each forecast keeps the day's move, for the naive baseline"
assert scan.classify_allowance(datetime(2026, 12, 14, 22, 30, tzinfo=timezone.utc)) <= scan.MODEL_DAILY_CAP - scan.MODEL_RESERVE
assert scan.classify_allowance(datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc)) < 40
print("improvement report checks passed")


# ---- part 11: a daily series that arrives without the last finished session ----------------
# Seen live on Tel Aviv stocks: before the open, the feed's last daily bar was two sessions old. Calls were
# then priced from that old close and "judged" against a session that had ended before they were made.
TA = scan.IL
def tb(day, price):
    return (datetime(2026, 12, day, tzinfo=TA), price)
full = [tb(7, 72.9), tb(8, 74.13), tb(9, 73.1), tb(10, 73.79)]
holed = full[:-1]                                           # Friday 09:00: Thursday's bar is missing
m = scan.merge_bars(holed, [], {"2026-12-09": 73.1, "2026-12-10": 73.79})
assert [t.day for t, _ in m] == [7, 8, 9, 10] and m[-1][1] == 73.79, "a bar seen by an earlier scan fills the hole"
m = scan.merge_bars(holed, [(datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc), 73.6),
                            (datetime(2026, 12, 10, 15, 15, tzinfo=timezone.utc), 73.8)], {})
assert m[-1][0].day == 10 and m[-1][1] == 73.8, "otherwise the 15-minute series does"
assert scan.merge_bars(full, [], {"2026-12-10": 1.0}) == full, "a bar the feed has is never overridden"

try:                                                         # the price feed stamps its bars with pytz zones
    import pytz
    ptz = pytz.timezone("Asia/Jerusalem")
    pfull = [(ptz.localize(datetime(2026, 12, d)), c) for d, c in ((7, 72.9), (8, 74.13), (9, 73.1))]
    m = scan.merge_bars(pfull, [(datetime(2026, 12, 10, 15, 15, tzinfo=timezone.utc), 73.8)], {"2026-12-08": 1.0})
    assert [(t.day, t.utcoffset()) for t, _ in m] == [(d, timedelta(hours=2)) for d in (7, 8, 9, 10)] and m[-1][1] == 73.8, m
    assert scan.judge_window({"at": "2026-12-10T07:00:00Z", "barDate": "2026-12-08", "priceAt": 74.13, "horizonDays": 1},
                             m, ".TA", datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc))[2:] == (73.8, "2026-12-10")
except ImportError:
    pass

fri9 = datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)   # Friday 09:00 in Israel, before the open
call = {"id": "poli-2026-12-11", "stockId": "poli", "at": scan.iso(fri9), "dir": "up", "confidence": 60, "horizonDays": 1,
        "priceAt": 73.1, "barDate": "2026-12-09", "outcome": None, "signal": "macro"}      # recorded from the old bar
both = full + [tb(11, 74.25)]
assert scan.judge_window(dict(call), both, ".TA", fri9 + timedelta(hours=2)) is None, "Thursday is not the target: it ended before the call"
ref, ref_day, price, target = scan.judge_window(dict(call), both, ".TA", fri9 + timedelta(hours=10))
assert (ref, ref_day, price, target) == (73.79, "2026-12-10", 74.25, "2026-12-11"), (ref, ref_day, price, target)
fs11 = [dict(call), dict(call, id="poli-2026-12-10b", at=scan.iso(fri9 - timedelta(hours=3)), dir="down")]
w11 = {}
scan.resolve_forecasts(fs11, {"poli": (74.25, both[-1][0])}, fri9 + timedelta(hours=10), w11, {"poli": (".TA", both)})
assert len(fs11) == 1 and fs11[0]["id"] == "poli-2026-12-11", "one judged call per stock and target session: the latest"
assert fs11[0]["outcome"] == "correct" and fs11[0]["priceAt"] == 73.79 and fs11[0]["chg"] == round((73.79 / 73.1 - 1) * 100, 2)
assert w11 == {"macro": {"n": 1, "ok": 1}}, w11

# a call recorded mid-session keeps its own live price as the reference and targets the next session
mid = dict(call, id="poli-mid", at="2026-12-09T10:29:00Z", priceAt=73.4, barDate="2026-12-09")
ref, ref_day, price, target = scan.judge_window(mid, both, ".TA", fri9)
assert (ref, target) == (73.4, "2026-12-10")

# the repair: verdicts given by the old rule are replaced, and a lesson that rested on one is withdrawn
old = [dict(call, outcome="wrong", priceAfter=73.0, resolvedAt="2026-12-11T08:40:00Z"),
       dict(call, id="poli-2026-12-10", at="2026-12-10T07:00:00Z", priceAt=74.13, barDate="2026-12-08", outcome="wrong",
            priceAfter=73.1, resolvedAt="2026-12-10T08:45:00Z")]
ls11 = [{"id": "l-miss-poli-2026-12-10", "stockId": "poli", "at": "2026-12-10T08:45:00Z", "title": "x"}]
scan.ADJ.clear(); scan.ADJ.update({"poli": {"macro": 0.85}})
w11 = {"macro": {"n": 2, "ok": 0, "band": "mid"}}
n_ch, n_dup, n_gone = scan.rejudge(old, {"poli": (".TA", both)}, w11, ls11, fri9 + timedelta(hours=10))
assert (n_ch, n_dup, n_gone) == (2, 0, 1) and not ls11 and "poli" not in scan.ADJ, (n_ch, n_dup, n_gone)
assert [f["outcome"] for f in old] == ["correct", "correct"] and old[1]["priceAt"] == 73.1 and old[1]["priceAfter"] == 73.79
assert w11 == {"macro": {"n": 2, "ok": 2, "band": "mid"}}, w11
print("judging checks passed")

# the same through a whole scan: Thursday's bar is seen on Thursday, missing on Friday morning
scan.DATA = tmp / "data11.json"
scan.STATE = tmp / "state11.json"
scan.ANALYSIS = tmp / "analysis11.json"
thu = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc)
scan.fetch_prices = fake_prices(110.0, 106.0, thu)
scan.run(thu)
def holed_prices(ticker):
    series, cur = fake_prices(110.0, 106.0, thu)(ticker)
    return series[:-1], cur
scan.fetch_prices = holed_prices
res, _ = scan.run(thu + timedelta(hours=15, minutes=5))                 # Friday 09:05 in Israel
f11 = [f for f in res["forecasts"] if f["id"] == "poli-2026-12-18"][0]
assert f11["priceAt"] == 110.0 and f11["barDate"] == "2026-12-17", f11
assert json.loads(scan.STATE.read_text(encoding="utf-8"))["judgeV"] == scan.JUDGE_V
print("missing-bar scan checks passed")


# ---- part 12: no news signal: the call follows the stock's own usual behaviour, and is tagged as such ----
def series(moves):
    out, p = [], 100.0
    for i, m in enumerate([0.0] + moves):
        p *= 1 + m / 100
        out.append((datetime(2026, 9, 1, tzinfo=timezone.utc) + timedelta(days=i), p))
    return out
jumpy = scan.base_rates(series([3.0, -2.5, 2.2, 4.0, -3.0, 2.8] * 10))        # rarely within 1.5%, mostly up
calm = scan.base_rates(series([0.3, -0.2, 0.4, -0.6, 0.1, 0.8] * 10))
assert jumpy["n"] == 60 and jumpy["up"] > jumpy["flat"] + 0.05 and calm["flat"] > 0.9
scan.YOUNG_MIN = 10
# the habit's confidence is its measured hit rate: a long streak up is no surer, a quiet stock is surer
assert scan.habit_confidence("move", 0.58) == 43 and scan.habit_confidence("move", 0.75) == 43
assert scan.habit_confidence("move", 0.47) == 47
assert scan.habit_confidence("flat", 0.82) == 82 and scan.habit_confidence("flat", 0.30) == 40
# five sessions ahead the same call has its own table, and both are read from last night's measurement when it is sane
assert scan.habit_confidence("flat", 0.72, 5) == 66 and scan.habit_confidence("move", 0.47, 5) == 46
scan.RATES.update({"1": {"flat": {"70": 68}, "move": {}}, "5": {"flat": {"70": 64, "80": 30}, "move": {"45": "x"}}})
assert scan.habit_confidence("flat", 0.72) == 68 and scan.habit_confidence("flat", 0.72, 5) == 64
assert scan.habit_confidence("flat", 0.82) == 82, "a bin that was not measured keeps the fixed table"
assert scan.habit_confidence("flat", 0.82, 5) == 78, "48 points away is a fault in the prices"
assert scan.habit_confidence("move", 0.47, 5) == 46, "not a number"
scan.RATES.clear()
wk_now = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
wk = scan.make_forecast(0.2, [], None, wk_now, base=calm, trust=0.43)
assert wk["dir"] == "flat" and wk["week"] == scan.habit_confidence("flat", scan.call_rates(calm)["flat"], 5) and wk["week"] < wk["confidence"], wk
wk = scan.make_forecast(0.2, [], None, wk_now, base=jumpy, trust=0.43)
assert wk["dir"] == "up" and wk["week"] == min(wk["confidence"], scan.habit_confidence("move", scan.call_rates(jumpy)["up"], 5)), wk
wk = scan.make_forecast(0.2, [], None, wk_now, base=calm, trust=0.43, earnings_in=5)
assert wk["week"] == 50 and wk["confidence"] > 50, "results inside the week, not tomorrow"
assert scan.week_confidence("up", "newyork", 62) == 46 and scan.week_confidence("down", "outside", 80) == 46
assert scan.week_confidence("down", "base", 43, 0.52) == 43 and scan.week_confidence("up", "base", 47, 0.47) == 46, "never surer than for a day"
assert scan.week_confidence("up", "news", 70) == 46 and scan.week_confidence("up", "news", 41) == 41
assert scan.week_confidence("flat", "newyork", 60) <= 60
mem_fc = scan.memory_call(dict(wk, basis="base"), {"call": "up", "n": 30, "rate": 60}, {"promoted": True})
assert mem_fc["basis"] == "memory" and mem_fc["confidence"] == 60 and mem_fc["week"] == 46, mem_fc
# the fast part: a quiet stock that has started to swing hard in the last few sessions is expected to move,
# though its 60-session counts still say "stays in range" (and the other way round)
woke = scan.base_rates(series(([1.8, -0.3, 2.0, 0.4, -0.6] * 11)[:54] + [6.0, -5.5, 7.0, -6.2, 5.8, 6.5]))
assert woke["up"] < woke["flat"] + 0.05 and woke["fast"]["up"] >= woke["fast"]["flat"] + 0.05, woke
fw = scan.make_forecast(0.2, [], None, datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc), base=woke, trust=0.43)
assert fw["basis"] == "base" and fw["dir"] in ("up", "down") and "יותר מהרגיל שלה" in fw["reason"], fw
calmed = scan.base_rates(series([3.0, -2.5, 2.2, 4.0, -3.0] * 11 + [0.1, -0.2, 0.1, 0.2, -0.1] * 2))
fc_ = scan.make_forecast(0.2, [], None, datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc), base=calmed, trust=0.43)
assert calmed["fast"]["swing"] < calmed["fast"]["usual"] and fc_["dir"] == "flat" and "פחות מהרגיל" in fc_["reason"], (calmed, fc_)
assert "fast" not in scan.base_rates(series([0.2] * 20)), "a young listing keeps its own blend"
# a kind of filing that beat the habit on years of filings calls the session that reacts to it; one that did
# not, or rested on too few cases, does not
study_f = {"filings": {"kinds": {
    "agreement": {"judged": 36, "lean": "up", "leanHit": 58.3, "habitHit": 36.1, "gain": 22.2, "gainLow": 2.6,
                  "gainHigh": 41.7, "gainDropOne": 17.6},
    "offering": {"judged": 19, "lean": "down", "leanHit": 57.9, "habitHit": 42.1, "gain": 15.8, "gainLow": -10.5,
                 "gainHigh": 42.1, "gainDropOne": 10.0},
    "management": {"judged": 48, "lean": "down", "leanHit": 47.9, "habitHit": 62.5, "gain": -14.6, "gainLow": -31.2,
                   "gainHigh": 2.1, "gainDropOne": -18.2},
    "earnings": {"judged": 89, "lean": "up", "leanHit": 49.4, "habitHit": 24.7, "gain": 24.7, "gainLow": 12.4,
                 "gainHigh": 37.1, "gainDropOne": 20.3}}}}
rules_f = scan.filing_rules(study_f)
assert list(rules_f) == ["agreement"], rules_f
t_f = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)
ev_f = [{"stockId": "kt", "source": "SEC 8-K", "title": "Kratos 8-K: items 1.01, 9.01", "at": "2026-12-13T21:30:00Z"},
        {"stockId": "am", "source": "SEC 8-K", "title": "AMD 8-K: items 5.02", "at": "2026-12-13T21:30:00Z"},
        {"stockId": "ol", "source": "SEC 8-K", "title": "Old 8-K: items 1.01", "at": "2026-12-11T21:30:00Z"}]
got_f = scan.fresh_filing(ev_f, "kt", t_f, rules_f)
assert got_f and got_f["kind"] == "agreement", got_f
assert scan.fresh_filing(ev_f, "am", t_f, rules_f) is None and scan.fresh_filing(ev_f, "ol", t_f, rules_f) is None
ff = scan.make_forecast(0.2, [], None, t_f, base=calm, trust=0.43, filing=got_f)
assert ff["dir"] == "up" and ff["basis"] == "filing" and ff["confidence"] == 58 and "הסכם מהותי" in ff["reason"], ff
assert scan.news_dir(dict(ff, outcome="correct")) is None or "newsDir" in ff, "a filing call is not graded as news"
assert any("הסכם מהותי" in x for x in scan.filing_lines(dict(study_f, filings=dict(study_f["filings"], ordinary={"flat": 41.3},
                                                                                     kinds=dict(study_f["filings"]["kinds"], earnings=dict(study_f["filings"]["kinds"]["earnings"], n=91, flat=5.5, nextSame=50.5))))))
assert scan.base_rates(series([1.0] * 8)) is None, "too little history to speak of a habit"
# a new listing: its few sessions are blended with what a stock of its daily swing usually does
young_jumpy = scan.base_rates(series([6.0, -5.0, 4.5, -7.0, 5.5, 3.0, -4.0, 6.5] * 2))
assert young_jumpy["young"] and young_jumpy["n"] == 16 and young_jumpy["flat"] < 0.2, young_jumpy
young_calm = scan.base_rates(series([0.2, -0.3, 0.1, 0.4, -0.2] * 3))
assert young_calm["young"] and young_calm["flat"] > 0.9 and young_calm["up"] < 0.15, young_calm
assert "young" not in scan.base_rates(series([0.2] * 40)), "40 sessions: the stock's own days alone"
t_y = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
fy = scan.make_forecast(0.2, [], None, t_y, base=young_jumpy, trust=0.43)
assert fy["basis"] == "base" and fy["dir"] in ("up", "down") and "נסחרת רק 16 ימי מסחר" in fy["reason"], fy
fyc = scan.make_forecast(0.2, [], None, t_y, base=young_calm, trust=0.43)
assert fyc["basis"] == "base" and fyc["dir"] == "flat" and "נסחרת רק 15 ימי מסחר" in fyc["reason"], fyc
# with a habit to compare against, an unproven news call no longer speaks for a young stock
fyn = scan.make_forecast(9.0, ["חוזה (+)"], None, t_y, base=young_calm, trust=0.43, record=(11, 27))
assert fyn["basis"] == "base" and fyn["newsDir"] == "up" and fyn["dir"] == "flat", fyn
t12 = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
fj = scan.make_forecast(0.4, [], None, t12, base=jumpy)
assert fj["dir"] == "up" and fj["basis"] == "base" and fj["confidence"] <= 55 and "ההתנהגות הרגילה" in fj["reason"], fj
fc12 = scan.make_forecast(0.4, [], None, t12, base=calm)
assert fc12["dir"] == "flat" and fc12["basis"] == "base" and fc12["confidence"] >= 60, fc12
fn = scan.make_forecast(9.0, ["חוזה (+)"], None, t12, base=jumpy)
assert fn["dir"] == "up" and fn["basis"] == "news", "a real signal is never overridden by habit"
# habit calls teach nothing about news signals and are measured apart
hab = [{"stockId": "x", "dir": "up", "basis": "base", "score": 0.4, "outcome": "wrong", "horizonDays": 1, "confidence": 48,
        "priceAt": 100, "priceAfter": 99, "at": "2026-12-10T07:00:00Z", "signal": "momentum"}] * 12
assert scan.calibration(hab) == {} and scan.accuracy_for(hab, "x") is None
wts = {}
scan.rebuild_weights(hab, wts)
assert wts == {}
k12 = scan.kpi_snapshot(hab + [dict(hab[0], basis="news", outcome="correct", priceAfter=102)], None, None, [], {}, t12)
assert k12["n"] == 13 and k12["newsN"] == 1 and k12["newsHit"] == 100 and k12["newsUp"] == 100 and k12["newsEdge"] == 0, k12
print("habit-call checks passed")


# ---- part 13: the news has to earn the official call; it is graded in the background meanwhile ----
t13 = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
def judged13(n, k):
    return [{"stockId": "x", "dir": "up", "basis": "news", "outcome": "correct" if i < k else "wrong", "horizonDays": 1,
             "at": f"2026-11-{1 + i % 28:02d}T07:00:00Z", "signal": "contract"} for i in range(n)]
assert abs(scan.news_trust([]) - scan.NEWS_P0) < 1e-9, "no record yet: the long-run rate"
assert scan.news_trust(judged13(27, 11)) < 0.45 < scan.news_trust(judged13(200, 130)), "the record takes over as it grows"
habit13 = {"n": 60, "up": 0.48, "down": 0.40, "flat": 0.30}
weak = scan.make_forecast(9.0, ["חוזה (+)"], None, t13, base=dict(habit13, up=0.40, down=0.48), trust=0.43, record=(11, 27))
assert weak["basis"] == "base" and weak["dir"] == "down" and weak["newsDir"] == "up", weak
assert "11 מתוך 27" in weak["reason"] and weak["confidence"] <= 55
same = scan.make_forecast(9.0, ["חוזה (+)"], None, t13, base=habit13, trust=0.43, record=(11, 27))
assert same["dir"] == "up" and same["basis"] == "base" and "11 מתוך 27" not in same["reason"], "habit agrees: the habit speaks, the news is judged in the background"
# unproven news never makes the official call, however hopeful the starting belief (Dec 17: news hit 2 of 9, habit 5)
for rec in ((0, 0), (20, 29), (16, 30)):
    nb = scan.make_forecast(9.0, ["חוזה (+)"], None, t13, base=habit13, trust=0.6, record=rec)
    assert nb["basis"] == "base" and nb["newsDir"] == "up", (rec, nb)
assert scan.news_proven(130, 200, 47) and not scan.news_proven(14, 30, 43) and not scan.news_proven(20, 29, 30)
qs = scan.make_forecast(0.2, [], None, t13, base={"n": 60, "up": 0.1, "down": 0.1, "flat": 0.8}, trust=0.43)
assert qs["dir"] == "flat" and qs.get("strong") and qs["confidence"] >= scan.STRONG_CONF, qs
assert not weak.get("strong"), "up or down habit calls are not strong calls"
strong = scan.make_forecast(9.0, ["חוזה (+)"], None, t13, base=dict(habit13, up=0.40, down=0.48), trust=0.62, record=(130, 200))
assert strong["dir"] == "up" and strong["basis"] == "news" and 62 <= strong["confidence"] <= 66, strong
quiet = scan.make_forecast(0.2, [], None, t13, base=habit13, trust=0.43)
assert quiet["newsDir"] is None and quiet["basis"] == "base"
# when habit made the official call, the news direction is still judged, and so is the part that could be traded
call13 = {"id": "x-1", "stockId": "x", "at": "2026-12-10T07:00:00Z", "dir": "down", "basis": "base", "newsDir": "up",
          "confidence": 48, "horizonDays": 1, "priceAt": 100.0, "barDate": "2026-12-09", "outcome": None, "signal": "contract",
          "fillPrice": 103.0}
bars13 = [(datetime(2026, 12, d, tzinfo=timezone.utc), p) for d, p in ((8, 99.0), (9, 100.0), (10, 104.0))]
w13 = {}
scan.resolve_forecasts([call13], {"x": (104.0, bars13[-1][0])}, datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc), w13, {"x": ("", bars13)})
assert call13["outcome"] == "wrong" and call13["newsOk"] is True and call13["trd"] == round((104 / 103 - 1) * 100, 2), call13
assert w13 == {"contract": {"n": 1, "ok": 1}}, "the signal's record follows the news direction, not the habit call"
k13 = scan.kpi_snapshot([call13], None, None, [], {}, t13)
# the score is taken over whole sessions, with an interval from resampling sessions
mk = lambda day, ok, chg: {"stockId": "s", "at": day + "T07:00:00Z", "targetDate": day, "dir": "up", "horizonDays": 1,
                           "outcome": "correct" if ok else "wrong", "priceAt": 100.0, "priceAfter": 100 + chg}
kd = [mk(f"2026-11-{d:02d}", d % 2 == 0, 1.0 if d % 2 == 0 else -1.0) for d in range(1, 26)]
kk = scan.kpi_snapshot(kd, None, None, [], {}, t13)
assert kk["sessions"] == scan.KPI_SESSIONS and kk["n"] == scan.KPI_SESSIONS and kk["edgeLow"] <= kk["edge"] <= kk["edgeHigh"], kk
assert k13["newsN"] == 1 and k13["newsHit"] == 100 and k13["trdN"] == 1 and k13["trdAvg"] == 0.97 and k13["hit"] == 0, k13

# the daily study: skipped while bars are still arriving, run once a day when they are in
assert scan.study_step(None, {"tickers": 10, "wanted": 46}, [], "2026-12-14", 9) is None
sys.path.insert(0, os.path.dirname(__file__))
import test_model  # noqa: E402
bars13, sectors13 = test_model.make(n_stocks=8, n_days=700)
scan.research.save(scan.research.BARS, bars13)
st13 = scan.study_step(None, {"tickers": 11, "wanted": 11, "firstBar": "2022-01-03"}, [], "2026-12-14", 9)
assert st13["trainedOn"] == "2026-12-14" and st13["grades"] and st13["promoted"] == [] and scan.research.MODEL.exists()
assert scan.study_step(st13, {"tickers": 11, "wanted": 11}, [], "2026-12-14", 12) is None, "once a day"
assert scan.study_step(st13, {"tickers": 11, "wanted": 11}, [], "2026-12-15", 2) is None, "not before the night's bars are in"
assert scan.study_step(st13, {"tickers": 11, "wanted": 11}, [], "2026-12-15", 5)["trainedOn"] == "2026-12-15"
# the year's range of a Tel Aviv stock out of the bars kept here, in shekels
_d = [(datetime(2026, 1, 5) + timedelta(days=i)).date().isoformat() for i in range(360)]
_b = {"t": {"NXSN.TA": {"d": _d, "l": [40000.0 - i * 60 for i in range(360)], "h": [40700.0 - i * 60 for i in range(360)]}, "NEW.TA": {"d": _d[-60:], "l": [100.0] * 60, "h": [120.0] * 60},
            "AMD": {"d": _d, "l": [1.0] * 360, "h": [2.0] * 360}}}
assert scan.year_ranges(_b, ["NXSN.TA", "NEW.TA", "AMD", "GONE.TA"], "2026-12-31") == {"NXSN.TA": [184.6, 407.0]}, "a young stock and the American ones keep Yahoo's"
assert "ranges" in scan.study_step(None, {"tickers": 11, "wanted": 11, "firstBar": "2022-01-03"}, [], "2026-12-14", 9)
print("news-trust and study checks passed")


# ---- part 14: old headlines are collected for the archive only, a few stock-weeks a scan ----
w14 = json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]
by14 = {s["id"]: s for s in w14}
now14 = datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc)
asked14 = []
def old_news(q, lang, window=None):
    asked14.append((q, window))
    day = datetime.fromisoformat(window[1]).replace(tzinfo=timezone.utc)
    return [{"title": f"{q.split()[0]} wins $2 billion contract with the army", "source": "Reuters", "url": "https://x", "at": day},
            {"title": f"{q.split()[0]} wins $2 billion contract with the army", "source": "Globes", "url": "https://y", "at": day}]
scan.fetch_news = old_news
scan.NEWS["paused"] = False
read14 = []
def reader14(kind, system, user, max_tokens=3000):
    items = json.loads(user)
    read14.append(len(items))
    return {"items": [{"i": it["i"], "type": "contract", "dir": 1, "weight": 3, "relevant": True, "size": 2, "horizon": "weeks"} for it in items]}
scan.ask_model = reader14
scan.llm_ready = lambda: True
scan.BUDGET["used"] = 0
scan.CALLS.clear()
bf14, ev14 = scan.backfill_step(None, w14, by14, now14, "2026-12-12")
assert bf14["i"] == scan.BACKFILL_PER_SCAN and bf14["anchor"] == "2026-12-09" and asked14[0][1] == ("2026-12-03", "2026-12-09"), (bf14, asked14[0])
assert bf14["seen"] == bf14["inWindow"] and ev14 and all(e["via"] == "backfill" and e["classifiedBy"] == "model" and "norule" not in e
                                                          and e["at"] <= "2026-12-09T23" and e["dir"] == 1 for e in ev14)
assert len({(e["stockId"], e["title"]) for e in ev14}) == len(ev14) <= len(asked14), "two outlets with one headline are one story"
n14 = len(ev14)
bf14b, _ = scan.backfill_step(bf14, w14, by14, now14, "2026-12-12")
assert bf14b["i"] == 2 * scan.BACKFILL_PER_SCAN and bf14["i"] == scan.BACKFILL_PER_SCAN, "moves on, and never edits the state it was given"
# no reader, or no spare budget: it waits where it is, and what was queued is read later, before going further back
scan.BUDGET["used"] = scan.MODEL_DAILY_CAP
assert scan.backfill_step(bf14b, w14, by14, now14, "2026-12-12")[0]["i"] == bf14b["i"]
scan.BUDGET["used"] = 0
scan.ask_model = lambda *a, **k: None                    # the model is down mid-way
bf14d, ev14d = scan.backfill_step(bf14b, w14, by14, now14, "2026-12-12")
assert ev14d == [] and len(bf14d["queue"]) >= 1 and bf14d["i"] == bf14b["i"] + scan.BACKFILL_PER_SCAN
scan.ask_model = reader14
n_asked = len(asked14)
bf14e, ev14e = scan.backfill_step(bf14d, w14, by14, now14, "2026-12-12")
assert len(ev14e) == len(bf14d["queue"]) and bf14e["queue"] == [] and len(asked14) == n_asked and bf14e["i"] == bf14d["i"]
# a source that ignores the dates is recognised and the backfill stops, instead of filing today's news as old
scan.fetch_news = lambda q, lang, window=None: [{"title": "AMD news", "source": "x", "url": "", "at": now14}] * 30
bf14c, ev14c = scan.backfill_step(None, w14, by14, now14, "2026-12-12")
assert bf14c.get("unsupported") and bf14c["done"] and ev14c == []
assert scan.backfill_step(bf14c, w14, by14, now14, "2026-12-12")[1] == []
# a state left by the first version starts over
scan.fetch_news = old_news
re14 = scan.backfill_step({"i": 44, "kept": 7, "anchor": "2026-12-09"}, w14, by14, now14, "2026-12-12")[0]
assert re14["v"] == 2 and re14["i"] == scan.BACKFILL_PER_SCAN and re14["kept"] == n14, re14
# a stock added later walks its own past, from three days before it was added, and the others' weeks stay where they were
ids14 = [s["id"] for s in w14 if s.get("status") == "traded" and s.get("queries")]
walk = {"v": 2, "i": 2 * (len(ids14) - 1) + 1, "seen": 9, "inWindow": 9, "kept": 0, "queue": [], "anchor": "2026-12-09"}
newest, weeks14 = ids14[-1], scan.BACKFILL_DAYS // 7
later14 = datetime(2026, 12, 26, 19, 0, tzinfo=timezone.utc)           # more than two weeks after the walk began
scan.CALLS.clear()
scan.BUDGET["used"] = 0
asked14.clear()
nw, ev_n = scan.backfill_step(walk, w14, by14, later14, "2026-12-26", lambda: set(ids14[:-1]) | {"gone"})
assert nw["order"] == ids14[:-1] and nw["late"] == {newest: {"k": scan.BACKFILL_PER_SCAN, "from": "2026-12-23"}} and nw["i"] == walk["i"] and nw["total"] == weeks14 * (len(ids14) - 1), nw
assert {e["stockId"] for e in ev_n} == {newest} and asked14[0][1] == ("2026-12-17", "2026-12-23") and asked14[-1][1][1] == "2026-12-02", asked14
assert max(e["at"] for e in ev_n)[:10] == "2026-12-23", "the days between the walk's first week and the live search are not left out"
assert ev_n[0]["id"] == scan.event_id(newest, ev_n[0]["title"]), "one headline found by both searches is one row in the archive"
nw["late"][newest]["k"] = weeks14
asked14.clear()
nw2, _ = scan.backfill_step(nw, w14, by14, later14, "2026-12-26")
assert nw2["i"] == walk["i"] + scan.BACKFILL_PER_SCAN and by14[ids14[1]]["queries"][0] == asked14[0][0] and asked14[0][1][1] == "2026-11-25", (nw2["i"], asked14[0], "week 2 of the second stock")
# the archive could not be read: nothing is decided and nothing is searched
asked14.clear()
nw0, ev0 = scan.backfill_step(walk, w14, by14, later14, "2026-12-26", lambda: set())
assert "order" not in nw0 and nw0["i"] == walk["i"] and ev0 == [] and asked14 == []
# on a trading day it has one call a scan of its own, ten a day, and they are not counted as the others'
trading = datetime(2026, 12, 28, 12, 0, tzinfo=scan.IL)
scan.CALLS.update(read=scan.classify_allowance(trading))
scan.BUDGET["used"] = scan.CALLS["read"]
fresh_n = dict(nw, late={newest: {"k": 0, "from": "2026-12-23"}}, queue=[])
took_n = scan.CALLS["backfill"]
nw3, ev3 = scan.backfill_step(fresh_n, w14, by14, trading, "2026-12-28")
assert ev3 and scan.CALLS["late"] == 1 and scan.CALLS["backfill"] == took_n and nw3["late"][newest]["k"] == scan.BACKFILL_PER_SCAN and fresh_n["late"][newest]["k"] == 0, (scan.CALLS, nw3["late"])
scan.CALLS["late"] = scan.LATE_DAILY
assert scan.backfill_step(nw3, w14, by14, trading, "2026-12-28")[1] == []
scan.CALLS["late"] = 0
assert scan.backfill_step(dict(nw3, late={newest: {"k": 99, "from": "2026-12-23"}}, queue=[]), w14, by14, trading, "2026-12-28")[1] == [], "with nobody behind, trading days are left alone"
scan.CALLS.clear()
scan.BUDGET["used"] = 0
an14 = {newest: {"summary": "x", "v": scan.THESIS_V}}
assert scan.late_retell({"late": {newest: {"k": scan.LATE_RETELL - 1}}, "queue": []}, an14) == [] and an14[newest]["v"] == scan.THESIS_V
assert scan.late_retell({"late": {newest: {"k": scan.LATE_RETELL}}, "queue": [{"stockId": newest}]}, an14) == [], "headlines still wait to be read"
assert scan.late_retell({"late": {newest: {"k": scan.LATE_RETELL}}, "queue": [], "retold": [newest]}, an14) == []
assert scan.late_retell({"late": {newest: {"k": scan.LATE_RETELL}}, "queue": []}, an14) == [newest] and an14[newest]["v"] == 0
print("backfill checks passed")


# ---- part 15: the session that reacts to results is never called "no direction" ----
study15 = {"filings": {"ordinary": {"n": 4855, "flat": 41.3}, "kinds": {"earnings": {"n": 91, "flat": 5.5, "flatHigh": 9.9, "up": 50.5, "nextSame": 50.5}}}}
rule15 = scan.earnings_rule(study15)
assert rule15 and scan.earnings_rule({"filings": {"ordinary": {"flat": 41.3}, "kinds": {"earnings": {"n": 12, "flat": 0, "flatHigh": 5}}}}) is None, "too few cases: no rule"
assert scan.earnings_rule({"filings": {"ordinary": {"flat": 41.3}, "kinds": {"earnings": {"n": 90, "flat": 30, "flatHigh": 38}}}}) is None
assert scan.earnings_rule(None) is None
t15 = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)
ev15 = [{"stockId": "amd", "source": "SEC 8-K", "title": "AMD 8-K: items 2.02, 9.01", "at": "2026-12-14T21:06:00Z"},
        {"stockId": "pltr", "source": "SEC 8-K", "title": "Palantir 8-K: items 5.02", "at": "2026-12-14T21:06:00Z"},
        {"stockId": "ktos", "source": "SEC 8-K", "title": "Kratos 8-K: items 2.02", "at": "2026-12-11T21:06:00Z"}]
assert scan.reacting_to_results(ev15, "amd", t15) and not scan.reacting_to_results(ev15, "pltr", t15)
assert not scan.reacting_to_results(ev15, "ktos", t15), "results from three days ago: their session has passed"
calm15 = {"n": 60, "up": 0.30, "down": 0.25, "flat": 0.80}
plain = scan.make_forecast(0.2, [], None, t15, base=calm15, trust=0.43)
react = scan.make_forecast(0.2, [], None, t15, base=calm15, trust=0.43, event=rule15)
assert plain["dir"] == "flat" and react["dir"] == "up" and react["confidence"] == 50 and react["basis"] == "base", react
assert "91" in react["reason"] and "5.5%" in react["reason"]
news15 = scan.make_forecast(9.0, ["חוזה (+)"], None, t15, base={"n": 60, "up": 0.5, "down": 0.3, "flat": 0.3}, trust=0.6,
                           record=(130, 200), event=rule15)
assert news15["dir"] == "up" and news15["basis"] == "news", "a call that already names a direction is left alone"
assert "דיווחים רשמיים" in scan.filing_lines(study15)[0] and scan.filing_lines({}) == []
print("results-day checks passed")


# ---- whose Telegram chat gets the alerts: asked once a day, first name only, shown on the site ----
class _R:
    def __init__(self, body): self.status_code, self._b = 200, body
    def json(self): return self._b
_old_get, _old_secret, _old_chat = scan.requests.get, scan.secret, scan.TG["chat"]
scan.secret = lambda k: "123:abc" if k == "TELEGRAM_TOKEN" else None
scan.TG["chat"] = "42"
scan.requests.get = lambda url, **kw: _R({"result": {"username": "WasserStockBot"}} if url.endswith("/getMe")
                                         else {"result": {"id": 42, "first_name": "Or", "type": "private"}})
st_tg = {"tgBot": {"day": "2026-12-14", "name": "WasserStockBot"}}      # cached today, but from before the name was kept
assert _real_bot_name(st_tg, "2026-12-14") == "WasserStockBot" and st_tg["tgBot"]["to"] == "Or", st_tg
scan.requests.get = lambda url, **kw: (_ for _ in ()).throw(AssertionError("asked twice in a day"))
assert _real_bot_name(st_tg, "2026-12-14") == "WasserStockBot"
scan.requests.get, scan.secret, scan.TG["chat"] = _old_get, _old_secret, _old_chat
print("telegram owner checks passed")


# ---- alerts pushed to the phone while the site is closed ----
import webpush  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec as _ec  # noqa: E402
_asp = _ec.derive_private_key(int.from_bytes(webpush.unb64u("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), _ec.SECP256R1())
_body = webpush.encrypt("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg",
                        b"When I grow up, I want to be a watermelon", salt=webpush.unb64u("DGv6ra1nlYgDCS1FRnbzlw"), server_key=_asp)
assert webpush.b64u(_body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A"
                               "_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"), "RFC 8291 example"
assert webpush.public_key("123:abc") == webpush.public_key("123:abc") != webpush.public_key("123:abd"), "same token, same key"
_hdr = webpush.vapid_header("https://web.push.apple.com/abc", webpush.vapid_key("123:abc"), "https://x.github.io/", now=1000)
_jwt = _hdr.split("t=")[1].split(",")[0].split(".")
assert json.loads(webpush.unb64u(_jwt[1])) == {"aud": "https://web.push.apple.com", "exp": 1000 + 43200, "sub": "https://x.github.io/"}
assert len(webpush.unb64u(_jwt[2])) == 64 and _hdr.endswith("k=" + webpush.public_key("123:abc"))
_ua = _ec.generate_private_key(_ec.SECP256R1())
_code = webpush.b64u(json.dumps({"e": "https://web.push.apple.com/xyz", "p": webpush.b64u(webpush.raw_public(_ua)),
                                 "a": webpush.b64u(b"0123456789abcdef")}).encode())
assert webpush.parse_code(_code)["endpoint"] == "https://web.push.apple.com/xyz"
assert webpush.parse_code("nonsense") is None and webpush.parse_code(webpush.b64u(b'{"e":"http://x","p":"a","a":"b"}')) is None
_pt = scan.push_text('⚡ <b>AMD</b>: תנועה חריגה היום, +4.1%\nסיבה: חוזה\n🔗 <a href="https://x">Reuters</a>')
assert _pt["title"] == "⚡ AMD: תנועה חריגה היום, +4.1%" and _pt["body"] == "סיבה: חוזה", _pt

posted = []
class _P:
    def __init__(self, code): self.status_code = code
_old_post, _old_secret = scan.requests.post, scan.secret
scan.secret = lambda k: "123:abc" if k == "TELEGRAM_TOKEN" else None
scan.requests.post = lambda url, **kw: (posted.append((url, kw)), _P(410 if "gone" in url else 201))[1]
_st = {"push": [webpush.parse_code(_code), dict(webpush.parse_code(_code), endpoint="https://web.push.apple.com/gone")]}
assert scan.push_all(_st, ["⚡ <b>a</b>\nb"] * 8) and len(_st["push"]) == 1 and _st.get("lastPush"), "gone phone dropped"
assert len([p for p in posted if "xyz" in p[0]]) == scan.PUSH_PER_RUN, "six per run"
assert posted[0][1]["headers"]["Content-Encoding"] == "aes128gcm" and posted[0][1]["headers"]["Authorization"].startswith("vapid t=")
assert scan.push_all({"push": []}, ["x"]) is False

said, _old_say, _old_fetch = [], scan.say, scan.fetch_commands
scan.say = lambda t: said.append(t) or True
scan.fetch_commands = lambda offset: [(7, "/push " + _code)] if offset < 7 else []
posted.clear()
_st2 = {"tgOffset": 0}
scan.handle_commands({"stocks": []}, _st2)
assert _st2["push"][0]["endpoint"] == "https://web.push.apple.com/xyz" and "נרשם" in said[-1] and len(posted) == 1, said
scan.fetch_commands = lambda offset: [(8, "/push off")] if offset < 8 else []
scan.handle_commands({"stocks": []}, _st2)
assert _st2["push"] == []
scan.fetch_commands = lambda offset: [(9, "/push garbage")] if offset < 9 else []
scan.handle_commands({"stocks": []}, _st2)
assert _st2["push"] == [] and "לא נקרא" in said[-1]
scan.requests.post, scan.secret, scan.say, scan.fetch_commands = _old_post, _old_secret, _old_say, _old_fetch
print("phone push checks passed")


# ---- focus stocks: wide search every scan, a last-day search, and a namesake left out ----
calls = []
def _news(q, lang, window=None, fresh=False):
    calls.append((q, fresh))
    now_ = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    return [{"title": "Elbit Imaging reports results", "source": "x", "url": "u1", "at": now_},
            {"title": "אלביט זכתה בחוזה בגרמניה", "source": "גלובס", "url": "u2", "at": now_},
            {"title": "Elbit Systems wins $500M contract", "source": "PR", "url": "u3", "at": now_ - timedelta(hours=30)}]
_old_news = scan.fetch_news
scan.fetch_news = _news
foc = {"id": "eslt", "name": "אלביט מערכות", "nameEn": "Elbit Systems", "category": "defense", "focus": True,
       "queries": ["אלביט מערכות", "Elbit Systems"], "match": ["אלביט", "elbit"], "notMatch": ["elbit imaging"]}
got = scan.collect_events(foc, set(), datetime(2026, 12, 17, 12, 5, tzinfo=timezone.utc), full=True)
assert ("Elbit Systems", True) in calls and ("אלביט מערכות", True) in calls, calls
titles = {e["title"] for e in got}
assert "Elbit Imaging reports results" not in titles and "אלביט זכתה בחוזה בגרמניה" in titles, titles
assert all(e["via"] == "google" for e in got)
calls.clear()
scan.collect_events(dict(foc, focus=False), set(), datetime(2026, 12, 17, 12, 5, tzinfo=timezone.utc), full=True)
assert not any(f for _, f in calls), "only focus stocks get the last-day search"
scan.fetch_news = _old_news
_src = Path(scan.__file__).read_text(encoding="utf-8")
assert "for e in feed.entries[:100]:" in _src and "entries[:100 if window else 30]" not in _src, "the whole feed is read"
print("focus search checks passed")


# ---- whose headline is it: a name is a word of its own, in either language, and a ticker counts in capitals ----
HEADS = {"Amazon CEO says the Mamdani-backed delivery bill makes business untenable": [], "NVDA Halts China Shipments": ["nvda"], "AMD and Nvidias of the world": ["amd", "nvda"],
         "אנבידיה תקים קמפוס בקריית טבעון": ["nvda"], "רפאל ואנדוריל בדרך לעסקת ענק": ["anduril", "rafael"], "מי זה פאלמר לאקי": ["anduril"], "אל-על מגדילה את הצי": ["elal"],
         "El Al adds flights to New York": ["elal"], "KTOS Rises 8% as drones soar": ["ktos"], "The ants marched on, poli sci students say": [], "תע״א חתמה על חוזה": ["iai"],
         "Beit Shemesh Engines wins an order": ["bsen"], "״נקסט ויז׳ן לא על המדף״": ["nxsn"], "הבורסה באריתריאה": []}
_old_news, LIST = scan.fetch_news, json.loads((Path(__file__).resolve().parent.parent / "watchlist.json").read_text(encoding="utf-8"))["stocks"]
_t = datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc)
scan.fetch_news = lambda q, lang, window=None, fresh=False: [{"title": t, "source": "x", "url": "u", "at": _t} for t in HEADS]
whose = {t: [] for t in HEADS}
for st_ in LIST:
    for e in scan.collect_events(st_, set(), _t, full=False):
        whose[e["title"]].append(st_["id"])
assert {t: sorted(w) for t, w in whose.items()} == HEADS, {t: w for t, w in whose.items() if sorted(w) != HEADS[t]}
intc, asked = {"id": "intc", "name": "Intel", "nameEn": "Intel Corporation", "display": "INTC", "queries": ["Intel"], "match": ["intel"]}, []
scan.fetch_news = lambda q, lang, window=None, fresh=False: asked.append((q, lang)) or [{"title": "אינטל תסגור מפעל", "source": "x", "url": "u", "at": _t}]
assert not scan.collect_events(intc, set(), _t, full=True) and len(scan.collect_events(intc, set(), _t, full=True, ai={"queries": [], "aliases": [], "he": "אינטל"})) == 1 and ("אינטל", "he") in asked
scan.fetch_news = _old_news
print("whose headline checks passed")


# ---- a bank's sector: read by its own name, looked up when the stock jumps ----
asked = []
def _sector(q, lang, window=None, fresh=False):
    asked.append(q)
    now_ = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    return [{"title": t, "source": "כלכליסט", "url": "u", "at": now_} for t in
            ("מס הבנקים אושר בוועדת הכספים", "הבנקים המרכזיים צפויים להוריד ריבית", "בנק הפועלים ושאר הבנקים עלו", "הבורסה ננעלה בירידות")]
_old_news, scan.fetch_news = scan.fetch_news, _sector
bank = {"id": "poli", "name": "בנק הפועלים", "nameEn": "Bank Hapoalim", "category": "banks", "ticker": "POLI.TA", "queries": ["בנק הפועלים"], "match": ["הפועלים"]}
_t = datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc)
got = scan.collect_events(bank, set(), _t, full=True, sector=True)
assert {e["title"]: (e.get("sect"), e.get("subject")) for e in got} == {"בנק הפועלים ושאר הבנקים עלו": (None, None), "מס הבנקים אושר בוועדת הכספים": (1, 1)}, got
assert set(scan.SECTOR_NEWS[("banks", ".TA")]["queries"]) < set(asked)
asked.clear()
assert all(e["title"] != "מס הבנקים אושר בוועדת הכספים" for e in scan.collect_events(bank, set(), _t, full=True)) and asked and not set(asked) & set(scan.SECTOR_NEWS[("banks", ".TA")]["queries"]), (asked, "only in the wide scans")
asked.clear()
scan.collect_events(dict(bank, ticker="JPM"), set(), _t, full=True, sector=True)
assert asked and not set(asked) & set(scan.SECTOR_NEWS[("banks", ".TA")]["queries"]), "the banks of Tel Aviv are not those of New York"
scan.fetch_news = _old_news
payloads = []
_old_ask, scan.ask_model = scan.ask_model, lambda kind, system, user, **k: payloads.append(json.loads(user)) or {"items": []}
scan.refine_with_model([dict(e) for e in got], {"poli": bank}, granted=1)
assert sorted(bool(x.get("about")) for x in payloads[0]) == [False, True] and '"about": "sector"' in scan.CLASSIFY_SYSTEM
scan.ask_model = _old_ask
assert scan.reason_from(dict(got[1], sect=1), "poli", {}) == "ידיעה על הענף" and scan.reason_from({"stockId": "poli"}, "poli", {}) == ""
# the other banks on the same session, the dividend of one of them taken out, and one whose bar is of another day left out
_d = lambda *c, last=29: [(datetime(2026, 12, last - len(c) + 1 + i, tzinfo=scan.IL), x) for i, x in enumerate(c)]
_kin = {"LUMI.TA": (_d(5000.0, 5100.0), "ILA", [], [], {}), "DSCT.TA": (_d(3000.0, 2940.0), "ILA", [], [], {"2026-12-29": 90.0}), "MZTF.TA": (_d(100.0, 101.0, last=28), "ILS", [], [], {}), "FIBI.TA": None}
_old_prices, scan.fetch_prices = scan.fetch_prices, lambda t: _kin[t]
kin = scan.kin_moves(bank, "2026-12-29")
assert [(n, c) for n, c, _ in kin] == [("לאומי", 2.0), ("דיסקונט", 1.03)], kin
assert scan.kin_moves(dict(bank, category="defense"), "2026-12-29") == []
scan.fetch_prices = _old_prices
block = scan.notify.sharp_block("בנק הפועלים", 2.59, 1.6, True, "new", None, [k[:2] for k in kin], 0.1, ".TA", "banks")
assert "מניות בנקים אחרות: לאומי" in block and "נראה כמו תנועה של כל הענף" in block, block
print("sector checks passed")

# similar past news: shown for the stock's latest story, and it calls only once promoted
t_m = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)
mem_m = {"byKey": {"pltr|contract|1": {"n": 6, "up": 4, "down": 1, "flat": 2, "sum1": 4.2, "n5": 5, "up5": 3, "down5": 1, "sum5": 6.0}},
         "examples": {"pltr|contract|1": [{"at": "2026-12-01T12:00:00Z", "title": "Palantir wins Army deal", "x1": 1.2, "x5": 2.0}]},
         "test": {"n": 75, "sessions": 13, "hit": 42.7, "habit": 46.7, "gainLow": -18, "gainHigh": 10, "promoted": False}}
ev_m = [{"stockId": "pltr", "at": "2026-12-17T12:00:00Z", "rule": "contract", "dir": 1, "title": "Palantir lands NATO contract"},
        {"stockId": "pltr", "at": "2026-12-14T12:00:00Z", "rule": "contract", "dir": 1, "title": "too old"}]
got_m = scan.memory_for(ev_m, "pltr", t_m, mem_m)
assert got_m and got_m["n"] == 6 and got_m["call"] == "up" and got_m["up"] == 67 and got_m["scope"] == "own", got_m
assert got_m["title"] == "Palantir lands NATO contract" and got_m["examples"][0]["x1"] == 1.2
assert scan.memory_for(ev_m, "eslt", t_m, mem_m) is None
habit_fc = {"dir": "flat", "confidence": 62, "basis": "base", "reason": "הרגל", "strong": True}
assert scan.memory_call(habit_fc, got_m, mem_m["test"]) is habit_fc, "not promoted: shown, not followed"
won = scan.memory_call(habit_fc, got_m, dict(mem_m["test"], promoted=True))
assert won["dir"] == "up" and won["basis"] == "memory" and won["confidence"] == 65 and not won["strong"], won
news_fc = {"dir": "up", "confidence": 60, "basis": "filing"}
assert scan.memory_call(news_fc, got_m, dict(mem_m["test"], promoted=True)) is news_fc, "a proven filing rule stays"
assert scan.news_dir({"dir": "up", "basis": "memory"}) is None, "a memory call is not a news call"
print("news memory checks passed")

# ---- judging waits for the official close, on each market's own clock ----------------------
from zoneinfo import ZoneInfo as _Z
_il, _ny = _Z("Asia/Jerusalem"), _Z("America/New_York")
bar = lambda tz, y, m, d, c: (datetime(y, m, d, tzinfo=tz), c)
utc = lambda y, m, d, hh, mm=0: datetime(y, m, d, hh, mm, tzinfo=timezone.utc)
ta_bars = [bar(_il, 2026, 12, 10, 10.0), bar(_il, 2026, 12, 11, 10.0), bar(_il, 2026, 12, 14, 10.3), bar(_il, 2026, 12, 18, 10.4)]
mon = {"at": "2026-12-14T07:00:00Z", "barDate": "2026-12-11", "priceAt": 10.0, "horizonDays": 1, "dir": "up"}
assert scan.judge_window(dict(mon), ta_bars[:3], ".TA", utc(2026, 12, 14, 15, 10)) is None, "17:10 in Tel Aviv: still trading"
assert scan.judge_window(dict(mon), ta_bars[:3], ".TA", utc(2026, 12, 14, 15, 50)) is None, "17:50: the closing price may not be in yet"
assert scan.judge_window(dict(mon), ta_bars[:3], ".TA", utc(2026, 12, 14, 16, 1))[2:] == (10.3, "2026-12-14")
fri = {"at": "2026-12-18T07:00:00Z", "barDate": "2026-12-14", "priceAt": 10.3, "horizonDays": 1, "dir": "up"}
assert scan.judge_window(dict(fri), ta_bars, ".TA", utc(2026, 12, 18, 12, 0)) is None, "Friday closes at 13:50; 14:00 is too soon"
assert scan.judge_window(dict(fri), ta_bars, ".TA", utc(2026, 12, 18, 12, 30))[2:] == (10.4, "2026-12-18"), "Friday 14:30 in Tel Aviv"
us_bars = [bar(_ny, 2026, 12, 11, 100.0), bar(_ny, 2026, 12, 14, 102.0)]
assert scan.judge_window(dict(mon, priceAt=100.0), us_bars, "", utc(2026, 12, 14, 21, 10)) is None, "16:10 in New York"
assert scan.judge_window(dict(mon, priceAt=100.0), us_bars, "", utc(2026, 12, 14, 21, 36))[2:] == (102.0, "2026-12-14")
# summer time moves the UTC hour, not the local one
su_ta = [bar(_il, 2026, 7, 6, 10.0), bar(_il, 2026, 7, 7, 10.2)]
su = {"at": "2026-07-07T06:00:00Z", "barDate": "2026-07-06", "priceAt": 10.0, "horizonDays": 1, "dir": "up"}
assert scan.judge_window(dict(su), su_ta, ".TA", utc(2026, 7, 7, 14, 50)) is None and scan.judge_window(dict(su), su_ta, ".TA", utc(2026, 7, 7, 15, 1))
su_us = [bar(_ny, 2026, 7, 6, 100.0), bar(_ny, 2026, 7, 7, 101.0)]
assert scan.judge_window(dict(su, priceAt=100.0), su_us, "", utc(2026, 7, 7, 20, 30)) is None and scan.judge_window(dict(su, priceAt=100.0), su_us, "", utc(2026, 7, 7, 20, 36))
# a news event at 17:10 in Tel Aviv still belongs to that day's session
assert scan._close_time(datetime(2026, 12, 14, tzinfo=_il), ".TA") > utc(2026, 12, 14, 15, 10)

# calls judged before the close are brought to the official close; a verdict that depended on it changes
late = utc(2026, 12, 19, 7)
early = [{"id": "a-2026-12-14", "stockId": "a", "at": "2026-12-14T07:00:00Z", "dir": "up", "horizonDays": 1, "signal": "macro",
          "priceAt": 10.0, "barDate": "2026-12-11", "priceAfter": 10.02, "targetDate": "2026-12-14", "outcome": "wrong",
          "resolvedAt": "2026-12-14T15:00:00Z", "newsDir": "down", "newsOk": False, "fillPrice": 10.1},
         {"id": "b-2026-12-14", "stockId": "b", "at": "2026-12-14T07:00:00Z", "dir": "up", "horizonDays": 1, "signal": "macro",
          "priceAt": 10.0, "barDate": "2026-12-11", "priceAfter": 10.3, "targetDate": "2026-12-14", "outcome": "correct",
          "resolvedAt": "2026-12-14T15:00:00Z"},
         {"id": "c-2026-11-02", "stockId": "a", "at": "2026-11-02T07:00:00Z", "dir": "up", "horizonDays": 1, "signal": "macro",
          "priceAt": 9.0, "barDate": "2026-10-30", "priceAfter": 9.5, "targetDate": "2026-11-02", "outcome": "correct",
          "resolvedAt": "2026-11-02T15:00:00Z"},
         {"id": "d-2026-12-18", "stockId": "a", "at": "2026-12-18T07:00:00Z", "dir": "up", "horizonDays": 1, "outcome": None,
          "priceAt": 10.3, "barDate": "2026-12-14"}]
snap = json.dumps(early[1:])
wts = {}
n_fix, n_flip = scan.settle_closes(early, {"a": (".TA", ta_bars), "b": (".TA", ta_bars)}, wts, late)
assert (n_fix, n_flip) == (1, 1), (n_fix, n_flip)
assert early[0]["outcome"] == "correct" and early[0]["priceAfter"] == 10.3 and early[0]["resolvedAt"] == "2026-12-14T15:00:00Z"
assert early[0]["newsOk"] is False and early[0]["trd"] == round((10.3 / 10.1 - 1) * 100, 2), early[0]
assert json.dumps(early[1:]) == snap, "a call already at the close, one whose session left the bars, and an open one are untouched"
assert scan.settle_closes(early, {"a": (".TA", ta_bars), "b": (".TA", ta_bars)}, wts, late) == (0, 0), "nothing left to correct"
print("official-close judging checks passed")

# ---- which news items stay in memory ----------------------------------------------------------
rn = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
def item(sid, i, hours, **kw):
    return dict({"id": f"{sid}{i}", "stockId": sid, "at": scan.iso(rn - timedelta(hours=hours)), "weight": 1, "dir": 0}, **kw)
flood = [item("nvda", i, i * 0.06) for i in range(500)]                       # 500 Nvidia items in 30 hours
flood += [item("poli", i, 24 * i + 5, weight=2, dir=1) for i in range(9)]     # one Hapoalim item a day
flood += [item("nvda", "big", 120, weight=4, dir=1, important=True),          # an important one from five days ago
          item("nvda", "old", 24 * 13, weight=2, dir=1),                      # past twelve days: forgotten
          item("eslt", "deal", 24 * 20, weight=4, dir=1, horizon="months"),   # a weighty item with a long effect: kept
          item("eslt", "small", 24 * 20, weight=2, dir=1, horizon="months")]  # a light one of that age: not
flood += [item("nvda", f"s{i}", 40 + i, weight=3, dir=1, story="same") for i in range(30)]   # one story told 30 times
kept = scan.retain_events(flood, rn)
ids = {e["id"] for e in kept}
assert [e["at"] for e in kept] == sorted((e["at"] for e in kept), reverse=True)
assert sum(e["stockId"] == "poli" for e in kept) == 9, "a quiet stock keeps all of its week"
assert sum(e["stockId"] == "nvda" for e in kept) == scan.KEEP_PER_STOCK and {f"nvda{i}" for i in range(scan.KEEP_NEWEST)} <= ids
assert "nvdabig" in ids and "nvdaold" not in ids and "esltdeal" in ids and "esltsmall" not in ids
assert sum(e.get("story") == "same" for e in kept) == 2, "one story does not fill the memory"
# ... but the report of it that rang stays on the page for five days, outside the memory
rung = [item("nvda", "r1", 60, weight=3, dir=1, story="same", title="The report that rang" + "." * 150), item("nvda", "r2", 144, weight=3, dir=1, story="same", title="It rang six days ago")]
log = [{"s": "nvda", "t": rung[0]["title"][:140], "at": rung[0]["at"]}, {"s": "nvda", "t": rung[1]["title"], "at": rung[1]["at"]}, {"s": "amd", "t": "x", "at": rung[0]["at"]}]
kept = scan.retain_events(flood + rung, rn)
assert not {"nvdar1", "nvdar2"} & {e["id"] for e in kept}
out = scan.still_shown(flood + rung, kept, log, rn)
assert [(e["id"], e["shown"]) for e in out] == [("nvdar1", 1)] and "shown" not in rung[0] and scan.still_shown(out, kept, log, rn) == out
assert scan.still_shown(flood + rung, kept + rung, log, rn) == [] and scan.still_shown(flood + rung, kept, None, rn) == []
# the ceiling on all together is taken from those who have the most, and the quiet ones keep their few, however old
kept = scan.retain_events(flood + [item(f"s{k}", i, i) for k in range(20) for i in range(80)], rn)
many = {sid: sum(e["stockId"] == sid for e in kept) for sid in {e["stockId"] for e in kept}}
assert scan.MAX_EVENTS - 21 <= len(kept) <= scan.MAX_EVENTS and many["poli"] == 9 and many["eslt"] == 1 and "esltdeal" in {e["id"] for e in kept}, many
assert len({n for sid, n in many.items() if sid not in ("poli", "eslt")}) == 1 and {f"nvda{i}" for i in range(scan.KEEP_NEWEST)} <= {e["id"] for e in kept}, many
# ... and what it had taken from them before comes back once, from the archive
gone = [item("poli", "deal", 24 * 12, weight=4, dir=1, horizon="weeks", title="A deal", via="google"), item("poli", "old", 30, past="2026-11-02", via="google"), item("poli", "later", 50, via="backfill"),
        item("poli", "ancient", 24 * 40, weight=4, horizon="weeks", via="google"), item("poli", "ahead", -3, via="google"), item("nvda", "x", 30, via="google"),
        item("macro", "m", 30, via="google"), item("sold", "s", 30, via="google")]
back = scan.bring_back(flood, gone + [flood[500]], {"poli": {}, "nvda": {}}, rn)
assert [e["id"] for e in back] == ["polideal"] and back[0]["impact"] == "up" and back[0]["url"] == back[0]["summary"] == "", back
assert "polideal" in {e["id"] for e in scan.retain_events(flood + back, rn)}
print("news memory size checks passed")

# ---- the day's reading calls follow the news, and the best headline of every stock is read first -------------
il = lambda hh, mm=0: datetime(2026, 12, 21, hh, mm, tzinfo=scan.IL)
cap = scan.MODEL_DAILY_CAP - scan.JUDGE_DAILY - scan.MODEL_RESERVE - scan.BACKFILL_DAILY
al = scan.classify_allowance
assert al(il(0, 0)) == scan.PACE_START and al(il(23, 59)) in (cap - 1, cap), "the last call is kept for the end of the day"
assert [al(il(h)) for h in range(24)] == sorted(al(il(h)) for h in range(24)), "never goes down within a day"
assert al(il(7)) <= 20, "the quiet hours take little"
assert al(il(21)) <= cap - 12, "calls are left for the end of the US session and the results after it"
assert al(il(24 - 1)) - al(il(15)) >= 2 * (al(il(15)) - al(il(7))) * 0.6, "the US session gets the larger share"
assert al(il(2)) - al(il(0)) >= 4, "the two hours after the US close are read at full pace"
sb = {"poli": {"focus": True}, "nvda": {}, "ktos": {}}
cand = ([{"id": f"n{i}", "stockId": "nvda", "at": f"2026-12-21T10:{i:02d}:00Z", "norule": True, "weight": 1, "quality": 0.7} for i in range(20)]
        + [{"id": "nbig", "stockId": "nvda", "at": "2026-12-21T09:00:00Z", "norule": False, "weight": 4, "quality": 0.7},
           {"id": "k1", "stockId": "ktos", "at": "2026-12-21T08:00:00Z", "norule": True, "weight": 1, "quality": 0.6},
           {"id": "k2", "stockId": "ktos", "at": "2026-12-21T08:30:00Z", "norule": True, "weight": 1, "quality": 1.0},
           {"id": "p1", "stockId": "poli", "at": "2026-12-21T07:00:00Z", "norule": True, "weight": 1, "quality": 0.6}])
order = [e["id"] for e in scan.reading_order(cand, sb)]
assert order[:3] == ["p1", "nbig", "k2"], order[:5]            # the focus stock, then each stock's best
assert order[3:5] == ["n19", "k1"] and sorted(order) == sorted(e["id"] for e in cand), order[:6]
# the reader's share shrinks when the other callers take more than theirs, and the pace still ends at midnight
scan.CALLS.clear()
scan.BUDGET["used"] = 0
assert scan.read_cap() == scan.READ_CAP == cap
scan.BUDGET["used"] = scan.MODEL_RESERVE - scan.CALLS_KEPT          # the others used exactly their share
assert scan.read_cap() == scan.READ_CAP
over = scan.MODEL_RESERVE - scan.CALLS_KEPT + 10                     # ... and ten more than it
scan.BUDGET["used"] = over
assert scan.read_cap() == scan.READ_CAP - 10 and al(il(23, 59)) in (scan.READ_CAP - 11, scan.READ_CAP - 10)
scan.CALLS.update(read=40, backfill=5)
scan.BUDGET["used"] = 45 + over
assert scan.read_cap() == scan.READ_CAP - 10, "its own calls and the old headlines' are not the others'"
scan.CALLS.clear()
scan.BUDGET["used"] = 500
assert scan.read_cap() == 0 and al(il(12)) == 0
scan.BUDGET["used"] = 0
print("reading pace and order checks passed")

# past the hour's pace, live news still gets one call when the reader has been silent for 45 minutes.
# The pace is the reader's own: calls made by the analyses and the summaries are not held against it.
asked = []
def counting_model(models, system, user, max_tokens=0):
    asked.append(1)
    return {"items": []}
real_ask, real_allow = scan.ask_model, scan.classify_allowance
scan.ask_model, scan.classify_allowance = counting_model, lambda now=None: 20
mk_c = lambda i: {"id": f"c{i}", "stockId": "nvda", "at": "2026-12-21T10:00:00Z", "title": f"headline {i}", "source": "Reuters",
                  "norule": True, "weight": 1, "quality": 1.0, "classifiedBy": "rules"}
ago = lambda m: (datetime.now(timezone.utc) - timedelta(minutes=m)).isoformat(timespec="seconds")
def reading(read=0, backfill=0, total=None):
    scan.CALLS.clear()
    scan.CALLS.update(read=read, backfill=backfill)
    scan.BUDGET["used"] = read + backfill if total is None else total
    asked.clear()
reading(read=30)
scan.LLM["ok"] = ago(10)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert asked == [], "past the pace and the reader answered ten minutes ago: wait"
scan.LLM["ok"] = ago(50)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert asked == [1] and scan.CALLS["read"] == 31, "silent for 50 minutes: one call, not three"
reading(read=30)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}}, 0)
assert asked == [], "old headlines get only the calls they were granted"
scan.refine_with_model([mk_c(i) for i in range(80)], {"nvda": {}}, 2)
assert asked == [1, 1] and scan.CALLS == {"read": 30, "backfill": 2}, scan.CALLS
reading(read=scan.READ_CAP)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert asked == [], "the reader's calls for the day are used up"
reading(read=5)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert len(asked) == scan.CLASSIFY_MAX_CALLS and scan.CALLS["read"] == 5 + scan.CLASSIFY_MAX_CALLS, "under the pace: as before"
# forty calls by the analyses and the summaries do not slow the reader down ...
reading(read=5, total=45)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert len(asked) == scan.CLASSIFY_MAX_CALLS, "the reader is paced on its own five calls, not on the day's 45"
# ... but the day's ceiling holds for everyone, and its last calls are not the reader's
reading(read=5, total=scan.MODEL_DAILY_CAP - scan.CALLS_KEPT)
scan.refine_with_model([mk_c(i) for i in range(40)], {"nvda": {}})
assert asked == []
scan.ask_model, scan.classify_allowance = real_ask, real_allow
reading()
print("reader idle checks passed")

# old headlines keep a few calls a day of their own, in the quiet hours, and live news is not charged for them
real_ask = scan.ask_model
took = []
def reading_model(models, system, user, max_tokens=0):
    took.append(1)
    scan.BUDGET["used"] += 1
    return {"items": [{"i": i, "relevant": True, "type": "other", "dir": 0, "weight": 1} for i in range(len(json.loads(user)))]}
scan.ask_model = reading_model
scan.llm_ready = lambda: True
qd = lambda n: [{"id": f"q{i}", "stockId": "amd", "at": "2026-11-20T10:00:00Z", "title": f"old headline {i}", "source": "Reuters",
                 "norule": True, "weight": 1, "quality": 1.0, "classifiedBy": "rules", "via": "backfill"} for i in range(n)]
wl = [{"id": "amd", "name": "AMD", "status": "traded", "queries": ["AMD"], "match": ["amd"]}]
night = datetime(2026, 12, 21, 3, 0, tzinfo=scan.IL)
reading(read=scan.classify_allowance(night) + 3)                  # live news is already past its pace
bfq = {"v": 2, "i": 1, "seen": 50, "inWindow": 50, "kept": 0, "queue": qd(200), "anchor": "2026-12-09", "at": "2026-12-20", "used": 9}
out_bf, arch = scan.backfill_step(bfq, wl, {"amd": wl[0]}, night, "2026-12-21")
assert len(took) == min(scan.BACKFILL_DAILY, scan.CLASSIFY_MAX_CALLS) and out_bf["used"] == len(took) and len(arch) == 16 * len(took), (len(took), out_bf["used"])
out_bf, _ = scan.backfill_step(out_bf, wl, {"amd": wl[0]}, night, "2026-12-21")
assert out_bf["used"] == scan.BACKFILL_DAILY == scan.CALLS["backfill"], "the rest of the day's own calls"
n_before = len(took)
out_bf, _ = scan.backfill_step(out_bf, wl, {"amd": wl[0]}, night, "2026-12-21")
assert len(took) == n_before, "its own calls are used up: it waits for spare ones"
noon = datetime(2026, 12, 21, 12, 0, tzinfo=scan.IL)
reading(read=scan.classify_allowance(noon))
took.clear()
day_bf, _ = scan.backfill_step(dict(bfq, at="2026-12-21"), wl, {"amd": wl[0]}, noon, "2026-12-21")
assert took == [] and day_bf["used"] == 0, "outside the quiet hours it takes only what live news leaves"
reading(read=scan.classify_allowance(noon) - scan.BACKFILL_SPARE - 2)
took.clear()
day_bf, _ = scan.backfill_step(dict(bfq, at="2026-12-21"), wl, {"amd": wl[0]}, noon, "2026-12-21")
assert took == [] and day_bf["used"] == 0, "two calls to spare on a trading day: they are not taken while alerts wait"
saturday = datetime(2026, 12, 19, 12, 0, tzinfo=scan.IL)
reading(read=scan.classify_allowance(saturday) - scan.BACKFILL_SPARE - 2)
took.clear()
day_bf, _ = scan.backfill_step(dict(bfq, at="2026-12-19"), wl, {"amd": wl[0]}, saturday, "2026-12-19")
assert len(took) == 2 and day_bf["used"] == 2, "live news left two calls unused: old headlines take exactly those"
# live news: the calls old headlines took are not held against its pace
scan.classify_allowance = lambda now=None: 20
scan.LLM["ok"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds")
reading(read=18, backfill=5)
took.clear()
scan.refine_with_model([dict(e, via="google") for e in qd(10)], {"amd": wl[0]})
assert len(took) == 1, "18 live calls against a pace of 20: read"
reading(read=23)
took.clear()
scan.refine_with_model([dict(e, via="google") for e in qd(10)], {"amd": wl[0]})
assert took == [], "23 live calls against a pace of 20: wait"
scan.ask_model, scan.classify_allowance = real_ask, real_allow
reading()
print("backfill allotment checks passed")


# ---- a headline the reader did not get to waits for a later call instead of being dropped ----------------
wnow = datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc)
def hd(i, sid="nvda", hours=0.2, title=None, **kw):
    return dict({"id": f"h{i}", "stockId": sid, "at": scan.iso(wnow - timedelta(hours=hours)), "foundAt": scan.iso(wnow - timedelta(hours=hours)),
                 "title": title or f"{i}alpha {i}beta {i}gamma {i}delta", "source": "Small Blog", "norule": True, "weight": 1, "quality": 0.5,
                 "classifiedBy": "rules", "via": "google"}, **kw)
sbw = {"nvda": {"name": "Nvidia", "nameEn": "Nvidia", "match": ["nvidia"]}, "poli": {"name": "Hapoalim", "focus": True}}
answered = []
def model_reads(models, system, user, max_tokens=0):
    items = json.loads(user)
    answered.append([it["headline"] for it in items])
    scan.BUDGET["used"] += 1
    return {"items": [{"i": it["i"], "relevant": not it["headline"].startswith("7alpha"), "type": "other", "dir": 0, "weight": 2} for it in items]}
real_ask, real_allow, real_ready = scan.ask_model, scan.classify_allowance, scan.llm_ready
scan.ask_model, scan.llm_ready = model_reads, (lambda: True)
scan.LLM.pop("exhausted", None); scan.LLM.pop("badKey", None)
scan.LLM["ok"] = scan.iso(datetime.now(timezone.utc))            # the reader answered a moment ago
scan.READ_IDS.clear()
scan.classify_allowance = lambda now=None: 20
# 1. the hour's calls are used up: nothing is read, and the headlines wait, the one with a keyword as well
reading(read=50)
first = [hd(i) for i in range(5)] + [hd("r", norule=False, weight=3, quality=0.7), hd("f", via="finnhub")]
kept, wait1, c1 = scan.read_with_queue(first, [], sbw, wnow, feed_ids={"hf"})
assert kept == [] and sorted(e["id"] for e in wait1) == [f"h{i}" for i in range(5)] + ["hr"], (kept, wait1)
assert c1 == {"read": 0, "kept": 0, "lost": 0, "lostRep": 0}, c1
# 2. a later scan has calls: the waiting ones are read with the new one, the stock in focus first
scan.READ_IDS.clear()
reading(read=5)
answered.clear()
kept, wait2, c2 = scan.read_with_queue([hd(7, sid="poli"), hd(8, sid="poli")], wait1, sbw, wnow + timedelta(minutes=15), set())
assert [len(a) for a in answered] == [8] and wait2 == [] and c2 == {"read": 8, "kept": 7, "lost": 0, "lostRep": 0}, (answered, wait2, c2)
assert sorted(e["id"] for e in kept) == ["h0", "h1", "h2", "h3", "h4", "h8", "hr"] and all(e["classifiedBy"] == "model" for e in kept), "h7 was judged irrelevant"
# 3. a headline that has waited a day, and one whose stock left the list, are given up; the count says so
old_q = [hd(20, hours=25), hd(21, sid="gone"), hd(22)]
reading(read=50)
kept, wait3, c3 = scan.read_with_queue([], old_q, sbw, wnow, set())
assert kept == [] and [e["id"] for e in wait3] == ["h22"] and (c3["read"], c3["lost"]) == (0, 2)
# 4. without a model nothing waits: it is as it was (dropped), and counted
scan.llm_ready = lambda: False
kept, wait4, c4 = scan.read_with_queue([hd(30), hd(31)], [], sbw, wnow, set())
assert kept == [] and wait4 == [] and c4["lost"] == 2
# 5. the queue has a ceiling: the least promising are given up
scan.llm_ready = lambda: True
kept, wait5, c5 = scan.read_with_queue([hd(100 + i) for i in range(scan.WAIT_MAX + 7)], [], sbw, wnow, set())
assert len(wait5) == scan.WAIT_MAX and c5["lost"] == 7 and c5["lostRep"] == 0
print("waiting queue checks passed")

# ---- a story the model has already read waits behind the ones that tell something new -----------------------
stored = [{"id": "s1", "stockId": "nvda", "at": scan.iso(wnow - timedelta(hours=3)), "classifiedBy": "model",
           "title": "Congress passes bill tightening chip export controls on Nvidia"},
          {"id": "s2", "stockId": "nvda", "at": scan.iso(wnow - timedelta(hours=3)), "classifiedBy": "rules",
           "title": "Nvidia unveils robotics platform for factories"},                      # stored, but nobody read it
          {"id": "s3", "stockId": "nvda", "at": scan.iso(wnow - timedelta(hours=80)), "classifiedBy": "model",
           "title": "Nvidia quarterly revenue forecast beats estimates"}]                   # read, but days ago
flood = [hd("a", title="House approves chip export controls bill, Nvidia shares slip"),      # the story s1 told
         hd("b", title="Nvidia robotics platform for factories unveiled"),                  # s2 was never read: new
         hd("c", title="Nvidia revenue forecast beats estimates again"),                    # s3 is old: new
         hd("d", title="Samsung wins Nvidia memory chip supply order", quality=0.7),
         hd("e", title="Nvidia memory chip supply order goes to Samsung"),                  # tells d's story, worse source
         hd("g", title="Congress chip export controls bill passes, Nvidia reacts", quality=0.95, source="Reuters")]
scan.mark_repeats(flood, stored, sbw)
assert {e["id"]: e["rep"] for e in flood} == {"ha": 2, "hb": 0, "hc": 0, "hd": 0, "he": 1, "hg": 0}, {e["id"]: e["rep"] for e in flood}
assert [e["id"] for e in scan.reading_order(flood, sbw)] == ["hg", "hd", "hb", "hc", "he", "ha"], [e["id"] for e in scan.reading_order(flood, sbw)]
# with one call to spend, the new stories are read and the repeats wait; when the queue overflows, repeats go first
scan.READ_IDS.clear()
reading(read=19)
answered.clear()
many = [hd(200 + i, title=f"Nvidia {i}zeta {i}kappa {i}sigma") for i in range(15)] + [flood[3], flood[0], flood[4]]
kept, wait6, c6 = scan.read_with_queue(many, [], sbw, wnow, set(), stored)
assert len(answered) == 1 and not any("export controls" in h or "goes to Samsung" in h for h in answered[0]), answered
assert sorted(e["id"] for e in wait6) == ["ha", "he"] and all(e["rep"] for e in wait6) and all("rep" not in e for e in kept)
reading(read=50)
scan.READ_IDS.clear()
big = [hd(300 + i, title=f"Nvidia {i}omega {i}theta {i}lambda") for i in range(scan.WAIT_MAX - 1)] + [hd("d2", title="Samsung wins Nvidia memory chip supply order", quality=0.7), dict(flood[0]), dict(flood[4])]
kept, wait7, c7 = scan.read_with_queue(big, [], sbw, wnow, set(), stored)
assert c7["lost"] == 0 and c7["lostRep"] == 2 and len(wait7) == scan.WAIT_MAX and not any(e["rep"] for e in wait7), c7
scan.ask_model, scan.classify_allowance, scan.llm_ready = real_ask, real_allow, real_ready
reading()
scan.READ_IDS.clear()
print("repeat story checks passed")

# ---- results and listings the company's own filings date to long ago ----
def quarters(*days):
    return [[f"{d}T21:00:00Z", "8-K", "2.02,9.01"] for d in days]
sec_f = {"PLTR": {"f": [["2020-08-25T20:59:18Z", "S-1", ""], ["2020-09-30T10:06:31Z", "424B4", ""]]
                  + quarters("2025-08-04", "2025-11-03", "2026-02-02", "2026-05-04", "2026-08-03", "2026-11-02") + [["2026-11-20T21:00:00Z", "8-K", "5.02"]]},
         "ANT": {"f": [["2026-10-26T13:00:11Z", "S-1", ""], ["2026-11-19T11:05:50Z", "424B4", ""], ["2026-11-25T21:10:29Z", "8-K", "1.01,7.01"]]},
         "AVAV": {"f": quarters("2025-09-09", "2025-12-09", "2026-03-10", "2026-06-29", "2026-09-09", "2026-12-08")},
         "NVDA": {"f": [["2021-03-01T10:00:00Z", "424B5", ""]] + quarters("2025-11-19", "2026-02-25", "2026-05-20", "2026-08-26", "2026-11-17") + [["2026-12-09T21:41:29Z", "10-Q", ""]]},
         "NEW": {"f": quarters("2026-08-01", "2026-11-01")}, "X": {}}
dates = scan.filing_dates(sec_f)
assert len(dates["PLTR"].pop("filed")) == 6 and dates["ANT"].pop("filed") == ["2026-11-25T21:10:29Z"]
assert dates["PLTR"].pop("chiefs") == "2026-11-20T21:00:00Z"
assert dates["PLTR"] == {"last": "2026-11-02T21:00:00Z", "due": "2027-01-25T21:00:00Z", "listed": "2020-09-30T10:06:31Z"}, dates["PLTR"]
assert dates["AVAV"]["due"] == "2027-02-11T21:00:00Z", "72 days, not 90, is the shortest it ever took"
assert dates["ANT"] == {"listed": "2026-11-19T11:05:50Z"} and dates["NVDA"]["last"] == "2026-12-09T21:41:29Z" and "due" not in dates["NEW"] and dates["X"] == {}
by_t = {"pltr": {"ticker": "PLTR", "nameEn": "Palantir"}, "ant": {"ticker": "ANT", "nameEn": "Anthropic"}, "nvda": {"ticker": "NVDA", "nameEn": "NVIDIA"},
        "new": {"ticker": "NEW", "nameEn": "New"}, "iai": {}, "poli": {"ticker": "POLI.TA"}}
def story_of(sid, title, at="2026-12-25T03:40:39Z", rule="earnings", **kw):
    return dict({"id": title[:20], "stockId": sid, "at": at, "title": title, "rule": rule, "kind": "fact", "subject": 2, "weight": 4, "dir": 1,
                 "important": True, "classifiedBy": "model", "source": "TradingKey"}, **kw)
aged = [story_of("pltr", "Palantir Q2 2026: Revenue $1.935B (+93%)"), story_of("nvda", "Nvidia Q4 Guidance: $130B, No China Compute"),
        story_of("ant", "Anthropic Prices $83 IPO Above Range for Nasdaq Debut", rule="ipo", weight=5),
        story_of("ant", "Anthropic announces price of $83 per share for IPO", rule="ipo"), story_of("ant", "Anthropic IPO Filing Shows Customers Paying Over $1M", rule="ipo")]
before_old = [dict(e) for e in aged]
assert scan.mark_old_news(aged, by_t, dates) == 5 and all(e["weight"] == 2 and not e["important"] and e["noAlert"] == "past" and e["kind"] == "recap" for e in aged), aged
assert aged[0]["past"] == "2026-11-02" and aged[1]["past"] == "2026-12-09" and aged[2]["past"] == "2026-11-19" and scan.mark_old_news(aged, by_t, dates) == 0
aged[0].update(weight=4, important=True, kind="fact")                       # read again by the model: still old
assert scan.mark_old_news(aged, by_t, dates) == 1 and not aged[0]["important"] and aged[0]["was"]["weight"] == 4
# a filing turns up beside it: it is what it was before
assert scan.mark_old_news(aged, by_t, dates, {"pltr": ["2026-12-24T21:10:00Z"]}) == 0 and aged[0] == before_old[0] and aged[1]["past"], aged[0]
assert scan.mark_old_news([dict(before_old[0])], by_t, dates, {}, {"pltr": scan.parse_iso("2026-12-23T21:00:00Z")}) == 0, "its results are expected these days"
news = [story_of("pltr", "Palantir raises guidance", at="2026-11-04T10:00:00Z"),                      # the results themselves
        story_of("pltr", "Palantir Q4 revenue up 90%", at="2027-01-26T21:30:00Z"),                    # new ones may be out
        story_of("pltr", "Palantir cuts its 2026 guidance", at="2026-12-16T21:30:00Z"), story_of("pltr", "Palantir reports preliminary Q4 revenue"),
        story_of("nvda", "Nvidia's quarterly report arrived late, and it came with big warnings for investors", at="2026-12-26T11:03:00Z"),
        story_of("nvda", "Oracle reports strong AI demand, boosting Nvidia", subject=1), story_of("nvda", "Oracle reports strong AI demand, boosting Nvidia"),
        story_of("nvda", "Nvidia to post record results, says analyst", kind="opinion"),
        story_of("nvda", "Nvidia revenue soars", classifiedBy="rules"), story_of("new", "New posts record results"),
        story_of("ant", "Anthropic lockup release: 303 million shares since the IPO", rule="ipo"),
        story_of("ant", "QQQ Holders Start Owning Anthropic on Dec. 21, After the Stock Already Ran 62.2% Above Its $83 IPO Price", rule="ipo"),
        story_of("ant", "Anthropic files for a secondary offering after its IPO", rule="ipo"),
        story_of("ant", "Anthropic revenue grew 600% in 2026"),                                       # it has filed no results yet
        story_of("ant", "Anthropic signs a contract", rule="contract"), story_of("iai", "IAI IPO moves ahead", rule="ipo"),
        story_of("poli", "Bank Hapoalim posts results"), story_of("macro", "Inflation report", rule="earnings")]
assert scan.mark_old_news(news, by_t, dates) == 0 and all(e["important"] for e in news), [e["title"] for e in news if e.get("past")]
assert scan.mark_old_news([dict(before_old[0])], by_t, {}) == 0, "without the dates nothing is called old"
# an article that speaks of the listing as still to come was written before it, whatever kind of news it was read as
to_come = ["Anthropic Hits $16.8B Revenue Ahead Of Planned Holiday Listing: Report", "Robinhood Battles Rival Brokers To Secure Retail Allocations Ahead Of Anthropic IPO",
           "Anthropic and OpenAI sketch plans to share their wealth ahead of IPOs", "Anthropic Eyes IPO Price Above $80 Per Share On Strong Demand: Report",
           "Anthropic Prepares for Landmark IPO: A Test of AI\u2019s Financial Viability"]
aged = [story_of("ant", x, rule=r, kind=k, at="2027-01-01T07:33:00Z") for x in to_come for r, k in (("other", "plan"), ("deal", "fact"))]
assert scan.mark_old_news(aged, by_t, dates) == 10 and {e["past"] for e in aged} == {"2026-11-19"}, [e["title"] for e in aged if not e.get("past")]
after = ["DeepSeek Plans a $250 Billion Shanghai IPO. It\u2019s No Reason for Anthropic Stock Investors to Panic.", "Here\u2019s How Anthropic Holders Are Getting OpenAI Exposure Ahead Of Its 2027 IPO",
         "Anthropic Eyes Worst Drop Since IPO, Snaps Six-Day Win Streak", "SEC Asked Extensive Questions Around Anthropic\u2019s Compute Deals Before IPO",
         "SEC pressed Anthropic on $900B compute bill in all six pre-IPO letters", "Analysts set Anthropic price targets of $140 to $185 after IPO quiet period ends",
         "OpenAI Eyes Early 2027 IPO After Anthropic's Successful Debut", "Anthropic shares fall ahead of IPO lock-up expiry"]
later = [story_of("ant", x, rule="deal", at="2027-01-01T07:33:00Z") for x in after]
assert scan.mark_old_news(later, by_t, dates) == 0, [e["title"] for e in later if e.get("past")]
assert scan.mark_old_news([story_of("ant", to_come[0], rule="deal", at="2026-11-18T07:00:00Z")], by_t, dates) == 0 == scan.mark_old_news([story_of("nvda", "Nvidia backs Crusoe ahead of IPO", rule="deal")], by_t, dates)
# a title that says the shares went the other way is no reason for a move
up8 = {"at": "2026-12-23T15:05:00Z", "changePct": 8.1, "id": "x"}
slip = story_of("ant", "Anthropic Shares Slip Below IPO Price, Raising Questions", at="2026-12-23T03:57:44Z", rule="ipo", dir=0, kind=None)
assert not scan.explains(slip, up8) and scan.explains(slip, dict(up8, changePct=-8.1)) and scan.explains(dict(slip, title="Anthropic opens an office"), up8)
assert [scan.says_move(t) for t in ("AMD stock jumps", "\u05de\u05e0\u05d9\u05d9\u05ea \u05d0\u05dc \u05e2\u05dc \u05e6\u05e0\u05d7\u05d4", "Chip costs fall", "AMD shares rise after they fell: AMD stock fell")] == [1, -1, 0, 0]
print("old story checks passed")

# ---- a change at the head of a company, reported again weeks later ----
sec_n = {"NVDA": {"f": [["2026-11-12T13:52:41Z", "8-K", "5.02,9.01"], ["2026-11-17T21:20:51Z", "8-K", "2.02,9.01"], ["2026-11-23T13:57:54Z", "8-K", "5.02,9.01"], ["2026-12-09T21:39:34Z", "8-K", "5.02"]]}}
d_n = scan.filing_dates(sec_n)
assert d_n["NVDA"]["chiefs"] == "2026-12-09T21:39:34Z"
gone = lambda **kw: dict(story_of("nvda", "Jensen Huang resigns in blow to AI boom he helped foster", at="2026-12-25T08:07:04Z"),
                         **{"rule": "management", "weight": 5, "dir": -1, "foundAt": "2026-12-27T00:30:00Z", **kw})
again_g = gone()
assert scan.mark_old_news([again_g], by_t, d_n) == 1 and again_g["past"] == "2026-12-09" and again_g["weight"] == 2 and not again_g["important"], again_g
assert scan.mark_old_news([again_g], by_t, d_n, {"nvda": ["2026-12-28T13:00:00Z"]}) == 0 and again_g == gone(), "a filing these days: it may be true"
for e, dd, why in ((gone(foundAt="2026-12-25T08:30:00Z"), d_n, "found at once: it rings, whatever was filed before"), (gone(), {"NVDA": {"last": "2026-11-17T21:20:51Z"}}, "no such change was filed"),
                   (gone(), {"NVDA": {"chiefs": "2026-05-01T21:00:00Z"}}, "one of long ago says nothing about this one"), (gone(subject=1), d_n, "about another company"),
                   (gone(rule="statement"), d_n, "not a change of chief"), (gone(title="Nvidia Stock Plummets After Reports Jensen Huang Had More Affairs"), d_n, "news about him, not a change")):
    was = dict(e)
    assert scan.mark_old_news([e], by_t, dd) == 0 and e == was, why
# ... or as the background of something else, found at once
since = lambda title, **kw: gone(**dict({"title": title, "foundAt": "2026-12-25T09:00:00Z"}, **kw))
bg = since("After Jensen Huang's Resignation, the 'Trillion-Dollar Banquet' Becomes a Thing of the Past")
assert scan.mark_old_news([bg], by_t, d_n) == 1 and bg["past"] == "2026-12-09"
for e, dd, why in ((since("After Huang's Resignation, Nvidia Names Colette Kress Interim CEO"), d_n, "the rest tells of another change"),
                   (since("Jensen Huang resigns after a board meeting"), d_n, "the change itself, found at once"), (since("After a Record Quarter, Nvidia Hires a New CFO"), d_n, "no change behind it"),
                   (since("After Huang's Resignation, Nvidia Slides", at="2026-12-12T09:00:00Z", foundAt="2026-12-12T09:05:00Z"), d_n, "days after a filing"),
                   (since("After Huang's Resignation, Nvidia Slides"), {"NVDA": {"last": "2026-11-17T21:20:51Z"}}, "none was filed yet")):
    was = dict(e)
    assert scan.mark_old_news([e], by_t, dd) == 0 and e == was, why
print("change of chief checks passed")

# ---- a listing of weeks ago, and an old article under a new date ----
ipo = lambda title, **kw: story_of("ant", title, at="2026-12-29T15:09:07Z", rule="ipo", **kw)
back = [ipo("Anthropic (ANT) Debuts At $93.5 Billion In One Of 2026\u2019s Biggest IPOs", weight=5), ipo("Anthropic Pre-IPO ETFs Draw $8 Billion Before Record $81.3 Billion Nasdaq Debut")]
assert scan.mark_old_news(back, by_t, dates) == 2 and {e["past"] for e in back} == {"2026-11-19"}
kept_ = [ipo("Anthropic Shares Fall 11.2% on Nasdaq-100 Debut"), ipo("Anthropic-backed startup debuts on Nasdaq", subject=1), story_of("ant", "Anthropic debuts a new model", rule="product"),
         story_of("ant", "Anthropic debuts on Nasdaq", at="2026-11-20T15:00:00Z", rule="ipo")]
assert scan.mark_old_news(kept_, by_t, dates) == 0, [e["title"] for e in kept_ if e.get("past")]
kept_rows = [{"id": "fed", "at": "2026-12-11T01:06:00Z"}, {"id": "doj", "at": "2026-12-02T08:00:00Z"}, {"id": "near", "at": "2026-12-26T20:00:00Z"}, {"id": "why", "at": "2026-12-01T08:00:00Z"}]
fresh_ = [story_of("macro", "Fed holds interest rates steady", rule="macro", id="fed", at="2026-12-18T13:51:46Z"), story_of("nvda", "Nvidia subpoenaed by Justice Department", rule="legal", id="doj", at="2026-12-27T13:06:10Z"),
          story_of("nvda", "Nvidia wins", rule="contract", id="near", at="2026-12-27T13:06:10Z"), story_of("nvda", "Why Nvidia stock fell today", rule="move", kind="move", id="why", at="2026-12-27T13:06:10Z"),
          story_of("iai", "IAI wins a contract", rule="contract", id="new", at="2026-12-27T13:06:10Z")]
plain_ = [dict(e) for e in fresh_]
scan.mark_redated(fresh_, lambda: kept_rows)
assert scan.mark_old_news(fresh_, by_t, {}) == 2 and [e.get("past") for e in fresh_] == ["2026-12-11", "2026-12-02", None, None, None] and fresh_[2:] == plain_[2:], fresh_
assert scan.mark_old_news(fresh_, by_t, {}) == 0 and fresh_[0]["noAlert"] == "past" and not fresh_[0]["important"], "it stays marked"
asked_ = []
scan.mark_redated([story_of("nvda", "Small news", weight=2)], lambda: asked_.append(1))
assert asked_ == [], "the archive is opened only when a weighty headline came"
scan.mark_redated([story_of("nvda", "Nvidia wins", rule="contract")], lambda: None)
print("re-dated story checks passed")

# ---- a story that comes round again after more than the told list's three days ----
shelf = [story_of("krmn", t, rule="contract", id=f"k{i}", at=f"2026-12-21T{12 + i}:00:00Z", source=src) for i, (t, src) in enumerate([
    ("Karman Space & Defense secures four long-term agreements worth about USD 950m in 2026", "Reuters"), ("Karman Holdings Jumps 8.6% After Securing $950 Million in Multiyear Defense Agreements", "Barron's"),
    ("Karman Space & Defense Secures Four Long-Term Agreements Valued at Approximately $950 Million", "GlobeNewswire")])]
shelf += [story_of("macro", t, rule="geopolitics", id=f"h{i}", at="2026-12-22T09:00:00Z", source=src) for i, (t, src) in enumerate([
    ("US House passes chip export control bill 331-0, sending it to Trump", "AP"), ("House Passes China Chip Export Bill 331-0, Sending It to President Trump", "Nikkei")])]
shelf += [story_of("ant", t, rule="deal", id=f"l{i}", at="2026-12-16T18:00:00Z", source=src) for i, (t, src) in enumerate([
    ("Anthropic in talks for $17 billion financing to buy Nvidia chips", "Bloomberg"), ("Anthropic seeks US$17 billion debt deal to buy Nvidia chips", "FT"), ("Goldman, Apollo Weigh $17 Billion Chip Debt Deal for Anthropic", "WSJ")])]
shelf += [story_of("macro", t, rule="macro", id=f"f{i}", at="2026-12-14T19:00:00Z", source=src) for i, (t, src) in enumerate([
    ("Fed raises interest rates in 10-2 vote", "Reuters"), ("Fed Raises Interest Rates in 10-2 Vote", "CNBC")])]
shelf += [story_of("pltr", "Palantir raises 2026 revenue forecast after sales nearly double", rule="earnings", id="p1", at="2026-11-02T21:40:00Z", source="Investing.com")]
names_ = {w for x in shelf for w in [x["stockId"]]}
again_ = lambda sid, title, rule, at="2026-12-29T06:00:00Z", **k: story_of(sid, title, rule=rule, id="new", at=at, **k)
def retold_day(e, rows=shelf, more=()):
    e = dict(e)
    scan.mark_retold([e, *more], lambda: rows, by_t, dates)
    return (e.get("first") or e.get("guided") or "")[:10]
assert retold_day(again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract")) == "2026-12-21"
assert retold_day(again_("macro", "House Passes Chip Export Bill 331-0, Sending It to Trump", "geopolitics", "2026-12-30T16:18:00Z")) == "2026-12-22"
assert retold_day(again_("ant", "Anthropic in talks for $17 billion in debt to buy Nvidia chips", "deal")) == "2026-12-16"
for e, why in ((again_("ant", "Anthropic closes $17 billion debt deal to buy Nvidia chips", "deal"), "the next step"),
               (again_("ant", "Anthropic signs $17 billion debt deal for Nvidia chips", "deal"), "the next step"),
               (again_("ant", "Anthropic drops $17 billion debt deal to buy Nvidia chips as rates climb", "deal"), "how it ended"),
               (again_("ant", "Anthropic in talks for $25 billion financing to buy Nvidia chips", "deal"), "another sum"),
               (again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract", "2026-12-23T06:00:00Z"), "within three days the told list speaks"),
               (again_("krmn", "Karman secures long-term agreements", "contract"), "without a figure nothing binds it to one event"),
               (again_("ant", "Anthropic not in talks for $17 billion debt deal to buy Nvidia chips", "deal"), "a denial"),
               (again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract", dir=-1), "the reader finds it bad where it was good"),
               (again_("krmn", "Karman wins $950 million Navy contract for hypersonic boosters", "contract"), "another contract of the same size"),
               (again_("macro", "Fed raises interest rates in 10-2 vote", "macro", "2027-01-27T19:00:00Z"), "a vote like the last one is another meeting"),
               (again_("macro", "House passes defense bill 331-0", "geopolitics"), "the same count, another bill"),
               (again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract", weight=2), "it would not ring")):
    assert not retold_day(e), (why, e["title"])
assert not retold_day(again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract"), shelf[:1]), "one outlet is not enough"
# a change of guidance that was told with the last results
lifted = again_("pltr", "Palantir Lifts 2026 Guidance After 95.9% Revenue Jump", "earnings", "2026-12-30T21:38:00Z", source="JournalArta")
bull = again_("pltr", "Why the bull case for Palantir could change following guidance raise", "earnings", "2026-12-30T21:09:00Z", source="Yahoo Finance")
assert retold_day(lifted) == "2026-11-02" and retold_day(lifted, more=[dict(bull, id="b")]) == "2026-11-02", "two outlets in one evening told the old one"
assert not retold_day(lifted, more=[dict(bull, id="b"), dict(bull, id="c", source="Reuters")]), "three at once: it may be a second change"
assert not retold_day(again_("pltr", "Palantir cuts 2026 revenue guidance", "earnings", "2026-12-30T21:38:00Z")), "the other way: news"
assert not retold_day(again_("pltr", "Palantir raises 2026 guidance", "earnings", "2026-11-05T21:38:00Z")), "days after its results: news still"
assert not retold_day(lifted, [x for x in shelf if x["stockId"] != "pltr"]), "nobody told of a raise then"
one = dict(lifted)
scan.mark_retold([one], lambda: shelf, by_t, dates)
assert scan.mark_old_news([one], by_t, dates) == 1 and one["past"] == "2026-11-02" and one["weight"] == 2 and not one["important"] and one["noAlert"] == "past", one
assert scan.mark_old_news([one], by_t, dates, {"pltr": ["2026-12-30T21:30:00Z"]}) == 0 and one["important"] and "past" not in one, "a filing beside it: it is a second one after all"
two = again_("krmn", "Karman Space & Defense Secures US$950 Million in Long-Term Agreements", "contract")
scan.mark_retold([two], lambda: shelf, by_t, dates)
assert scan.mark_old_news([two], by_t, dates) == 1 and two["past"] == "2026-12-21" and scan.mark_old_news([two], by_t, dates) == 0
said = "\n".join(scan.old_lines([two, one, again_("krmn", "Karman opens a plant", "product")], [{"id": "krmn", "name": "Karman"}]))
assert "ידיעות ישנות שחזרו לכותרות" in said and "Karman" in said and "(מ-21.12 או קודם)" in said and said.count("•") == 1, said
assert scan.old_lines([one], []) == [], "one that came back is no old story"
# a chief who is back in office cannot come back again, unless he left in between
home = [story_of("nvda", t, rule="management", id=f"b{i}", at=at, source=src, dir=1) for i, (at, t, src) in enumerate([
    ("2026-11-24T08:00:00Z", "Huang returns as Nvidia CEO after Trump intervention in abrupt board reversal", "Reuters"),
    ("2026-12-20T08:00:00Z", "Jensen Huang Returns as CEO 11 Days After Resigning — Assurance Proved Decisive", "BigGo Finance")])]
# three reports of December, each half a day old when found, of what was undone in November
ghosts = [story_of("nvda", t, rule="management", id=f"g{i}", at="2026-12-25T10:00:00Z", foundAt="2026-12-27T00:30:00Z", source=src, dir=-1, weight=5) for i, (t, src) in enumerate([
    ("Nvidia CEO Jensen Huang Resigns Amid Allegations", "DD News"), ("Jensen Huang resigns in blow to AI boom he helped foster", "Asahi")])]
came = lambda title="Nvidia Reinstates Jensen Huang as CEO 11 Days After Sudden Leadership Exit", at="2027-01-01T09:00:00Z", **k: again_("nvda", title, "management", at, **k)
back_ = came()
scan.mark_retold([back_], lambda: home + ghosts, by_t, d_n)
assert back_.get("first") == "2026-11-24T08:00:00Z", "reports of December that he resigned, told long ago themselves, do not count"
assert retold_day(came(), home) == "2026-11-24" and retold_day(came("Jensen Huang returns as Nvidia CEO"), home) == "2026-11-24"
assert retold_day(came("אנבידיה מחזירה את ג'נסן הואנג לתפקיד המנכ\"ל"), home) == "2026-11-24"
left = [story_of("nvda", "Nvidia CEO Jensen Huang resigns", rule="management", id=f"r{i}", at="2026-12-29T10:00:00Z", foundAt="2026-12-29T10:05:00Z", source=src, dir=-1, weight=5) for i, src in enumerate(("Reuters", "CNBC"))]
for e, rows, why in ((came(), home[:1], "one outlet is not enough"), (came(at="2026-11-25T09:00:00Z"), home[:1] * 2, "a day after it happened"), (came(), home + left, "he left again three days before"),
                     (came("Jensen Huang Returns to Post One Month Later: NVIDIA Faces Rising GPU Order Cancellations"), home, "the news is in the other half"),
                     (came("Nvidia's board tells US Congress it had to reinstate Jensen Huang as CEO"), home, "the news is the letter"),
                     (again_("nvda", "Nvidia returns as most valuable company", "other", "2027-01-01T09:00:00Z"), home, "not about a chief")):
    assert not retold_day(e, rows), (why, e["title"])
assert retold_day(came(), home + left[:1]) == "2026-11-24", "one voice alone says that he left"
# of whom they tell is known by the name that two outlets have: another's return is news
home.append(dict(home[1], id="b9", source="NBC News", title="New details of the campaign to reinstate Jensen Huang"))
assert scan.who_came_back(home[:2], by_t["nvda"]) == "" and scan.who_came_back(home, by_t["nvda"]) == "Huang"
assert retold_day(came(), home) == "2026-11-24" and not retold_day(came("Nvidia reinstates Colette Kress as CFO"), home)
# that he leaves again rings as ever, and then his next return does too, also when only the page knows of it yet
gone_ = again_("nvda", "Nvidia CEO Jensen Huang resigns", "management", "2027-01-01T08:00:00Z", source="Yonhap")
assert not retold_day(gone_, home)
late_ = came()
scan.mark_retold([late_], lambda: home, by_t, d_n, left)
assert "first" not in late_
assert not scan.GONE_RE.search("פרשת הואנג מסעירה את אנבידיה") and scan.GONE_RE.search("מנכ\"ל אנבידיה התפטר")
# a law on its way, told of again when it is in force already
law = lambda sid, title, at, src: story_of(sid, title, rule="geopolitics", id=f"w{at}{src}", at=at, source=src)
made = [law("macro", "Trump refuses to sign chip export bill", "2026-12-27T21:39:00Z", "AOL"), law("macro", "Congress passes AI chip export control bill", "2026-12-22T09:00:00Z", "AP")]
done_ = [law("amd", "Why AMD Is Slipping as the Chip Export Bill Becomes Law", "2026-12-29T14:50:00Z", "kalkine"), law("macro", "Chip Export Bill Becomes Law Without Trump's Signature", "2026-12-31T09:35:00Z", "BigGo")]
desk = again_("macro", "Donald Trump says he will not sign US export controls bill on chips; what will happen if he does not veto the bill by January 8", "geopolitics", "2027-01-02T04:40:00Z")
assert retold_day(desk, made + done_) == "2026-12-27" and retold_day(dict(desk, title="US House passes bill to tighten chip export controls"), made + done_) == "2026-12-22"
veto = law("macro", "Trump says will not veto US chip export control bill", "2026-12-24T19:54:00Z", "Barron's")
assert retold_day(desk, [veto, *made, *done_]) == "2026-12-27", "what he said three days before was another thing"
assert retold_day(desk, made + done_[:1]) == "" == retold_day(desk, done_), "one outlet is not enough, and it must have been told before"
assert retold_day(dict(desk, at="2026-12-31T20:00:00Z"), made + done_) == "", "on the day it becomes law both may be news"
assert retold_day(dict(desk, at="2027-01-20T04:40:00Z"), made + done_) == "", "weeks later Congress may pass another"
assert retold_day(dict(desk, title="Trump refuses to sign defense spending bill"), made + done_) == ""
assert [scan.law_stage(t) for t in ("China vows countermeasures if US chip export control bill signed into law", "Chip curbs to become law without Trump's signature", "Trump signed into law the chip act",
                                    "House unanimously approves bill, sending it to Trump", "US bans chip sales under law Trump did not sign")] == [0, 2, 3, 1, 0]
opened = []
scan.mark_retold([story_of("nvda", "Nvidia wins a contract", rule="contract")], lambda: opened.append(1), by_t, dates)
assert opened == [], "the archive is opened only for a figure or a change of guidance"
scan.mark_retold([dict(two)], lambda: None, by_t, dates)
print("retold story checks passed")

# ---- an outlet that puts a new date on its old articles, and a late headline that nobody else tells ----
_ago = lambda h, base=scan.parse_iso("2027-01-01T18:20:00Z"): scan.iso(base - timedelta(hours=h))
def paper(src, i, found, lag, title=None, **kw):
    return story_of("nvda", title or f"{src} story number {i}", rule="other", id=f"{src}{i}", source=src, quality=0.6, via="google", foundAt=_ago(found), at=_ago(found + lag), **kw)
_now = scan.parse_iso("2027-01-01T18:30:00Z")
soon = [paper("Stocktwits", i, 48 + i, 0.2) for i in range(12)]                       # found within minutes, on earlier days
flood = [paper("Stocktwits", 20 + i, i, 9) for i in range(6)]                        # and today six, hours after their dates
slow = [paper("scanx.trade", i, 30 + 6 * i, 11) for i in range(12)] + [paper("scanx.trade", 40 + i, i, 12) for i in range(6)]
press = [paper("CNBC", i, 48 + i, 0.2) for i in range(12)] + [paper("CNBC", 40 + i, i, 12) for i in range(6)]
for e in press:
    e["quality"] = 1.0
few = [paper("Benzinga", i, 48 + i, 0.2) for i in range(12)] + [paper("Benzinga", 40 + i, i, 12) for i in range(4)]
mixed = [paper("Reuters MSN", i, 48 + i, 0.2) for i in range(12)] + [paper("Reuters MSN", 40 + i, i, 12 if i < 5 else 0.3) for i in range(8)]
young = [paper("New Site", i, 48 + i, 0.2) for i in range(4)] + [paper("New Site", 40 + i, i, 12) for i in range(6)]
assert scan.mark_undated([*soon, *flood, *slow, *press, *few, *mixed, *young], _now) == 6
assert all(e.get("undated") for e in flood) and not any(e.get("undated") for e in [*soon, *slow, *press, *few, *mixed, *young])
assert scan.mark_undated([*soon, *flood], _now) == 0, "once is enough"
assert scan.mark_old_news([*soon, *flood], by_t, {}) == 6 and all(e["past"] == "?" and e["noAlert"] == "past" and e["weight"] == 2 and not e["important"] for e in flood)
assert scan.mark_old_news([*soon, *flood], by_t, {}) == 0, "and it stays so"
assert "כתבה ישנה שקיבלה תאריך חדש" in "\n".join(scan.old_lines(flood, [{"id": "nvda", "name": "Nvidia"}]))
_w = scan.notify.term_weights(["Nvidia halts shipments of four AI chips to China", "Fed raises rates", "AMD wins an order", "Palantir signs Poland", "Kratos opens a plant"] * 3)
lone = paper("Blog", 1, 0, 11, "Nvidia halts shipments of four AI chips to China")
same = paper("Other", 2, 9, 3, "Nvidia Halts China Shipments of Four AI Chips, Report Says")
heard = lambda e, *rows: scan.told_by(e, list(rows), by_t, _w)
assert heard(lone) == (False, "") and heard(lone, dict(same, source="Blog")) == (False, "") and heard(lone, dict(same, stockId="amd")) == (False, ""), "nobody else tells it"
assert heard(lone, same) == (True, ""), "a second outlet does"
long_ago = dict(same, at="2026-12-16T08:00:00Z")
assert heard(lone, long_ago, dict(long_ago, at="2026-12-20T08:00:00Z")) == (False, "2026-12-16T08:00:00Z") and heard(lone, long_ago, same) == (True, "")
assert heard(lone, dict(long_ago, at="2026-05-16T08:00:00Z")) == (False, ""), "too long ago to be the same"
sixteen = paper("Stocktwits", 3, 0, 11, "Anthropic Hits $16.8B Revenue Ahead Of Planned Holiday Listing: Report", stockId="ant")
oct14 = dict(sixteen, id="ft", source="Financial Times", at="2026-10-14T07:00:00Z", title="Anthropic tells investors quarterly revenue up nearly 50% to $16.8bn ahead of IPO")
assert heard(sixteen, oct14)[1][:10] == "2026-10-14" and heard(sixteen, dict(oct14, title="Anthropic revenue run rate at $30bn ahead of IPO")) == (False, "")
for other, why in ((dict(lone, quality=1.0), "the leading press"), (dict(lone, foundAt=lone["at"]), "found at once"), (dict(lone, via="finnhub"), "read whole, not searched"),
                   (dict(lone, title="אנבידיה עוצרת משלוחי שבבים לסין"), "Hebrew"), ({k: v for k, v in lone.items() if k != "foundAt"}, "not known when it was found")):
    assert heard(other, long_ago) == (True, ""), why
late_ones = [dict(lone), dict(sixteen), dict(lone, id="o", kind="opinion"), dict(lone, id="w", weight=2), dict(lone, id="m", stockId="macro")]
scan.mark_lone(late_ones, lambda: [long_ago, oct14, dict(long_ago, stockId="macro")], by_t)
assert [e.get("first", "")[:10] for e in late_ones] == ["2026-12-16", "2026-10-14", "", "", ""], [e.get("first") for e in late_ones]
assert scan.mark_old_news(late_ones, by_t, {}) == 2 and late_ones[1]["past"] == "2026-10-14" and late_ones[1]["noAlert"] == "past"
opened = []
scan.mark_lone([dict(lone, foundAt=lone["at"])], lambda: opened.append(1), by_t)
assert opened == [], "the archive is opened only for what was found late"
spike = "AMD Stock Spikes 6% After CFO Claims Total Addressable Market To Hit $3 Trillion In 2030"
again_then = [story_of("amd", spike, rule="move", kind="move", id="sp", at="2027-01-01T07:38:00Z"), story_of("amd", "AMD stock jumps 6% today", rule="move", kind="move", id="sh", at="2027-01-01T07:38:00Z")]
scan.mark_redated(again_then, lambda: [{"id": "sp", "at": "2026-09-08T07:00:00Z"}, {"id": "sh", "at": "2026-09-08T07:00:00Z"}])
assert again_then[0].get("first") == "2026-09-08T07:00:00Z" and "first" not in again_then[1], "word for word, and long enough to be no coincidence"
print("undated and lone headline checks passed")
