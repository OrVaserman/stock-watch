"""Alerts taken back, and the owner's own marks. Run: python tests/test_amend.py"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import amend  # noqa: E402
import scan  # noqa: E402

NOW = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
ago = lambda h: scan.iso(NOW - timedelta(hours=h))
told = lambda s, t, h, **k: dict({"s": s, "t": t, "d": 1, "w": 3, "at": ago(h)}, **k)
event = lambda s, t, **k: dict({"id": t[:12], "stockId": s, "title": t, "titleHe": "תרגום " + t, "source": "Blog", "at": ago(5), "story": "st-" + t[:5]}, **k)

# 1. Taken back once, and said only while it is fresh
log = [told("amd", "AMD spikes after CFO claims", 12), told("nvda", "Nvidia warns", 50), told("ant", "Anthropic signs", 3)]
evs = [event("amd", "AMD spikes after CFO claims", past="2026-09-08"), event("nvda", "Nvidia warns", past="?"), event("ant", "Anthropic signs")]
back = amend.take_back(log, evs, ago(0))
assert [t["s"] for t, _ in back] == ["amd", "nvda"] and [t["s"] for t, _ in amend.recent(back, NOW)] == ["amd"] and amend.take_back(log, evs, ago(0)) == []
assert [t["s"] for t in amend.standing(log)] == ["ant"], "what was taken back no longer counts as told"
text = amend.message(back, {"amd": "AMD", "nvda": "NVIDIA"}, scan.esc, scan.old_day)
assert "2 התראות שנשלחו היו ידיעות ישנות" in text and "(מ-8.9 או קודם)" in text and "כתבה ישנה שקיבלה תאריך חדש" in text and text.count("•") == 2, text
assert "התראה שנשלחה הייתה ידיעה ישנה" in amend.message(back[:1], {}, scan.esc, scan.old_day)
assert amend.message([back[0]] * 9, {}, scan.esc, scan.old_day).count("•") == 7

# 2. What the owner writes
P = amend.parse
assert P("ישן") == ("old", "", "") and P("ישנה!") == ("old", "", "") and P("שגוי AMD") == ("wrong", "AMD", "") and P("Old") == ("old", "", "")
assert P("ישן" + amend.REPLY + "🟢 AMD\nכותרת") == ("old", "", "🟢 AMD\nכותרת") and P("/list") is None and P("") is None and P("ישנתי טוב") is None and P("מה קורה") is None
log = [told("amd", "AMD wins a deal", 30), told("amd", "AMD sued", 4), told("nvda", "Nvidia sued", 2)]
evs = [event("amd", "AMD wins a deal"), event("amd", "AMD sued", source="TradingKey"), event("nvda", "Nvidia sued")]
one = amend.which(log, evs, "\u200f🔴 AMD · תביעה\n\u200fתרגום AMD sued\n🔗 TradingKey", None, NOW)
assert [t["t"] for t, _ in one] == ["AMD sued"]
assert [t["t"] for t, _ in amend.which(log, evs, "", "amd", NOW)] == ["AMD sued"], "by name alone: the last one on it"
both = "תרגום AMD sued\n\nתרגום Nvidia sued"
assert len(amend.which(log, evs, both, None, NOW)) == 2 and len(amend.which(log, evs, both, "nvda", NOW)) == 1 and amend.which(log, evs, "סיכום", None, NOW) == [] == amend.which(log, evs, "", None, NOW)
marks = amend.mark(one, "wrong", [], ago(0))
assert evs[1]["wrong"] and one[0][0]["x"] and marks[0]["source"] == "TradingKey" and not amend.doubted("TradingKey", marks, NOW)
marks = amend.mark([(log[2], dict(evs[2], id="b", source="TradingKey"))], "old", marks, ago(0))
assert amend.doubted("TradingKey", marks, NOW) and not amend.doubted("Blog", marks, NOW) and not amend.doubted("TradingKey", marks, NOW + timedelta(days=91))
assert "סומן כבר פעמיים" in amend.answer(one, "old", marks, NOW, {}) and "כמה התראות: AMD, NVIDIA" in amend.answer([(log[1], evs[1]), (log[2], evs[2])], "old", marks, NOW, {"amd": "AMD", "nvda": "NVIDIA"})
assert "ישן AMD" in amend.answer([], "old", [], NOW, {})
rows = [dict(evs[1], weight=4, kind="fact", important=True, rule="legal"), dict(evs[2], undated=True, weight=4, kind="fact", important=True, rule="legal")]
assert scan.mark_old_news(rows, {}, {}) == 2 and [r["past"] for r in rows] == ["!", "?"] and all(r["weight"] == 2 and r["noAlert"] == "past" for r in rows)
assert scan.mark_old_news(rows, {}, {}) == 0 and scan.old_day("!") == "(סימנת אותה כשגויה)"
said = "\n".join(scan.old_lines(rows, []))
assert "Nvidia sued" in said and "AMD sued" not in said, "the one he marked wrong is not listed among the old ones"
print("1-2 ok: taken back once, and what the owner's word means")

# 3. Scan by scan: an alert, his reply, and what comes after it
tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent, answers, inbox, feed = [], [], [], []
scan.send_telegram = lambda text: sent.append(text) or True
scan.say = lambda text: answers.append(text)
scan.fetch_commands = lambda offset: [inbox.pop(0)] if inbox else []
scan.translate_he = lambda text: "עברית: " + text
scan.fetch_fundamentals = scan.fetch_sentiment = scan.fetch_prices = lambda x: None
scan.fetch_news = lambda query, lang, *a, **k: [dict(x) for x in feed if x["q"] == query]
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.fetch_halts = scan.fetch_outside = lambda *a: []
scan.reddit_posts = lambda terms: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.research.fetch_daily = lambda ticker: None
scan.STATE.write_text('{"seen": ["earlier"]}')
nvda = next(s for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"] if s["id"] == "nvda")
private = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))


def go(title=None, source="Some Blog", t=[NOW]):
    t[0] += timedelta(minutes=15)
    feed.clear()
    if title:
        feed.append({"q": nvda["queries"][0], "title": title, "source": source, "url": "https://example.com/a", "at": t[0] - timedelta(minutes=20)})
    sent.clear(), answers.clear()
    res, _ = scan.run(t[0])
    return res, "\n\n".join(sent)


res, text = go("NVIDIA wins $4 billion contract for Lumora photonic racks in Poland")
assert "Lumora" in text
inbox.append((7, "ישן" + amend.REPLY + text))
res, text = go()
e = next(u for u in res["updates"] if "Lumora" in u["title"])
assert "סומנה כישנה" in answers[0] and e["past"] == "?" and e["weight"] == 2 and not text, (answers, e, text)
assert private()["marks"][0]["source"] == "Some Blog" and private()["toldLog"][-1]["x"] and not private()["toldStories"]
# the same news from another outlet is free to ring again: the false alert no longer silences it
assert "Lumora" in go("Nvidia awarded $4 billion contract for Lumora photonic racks by Poland", "Market Wire")[1]
# a second mark on the same outlet: from now on it rings only with a second voice
res, text = go("NVIDIA sued for $7 billion by European publishers over training data")
assert "publishers" in text
inbox.append((8, "שגוי NVIDIA"))
res, text = go()
assert "סומנה כשגויה" in answers[0] and "סומן כבר פעמיים" in answers[0] and next(u for u in res["updates"] if "publishers" in u["title"])["past"] == "!"
res, text = go("NVIDIA to acquire chip designer Velora in $9 billion deal")
assert next(u for u in res["updates"] if "Velora" in u["title"])["noAlert"] == "doubt" and "Velora" not in text
assert "Velora" in go("Nvidia to acquire Velora, a chip designer, for $9 billion", "Market Wire")[1]
# a rule finds out a scan later that an alert was old: he is told once
res, text = go("NVIDIA receives order worth $3 billion for Quantara servers from Norway", "Other Site")
assert "Quantara" in text
d = json.loads(scan.DATA.read_text(encoding="utf-8"))
next(u for u in d["updates"] if "Quantara" in u["title"])["undated"] = True
scan.DATA.write_text(json.dumps(d), encoding="utf-8")
res, text = go()
assert "✏️" in text and "Quantara" in text and "ידיעה ישנה שחזרה לכותרות" in text and "✏️" not in go()[1], text
inbox.append((9, "ישן"))
go()
assert "לא מצאתי על איזו התראה" in answers[0]
print("3 ok: an alert, his reply, and what comes after it\nALL OK")
