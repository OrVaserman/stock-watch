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
assert len(res["forecasts"]) == n_traded and "הופעל" in msg and len(sent) == 1, "the first run sends one hello, not a flood"
n_events = len(res["updates"])

# same hour again: nothing new, no duplicate events or forecasts
res, msg = scan.run(day1 + timedelta(minutes=30))
assert len(res["updates"]) == n_events and len(res["forecasts"]) == n_traded

# day 2: ANT rose 2%, so yesterday's "up" forecast is correct
scan.fetch_prices = fake_prices(105.9, 108.2, day2)
scan.fetch_news = lambda q, lang: []
res, msg = scan.run(day2)
f1 = [f for f in res["forecasts"] if f["id"] == "ant-2026-12-07"][0]
assert f1["outcome"] is None, "a forecast is not judged while the next session is still trading"
assert len(res["forecasts"]) == 2 * n_traded
res, msg = scan.run(day2 + timedelta(hours=12))             # after that session closed
f1 = [f for f in res["forecasts"] if f["id"] == "ant-2026-12-07"][0]
assert f1["outcome"] == "correct" and f1["priceAfter"] == 108.2, f1
pub = json.loads(scan.DATA.read_text(encoding="utf-8"))
assert "seen" not in pub and "tgOffset" not in pub, "bookkeeping must stay out of the file the site downloads"
assert "seen" in json.loads(scan.STATE.read_text(encoding="utf-8"))
json.loads(scan.DATA.read_text(encoding="utf-8"))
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
    if system is scan.THESIS_SYSTEM:
        return {"score": 35, "summary": "ניתוח לדוגמה.", "bull": ["א"], "bear": ["ב"], "watch": ["ג"]}
    items = []
    for it in json.loads(user):
        h = it["headline"]
        if "denies" in h:        # keyword rules would call this a positive deal
            items.append({"i": it["i"], "relevant": True, "type": "deal", "dir": -1, "weight": 3, "reason": "העסקה הוכחשה."})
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
assert not any("Nadal" in t for t in ev), "irrelevant headline must be dropped"
macro = ev["הנגיד: התנאים מבשילים להקלה מוניטרית"]
assert macro["effects"]["banks"] == -1 and macro["important"]
st = {s["id"]: s for s in res["stocks"]}
assert st["poli"]["forecast"]["score"] < 0 < 1, st["poli"]["forecast"]
assert sum("thesis" in s for s in res["stocks"]) == min(len(res["stocks"]), scan.THESIS_MAX_PER_RUN)
res, msg = scan.run(day1 + timedelta(minutes=20))   # the next run finishes the companies left over
assert all("thesis" in s and s["thesis"]["source"] == "model" for s in res["stocks"])
n_calls = len(calls)
res, msg = scan.run(day1 + timedelta(minutes=40))
assert len(calls) == n_calls, "rejected headlines and today's analysis must not be sent to the model again"

# a fresh analysis written by Claude is not overwritten by the free model
an = json.loads(scan.ANALYSIS.read_text(encoding="utf-8"))
an["ant"] = dict(an["ant"], source="claude", summary="ניתוח של Claude")
scan.ANALYSIS.write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")
res, msg = scan.run(day2)
st = {s["id"]: s for s in res["stocks"]}
assert st["ant"]["thesis"]["summary"] == "ניתוח של Claude" and st["poli"]["thesis"]["updatedAt"].startswith("2026-12-08")

# without the rules fallback the same denial would have been read as positive
r = scan.match_rule("Anthropic denies report of acquisition talks", scan.COMPANY_RULES)
assert r and r["dir"] == 1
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
assert scan.learned_mult({"deal": {"n": 3, "ok": 0}}, "deal") == 1.0
assert scan.learned_mult({"deal": {"n": 10, "ok": 2}}, "deal") < 0.7
assert scan.learned_mult({"deal": {"n": 10, "ok": 8}}, "deal") > 1.3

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
