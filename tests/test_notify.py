"""Quiet hours, repeats, old headlines and sharp moves in context. Run: python tests/test_notify.py"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import notify  # noqa: E402
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent, silent, pushed, commands = [], [], [], []
TELEGRAM_UP = {"on": True}


def telegram(text):
    if not TELEGRAM_UP["on"]:
        return False
    (silent if scan.TG.get("silent") else sent).append(text)
    return True


scan.send_telegram = telegram
scan.push_all = lambda state, blocks: pushed.extend(blocks) or True
scan.fetch_commands = lambda offset: [commands.pop(0)] if commands else []
scan.translate_he = lambda text: "תרגום: " + text
scan.fetch_fundamentals = lambda ticker: None
scan.fetch_bing = lambda q, lang: []
scan.fetch_yahoo = lambda ticker: []
scan.sec_ciks = lambda: {}
scan.fetch_maya = lambda now: []
scan.extra_sources = lambda *a, **k: ([], [], {}, {})
scan.reddit_posts = lambda terms: None
scan.fetch_sentiment = lambda sym: None
scan.ask_model = lambda *a, **k: None
scan.research.BARS, scan.research.ARCHIVE, scan.research.MODEL = tmp / "bars.json", tmp / "archive.json", tmp / "model.json"
scan.research.HOURS, scan.research.fetch_hours = tmp / "hours.json", lambda ticker, first: []
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: None
WATCH = json.loads(scan.WATCH.read_text(encoding="utf-8"))
BY = {s["id"]: s for s in WATCH["stocks"]}
UTC = timezone.utc
state = lambda: json.loads(scan.STATE.read_text(encoding="utf-8"))
public = lambda: json.loads(scan.DATA.read_text(encoding="utf-8"))


def fresh(**extra):
    """Start over: a bot that has run before, with nothing stored."""
    scan.STATE.write_text(json.dumps(dict({"seen": ["earlier"]}, **extra)))
    if scan.DATA.exists():
        scan.DATA.unlink()
    for box in (sent, silent, pushed, commands):
        box.clear()


def clear():
    for box in (sent, silent, pushed):
        box.clear()


MOVES = {}          # ticker -> the last sessions' moves in percent


def bars(day, moves):
    """Forty sessions swinging 1% either way, then one a move, the last on this day."""
    vals = [100.0]
    for i in range(40):
        vals.append(vals[-1] * (1.01 if i % 2 else 1 / 1.01))
    for m in moves:
        vals.append(vals[-1] * (1 + m / 100))
    at = day.replace(hour=14, minute=30)
    return [(at - timedelta(days=len(vals) - 1 - i), v) for i, v in enumerate(vals)]


DAY = {"at": datetime(2026, 12, 14, 19, 0, tzinfo=UTC)}


def prices(ticker):
    if ticker == "ILS=X":
        return bars(DAY["at"], (0.0,)), "ILS"
    got = bars(DAY["at"], MOVES.get(ticker, (0.1,)))
    return ([(t, c * 100) for t, c in got], "ILA") if ticker.endswith(".TA") and not ticker.startswith("^") else (got, "USD")


scan.fetch_prices = prices
NEWS = []


def news(query, lang, *a, **k):
    return [dict(n) for n in NEWS if n["q"] == query]


scan.fetch_news = news


def story(sid, title, at, source="Reuters"):
    return {"q": BY[sid]["queries"][0], "title": title, "source": source, "url": f"https://example.com/{abs(hash(title))}", "at": at}


# 1. Times of day and the window, also across midnight.
assert [notify.clock(x) for x in ("7", "07:30", "7.30", "0730", "2330", "24:00", "25", "7:75", "abc", "")] == \
    [420, 450, 450, 450, 1410, 0, None, None, None, None]
assert notify.parse_quiet("23:30 07:00") == "23:30-07:00" == notify.parse_quiet("2330_0700") == notify.parse_quiet("23:30-7")
assert notify.parse_quiet("off") == "off" and notify.parse_quiet("7 7") is None and notify.parse_quiet("23") is None
at = lambda h, m=0: datetime(2026, 12, 14, h, m, tzinfo=scan.IL)
night = notify.quiet_window("23:30-07:00")
assert [notify.is_quiet(at(*t), night) for t in ((23, 29), (23, 30), (0, 0), (6, 59), (7, 0), (12, 0))] == [False, True, True, True, False, False]
usual = notify.quiet_window(None)
assert [notify.is_quiet(at(*t), usual) for t in ((23, 59), (0, 0), (6, 59), (7, 0))] == [False, True, True, False]
assert notify.quiet_window("off") is None and not notify.is_quiet(at(3), None)
print("1 ok: the window, also across midnight")

# 2. A night: two scans hold what they find, the morning scan sends one message, and the next scan sends nothing.
fresh()
t0 = datetime(2026, 12, 14, 23, 0, tzinfo=UTC)              # Tuesday 01:00 in Israel
NEWS[:] = [story("nvda", "NVIDIA wins contract worth $2 billion with US agency", t0 - timedelta(minutes=20))]
scan.run(t0)
assert not sent and not silent and not pushed, (sent, silent, pushed)
assert len(state()["held"]) == 1 and public()["meta"]["held"] == 1 and public()["meta"]["quiet"] == "00:00-07:00"
NEWS[:] = [story("amd", "AMD wins contract worth $3 billion with cloud provider", t0 + timedelta(hours=2))]
scan.run(t0 + timedelta(hours=2, minutes=15))
assert not sent and len(state()["held"]) == 2                  # the first one is still there after another scan
NEWS[:] = []
scan.run(t0 + timedelta(hours=5, minutes=45))                 # 06:45: still quiet
assert not sent and len(state()["held"]) == 2
TELEGRAM_UP["on"] = False
scan.run(t0 + timedelta(hours=6, minutes=5))                  # 07:05, but Telegram does not answer: nothing is lost
assert len(state()["held"]) == 2 and not pushed
TELEGRAM_UP["on"] = True
scan.run(t0 + timedelta(hours=6, minutes=10))                 # 07:10
assert len(sent) == 1 and "בזמן שעות השקט" in sent[0] and "2 התראות" in sent[0], sent
assert "01:00" in sent[0] and "03:15" in sent[0] and sent[0].index("01:00") < sent[0].index("03:15"), sent[0]
assert sent[0].count("🔗") == 2 and "📈" not in sent[0]
assert len(pushed) == 1 and pushed[0].startswith("🌙") and pushed[0].count("•") == 2, pushed
assert state()["held"] == [] and public()["meta"]["held"] == 0
clear()
scan.run(t0 + timedelta(hours=6, minutes=15))
assert not sent and not pushed
print("2 ok: a night's alerts arrive once, in the morning, in one message")

# 3. The command: set, show, switch off (what waited is released at once), and the site's buttons.
fresh()
NEWS[:] = [story("nvda", "NVIDIA wins contract worth $2 billion with US agency", t0 - timedelta(minutes=20))]
scan.run(t0)
assert len(state()["held"]) == 1
NEWS[:] = []
commands[:] = [(5, "/quiet off")]
scan.run(t0 + timedelta(minutes=5))
assert any("כבויות" in m for m in sent) and any("בזמן שעות השקט" in m for m in sent), sent
assert state()["quiet"] == "off" and state()["held"] == [] and public()["meta"]["quiet"] == "off"
clear()
NEWS[:] = [story("amd", "AMD wins contract worth $3 billion with cloud provider", t0)]
scan.run(t0 + timedelta(minutes=10))
assert len(sent) == 1 and "AMD" in sent[0]                     # switched off: alerts at night again
clear()
commands[:] = [(6, "/start quiet_2330_0630")]
NEWS[:] = []
scan.run(t0 + timedelta(minutes=15))
assert state()["quiet"] == "23:30-06:30" and "23:30 עד 06:30" in sent[0], sent
clear()
commands[:] = [(7, "/quiet לילה")]
scan.run(t0 + timedelta(minutes=20))
assert "לא הבנתי" in sent[0] and state()["quiet"] == "23:30-06:30"
print("3 ok: the hours can be changed and switched off")

# 4. A price the owner asked about goes out at night; a summary inside the quiet hours arrives without a sound.
fresh()
w = json.loads(scan.WATCH.read_text(encoding="utf-8"))
next(s for s in w["stocks"] if s["id"] == "amd")["alerts"] = [{"side": "above", "price": 1.0}]
scan.WATCH.write_text(json.dumps(w, ensure_ascii=False), encoding="utf-8")
scan.run(t0)
assert len(sent) == 1 and sent[0].lstrip(scan.RLM).startswith("🔔") and not state()["held"], sent
fresh(quiet="21:00-10:00")
scan.run(datetime(2026, 12, 14, 7, 5, tzinfo=UTC))             # 09:05 in Israel, inside the window
assert not sent and len(silent) == 1 and "סיכום מעקב מניות" in silent[0], (sent, silent)
assert scan.TG["silent"] is False
print("4 ok: price alerts at any hour, a summary in the window without a sound")

# 5. Which headlines get an alert of their own.
now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
iso = scan.iso
head = lambda **k: dict({"stockId": "ant", "title": "t", "weight": 3, "dir": -1, "at": iso(now - timedelta(hours=1))}, **k)
log = []
notify.remember(log, head(title="Anthropic slows AI development to curb risks"), iso(now - timedelta(hours=20)))
assert notify.hold_back(head(), log, now) == ""                             # the reader did not call it a repeat
assert notify.hold_back(head(again=1), log, now) == "again"
assert notify.hold_back(head(again=1, weight=4), log, now) == ""            # weightier than what was sent
assert notify.hold_back(head(again=1, dir=1), log, now) == ""               # points the other way
assert notify.hold_back(head(again=1, stockId="nvda"), log, now) == ""      # another company
assert notify.hold_back(head(again=1), log, now + timedelta(hours=60)) == "old"
assert notify.hold_back(head(again=1, at=iso(now + timedelta(hours=59))), log, now + timedelta(hours=60)) == ""     # told too long ago
assert notify.hold_back(head(at=iso(now - timedelta(hours=40))), [], now) == "old"
assert notify.hold_back(head(at=iso(now - timedelta(hours=40)), weight=5), [], now) == ""
assert notify.age_line(iso(now - timedelta(hours=2)), now) == ""
assert notify.age_line(iso(now - timedelta(hours=5)), now) == "🕐 פורסם היום בשעה 09:00"
assert notify.age_line(iso(now - timedelta(hours=16)), now) == "🕐 פורסם אתמול בשעה 22:00"
assert notify.age_line(iso(now - timedelta(hours=60)), now) == "🕐 פורסם ב-12.12 בשעה 02:00"
print("5 ok: old headlines and repeats are held back, news is not")

# 6. The reader gets what was already alerted once a company, and its word counts only where it had the list.
os.environ["GEMINI_API_KEY"] = "test-key"
scan.LLM.clear(), scan.CALLS.clear(), scan.TOLD.clear()
scan.BUDGET["used"] = 0
scan.TOLD.update(ant=["Anthropic slows AI development to curb risks"])
asked = {}


def reader(kind, system, user, max_tokens=0):
    items = json.loads(user)
    asked.update(items=items, system=system)
    return {"items": [{"i": it["i"], "relevant": True, "type": "statement", "dir": -1, "weight": 3, "why": "סיבה.", "he": "כותרת בעברית",
                       "again": 1} for it in items]}


real = scan.ask_model
scan.ask_model = reader
ev = lambda i, sid: {"id": i, "stockId": sid, "title": f"headline {i}", "source": "Reuters", "quality": 0.9, "at": iso(now), "classifiedBy": "rules",
                     "weight": 1, "dir": 0, "norule": True, "impact": "flat", "important": False}
got = {e["id"]: e for e in scan.refine_with_model([ev("a", "ant"), ev("b", "ant"), ev("c", "nvda")], BY, granted=1)}
given = [it.get("already_told") for it in asked["items"]]
assert sum(bool(g) for g in given) == 1 and next(it for it in asked["items"] if it.get("already_told"))["company"] == "Anthropic", asked
assert got["a"].get("again") == 1 == got["b"].get("again") and "again" not in got["c"]
assert "already_told" in asked["system"]
# a leader's words ring from weight 3, but only when they announce something, and about this company
shape = {"a": {"kind": "fact", "subject": 2}, "b": {"kind": "opinion", "subject": 2}, "c": {"kind": "fact", "subject": 0}, "d": {"kind": "opinion", "subject": 2, "weight": 4}}
scan.ask_model = lambda kind, system, user, max_tokens=0: {"items": [
    dict({"i": it["i"], "relevant": True, "type": "statement", "dir": -1, "weight": 3, "why": "סיבה.", "he": "כותרת בעברית"}, **shape[next(v for v in it.values() if str(v).startswith("headline "))[-1]]) for it in json.loads(user)]}
got = {e["id"]: e for e in scan.refine_with_model([ev(i, "ant") for i in "abcd"], BY, granted=1)}
assert [got[i]["important"] for i in "abcd"] == [True, False, False, True], got
scan.ask_model = real
os.environ.pop("GEMINI_API_KEY")
print("6 ok: the reader knows what was already alerted")

# 7. Through a scan: a repeat and an old headline send nothing, stay on the site, and the summary counts the repeat.
fresh()
noon = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)               # Tuesday 12:00 in Israel
NEWS[:] = [story("nvda", "NVIDIA wins contract worth $2 billion with US agency", noon - timedelta(minutes=30))]
scan.run(noon)
assert len(sent) == 1 and state()["toldLog"][-1]["s"] == "nvda"
clear()
real_refine = scan.refine_with_model


def refine(cands, stocks, granted=None):
    kept = real_refine(cands, stocks, granted)
    for e in kept:
        e["again"] = 1
    return kept


scan.refine_with_model = refine
NEWS[:] = [story("nvda", "NVIDIA to acquire chip designer in $9 billion deal", noon + timedelta(minutes=10), "Benzinga")]
scan.run(noon + timedelta(minutes=15))
scan.refine_with_model = real_refine
rep = [e for e in public()["updates"] if e.get("noAlert") == "again"]
assert not sent and len(rep) == 1, (sent, [(e["title"], e.get("noAlert"), e.get("important")) for e in public()["updates"]])
NEWS[:] = [story("amd", "AMD wins contract worth $3 billion with cloud provider", noon - timedelta(hours=45))]
scan.run(noon + timedelta(minutes=30))
assert not sent and [e["noAlert"] for e in public()["updates"] if e["stockId"] == "amd"] == ["old"], sent
NEWS[:] = []
scan.run(noon + timedelta(hours=1, minutes=5))                 # the 13:00 summary
assert len(sent) == 1 and "ידיעות שחזרו על מה שכבר נשלח" in sent[0] and "NVIDIA (1)" in sent[0], sent
print("7 ok: repeats and old headlines are not alerts, and are not hidden")

# 8. The morning summary covers the whole night.
rows = [{"id": "nvda", "name": "NVIDIA"}]
early = {"id": "e1", "stockId": "nvda", "title": "x", "titleHe": "ידיעה מחצות", "important": True, "weight": 4,
         "at": "2026-12-14T21:30:00Z", "foundAt": "2026-12-14T21:40:00Z"}
nine = datetime(2026, 12, 15, 7, 0, tzinfo=UTC)
assert "ידיעה מחצות" in scan.digest(rows, [early], nine)
assert "ידיעה מחצות" not in scan.digest(rows, [early], nine + timedelta(hours=4))
print("8 ok: the 09:00 summary knows what came at midnight")

# 9. Sharp for this stock: measured against its own usual day.
calm = [(i, v) for i, (_, v) in enumerate(bars(DAY["at"], (0.1,)))]
assert 0.9 < notify.usual_swing(calm) < 1.1 and notify.usual_swing(calm[:8]) is None
assert notify.is_sharp(2.6, 1.0) and not notify.is_sharp(2.4, 1.0)           # a bank
assert not notify.is_sharp(4.5, 4.0) and notify.is_sharp(6.1, 4.0)           # a jumpy stock
assert notify.is_sharp(8.1, 7.0) and notify.is_sharp(-4.2, None) and not notify.is_sharp(3.9, None)
assert notify.grew(-3.0, -4.0, 1.0) == "" and notify.grew(-3.0, -5.6, 1.0) == "more" and notify.grew(-3.0, 2.7, 1.0) == "turned"
assert notify.sector_view(-3, [-2.4, -2.0, -0.6], -0.4) == "sector" and notify.sector_view(-3, [0.2, 0.1], 0.3) == "alone"
assert notify.sector_view(-3, [0.4], -1.2) == "market" and notify.sector_view(-3, [], None) == ""
print("9 ok: sharp is relative to the stock")

# 10. The alert says what the sector and the market did, grows once, and tells when a reason turns up.
fresh()
ta = [s for s in WATCH["stocks"] if s.get("category") == "defense" and (s.get("ticker") or "").endswith(".TA")]
MOVES.clear()
MOVES.update({s["ticker"]: (-2.0,) for s in ta})
MOVES[BY["eslt"]["ticker"]] = (-3.0,)
MOVES["^TA125.TA"] = (-0.4,)
DAY["at"] = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
scan.run(DAY["at"])
assert len(sent) == 1, sent
block = next(b for b in sent[0].split("\n\n") if BY["eslt"]["name"] in b.split("\n")[0])
assert sent[0].count("⚡") == 1 and "כל הענף" in block and "ת״א-125" in block and "לא נמצאה סיבה" in block and "יום רגיל" in block, block
clear()
scan.run(DAY["at"] + timedelta(minutes=5))
assert not sent
MOVES[BY["eslt"]["ticker"]] = (-6.0,)
scan.run(DAY["at"] + timedelta(minutes=10))
assert len(sent) == 1 and "התנועה התחזקה" in sent[0], sent
clear()
NEWS[:] = [story("eslt", "Elbit Systems faces antitrust investigation over export pricing", DAY["at"] - timedelta(hours=1))]
scan.run(DAY["at"] + timedelta(minutes=15))
assert len(sent) == 1 and "סיבה אפשרית לתנועה" in sent[0], (sent, public()["updates"])
clear()
NEWS[:] = []
scan.run(DAY["at"] + timedelta(minutes=20))
assert not sent, sent
print("10 ok: a sharp move comes with its context, and its reason when found")

# 11. A muted stock's move is recorded, not sent; a missing category is taken from the company's industry.
fresh()
w = json.loads(scan.WATCH.read_text(encoding="utf-8"))
for s in w["stocks"]:
    s["muted"] = s["id"] == "eslt"
    if s["id"] == "nvda":
        s["category"] = "other"
scan.WATCH.write_text(json.dumps(w, ensure_ascii=False), encoding="utf-8")
scan.STATE.write_text(json.dumps({"seen": ["earlier"], "fund": {"nvda": {"industry": "Semiconductors", "day": "2026-12-15"}}}))
scan.run(DAY["at"])
assert not sent and any(u["stockId"] == "eslt" for u in state()["unexplained"]), sent
assert next(s for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"] if s["id"] == "nvda")["category"] == "chips"
assert scan.category_of({"industry": "Banks - Regional"}) == "banks" and scan.category_of({"industry": "Oil & Gas"}) is None and scan.category_of(None) is None
print("11 ok: muted stays silent; the category is healed")

# 12. More alerts than the message shows: the weightiest are written out, the rest counted.
many = [{"at": f"2026-12-15T0{i % 6}:{i:02d}:00Z", "w": 5 if i == 3 else 3, "text": f"🔴 <b>S{i}</b> · x\n<b>headline {i}</b>\n💡 why\n📈 long\n🔗 link"}
        for i in range(20)]
blocks = notify.night_blocks(many)
assert len(blocks) == 1 + notify.HELD_SHOWN and "20 התראות" in blocks[0] and any("headline 3<" in b for b in blocks)
assert all("📈" not in b and "💡" in b for b in blocks[1:]) and notify.night_push(many).count("•") == 4
assert "התראה אחת" in notify.night_blocks(many[:1])[0]
print("12 ok: a busy night stays readable")

# 13. The same event in other words is recognised without the reader; other sums, other events and general news that
# only shares a subject are not taken for it.
heads = ["Karman Space & Defense secures ~$950M in long-term agreements", "Nvidia credit rating cut by S&P on export worries",
         "House passes chip export-control bill 331-0", "China threatens countermeasures over new US chip restrictions",
         "Karman opens a plant in Ohio", "Nvidia unveils a new robot platform", "Fed holds rates", "Anthropic slows AI development to curb risks"]
weigh = notify.term_weights(heads * 3)
k = {"karman", "krmn"}
same = lambda a, b, names=(), general=False: notify.retold(a, b, names, weigh, general)
assert same("Karman (KRMN) Secures $950 Million in 2026 Long-Term Contracts", heads[0], k)
assert not same("Karman Wins $180 Million Long-Term Agreement Supporting Munitions Acceleration Council Program", heads[0], k), "another sum, another deal"
assert same("S&P Downgrades Nvidia to AA- After CEO Scandal", heads[1], {"nvidia"}) and same("Nvidia stock sinks 4% as S&P cuts chip giant's credit rating", heads[1], {"nvidia"})
assert not same("Nvidia cuts gaming chip prices", heads[1], {"nvidia"}) and not same("", heads[1]) and not same("אנבידיה: S&P מורידה דירוג", heads[1])
assert same("China threatens to retaliate as US Congress passes AI chip curbs", heads[3], (), True)
long_one = "DW News. The US Senate Banking Committee grilled Commerce Secretary Howard Lutnick over China's access to advanced AI chips and new curbs, watch the full hearing here"
assert not same("China threatens to retaliate as US Congress passes AI chip curbs", long_one, (), True), "a long headline takes in every subject of the day"
log = []
notify.remember(log, {"stockId": "krmn", "title": heads[0], "dir": 1, "weight": 4}, scan.iso(DAY["at"]))
twin = {"stockId": "krmn", "title": "Karman Holdings climbs 8% amid $950M in long-term agreements", "dir": 1, "weight": 4, "at": scan.iso(DAY["at"])}
assert notify.hold_back(twin, log, DAY["at"], k, weigh) == "again" and notify.hold_back(twin, log, DAY["at"]) == ""
assert notify.hold_back(dict(twin, weight=5), log, DAY["at"], k, weigh) == "" and notify.hold_back(dict(twin, dir=-1), log, DAY["at"], k, weigh) == ""
assert notify.hold_back(twin, log, DAY["at"] + timedelta(hours=80), k, weigh) == "old"
asked, real_hold = [], notify.hold_back                               # the scan hands it the company's names and the words' weights
notify.hold_back = lambda *a: asked.append(a) or real_hold(*a)
fresh()
MOVES.clear()
NEWS[:] = [story("nvda", "NVIDIA wins contract worth $2 billion with US agency", DAY["at"] - timedelta(minutes=30))]
scan.run(DAY["at"])
assert len(sent) == 1 and "nvidia" in asked[0][3] and asked[0][4]("contract") > 0, (sent, asked)
notify.hold_back = real_hold
print("13 ok: the same event in other words")

# 14. A moment without a network: the message waits for the next scan, once, and says when it is from.
fresh()
NEWS[:] = [story("amd", "AMD wins contract worth $3 billion with cloud provider", DAY["at"] - timedelta(minutes=30))]
TELEGRAM_UP["on"] = False
scan.run(DAY["at"])
assert not sent and len(state()["unsent"]) >= 1 and any("AMD" in r["text"] for r in state()["unsent"]), state()["unsent"]
scan.run(DAY["at"] + timedelta(minutes=5))                             # still down: nothing is added, nothing is lost
kept = state()["unsent"]
assert sum("AMD" in r["text"] for r in kept) == 1 and all(r["text"].count("⏳") <= 1 for r in kept), kept
TELEGRAM_UP["on"] = True
scan.run(DAY["at"] + timedelta(minutes=10))
assert sum("AMD" in t for t in sent) == 1 and "⏳ מ-12:00" in "".join(sent) and state()["unsent"] == [], (sent, state()["unsent"])
clear()
scan.run(DAY["at"] + timedelta(minutes=15))
assert not sent
# what is a day old is dropped; in the quiet hours the rest joins the morning, and a price that was asked for goes out
old_day = [{"at": "2026-12-14T08:00:00Z", "text": "🟢 ישן", "w": 4}]
late = {"at": "2026-12-15T21:55:00Z", "w": 4}
fresh(unsent=old_day + [dict(late, text="🟢 חוזה"), dict(late, text="🔔 אלביט עברה 900")], quiet="00:00-07:00")
NEWS[:] = []
scan.run(datetime(2026, 12, 15, 22, 5, tzinfo=UTC))                    # 00:05 in Israel
assert sent and "🔔" in sent[0] and "חוזה" not in sent[0] and [r["text"] for r in state()["held"]] == ["🟢 חוזה"] and state()["unsent"] == [], (sent, state()["held"])
clear()
scan.run(datetime(2026, 12, 16, 5, 5, tzinfo=UTC))                     # 07:05
assert "חוזה" in "".join(sent) and "ישן" not in "".join(sent)
print("14 ok: nothing is lost when Telegram cannot be reached")

# 15. One request is tried again when the network stumbles, a refusal is not, and the log never holds the address.
import contextlib  # noqa: E402
import io  # noqa: E402
import requests  # noqa: E402


class Answer:
    def __init__(self, code):
        self.status_code = code


tries, real_post, real_waits = [], requests.post, scan.TG_WAITS
scan.TG_WAITS = (0, 0)


def answers(*seq):
    seq = list(seq)
    tries.clear()

    def post(url, **k):
        tries.append(url)
        a = seq.pop(0)
        if a is None:
            raise requests.ConnectionError("cannot reach https://api.telegram.org/bot123:SECRET/sendMessage")
        return Answer(a)
    requests.post = post


out = io.StringIO()
with contextlib.redirect_stdout(out):
    answers(None, 502, 200)
    assert scan.tg_post("https://api.telegram.org/bot123:SECRET/sendMessage", {}).status_code == 200 and len(tries) == 3
    answers(None, None, None)
    assert scan.tg_post("https://api.telegram.org/bot123:SECRET/sendMessage", {}) is None and len(tries) == 3
    answers(401)
    assert scan.tg_post("u", {}).status_code == 401 and len(tries) == 1
    answers(429, 200)
    assert scan.tg_post("u", {}).status_code == 200
assert "SECRET" not in out.getvalue() and "ConnectionError" in out.getvalue(), out.getvalue()
requests.post, scan.TG_WAITS = real_post, real_waits
print("15 ok: tried again, and the address stays out of the log")
# 16. One affair makes many headlines: each new step of it rings once, and nothing else about it does.
does = lambda title, general=False: set(notify.steps(title, general))
for title, want in (("US Senate passes chip export restrictions in wake of Nvidia scandal", {"senate"}),
                    ("Senate passes three AI chip export bills. The House votes Monday", {"senate"}),
                    ("House to vote on Senate-passed chip export control package", set()), ("House poised to pass chip bill", set()),
                    ("House Votes, 331-0, to Restrict Chip Exports After Nvidia Scandal", {"house"}),
                    ("House Votes 331-0 To Pass AI Chip Export Controls Bill", {"house"}),
                    ("US House passes chips export bill that could force Japan to tighten curbs", {"house"}),
                    ("After Nvidia scandal, Congress tightens chip export control laws", {"house"}),
                    ("Nvidia, AMD and other AI stocks fall after Congress passes chip export bill", {"house"}),
                    ("Will Trump sign the chip export bill?", set()), ("White House backs chip export bill", set()),
                    ("S&P Downgrades Nvidia to AA- After CEO Scandal", {"rating"}), ("Elbit in talks to sell rockets to Greece", set()),
                    ("Fed raises interest rates, hints at two more hikes", {"fed up"}), ("Bank of Israel unlikely to cut rates in January", set()),
                    ("בנק ישראל הוריד את הריבית ל-4%", {"boi down"}), ("Kratos beats estimates, raises 2027 forecast", {"results", "outlook"})):
    assert does(title) == want, (title, does(title))
assert does("Trump signs chip export bill passed by the House 331-0") >= {"signed"} and does("Trump vetoes chip export bill") == {"veto"}
assert does("Russia and Ukraine agree to a ceasefire", True) == {"truce"} and does("AI attacks and a trade truce") == set()

affair = ["DW News. The US Senate Banking Committee grilled Commerce Secretary Howard Lutnick over China's access to advanced AI chips",
          "US Senate passes chip export restrictions in wake of Nvidia scandal", "Senate Passes Bill to Tighten AI Chip Export Controls",
          "US Senate approves tougher restrictions on AI chip exports to China", "Senate Passes Export-Control Bill to Curb China Chip Access Amid Nvidia Scandal",
          "House to vote on AI chip export controls", "House Votes, 331-0, to Restrict Chip Exports After Nvidia Scandal", "US Congress passes AI chip export controls",
          "China threatens 'countermeasures' over new US chip restrictions", "China threatens to retaliate as US Congress passes AI chip curbs",
          "Trump signs AI chip export controls bill", "Trump signs sweeping chip export controls into law"]
weigh = notify.term_weights(affair * 2 + heads * 3)


def rung(rows, reader=()):
    """Which of these (company, headline) would ring, told ten minutes apart. reader: the headlines it called repeats."""
    log, out = [], []
    for i, (sid, title) in enumerate(rows):
        at = DAY["at"] + timedelta(minutes=10 * i)
        e = {"stockId": sid, "title": title, "dir": 0 if sid == "macro" else -1, "weight": 4, "at": scan.iso(at), "again": int(title in reader)}
        if not notify.hold_back(e, log, at, scan.own_words(BY.get(sid)), weigh):
            notify.remember(log, e, scan.iso(at))
            out.append(title)
    return out


assert rung([("macro", t) for t in affair]) == [affair[i] for i in (0, 1, 6, 8, 10)], rung([("macro", t) for t in affair])
assert rung([("nvda", affair[1]), ("macro", affair[2]), ("macro", affair[4]), ("nvda", affair[6]), ("macro", affair[7])]) == [affair[1], affair[6]], "told on a company, told in general"
assert rung([("macro", affair[1]), ("macro", affair[6])], reader=[affair[6]]) == [affair[1], affair[6]], "the reader's word does not hold for a vote"
assert rung([("macro", affair[8]), ("macro", "Beijing slams US chip law as reckless")], reader=["Beijing slams US chip law as reckless"]) == [affair[8]]
assert len(rung([("macro", "BOJ raises rates to 1.5%"), ("macro", "ECB raises rates to 2.75%"), ("macro", "ECB raises rates again, a second bank to do so in a day")])) == 2
twice = [("eslt", "Elbit wins contract for rocket launchers from Germany"), ("eslt", "Elbit wins contract for rocket launchers from the Netherlands"),
         ("eslt", "אלביט זכתה בחוזה בהיקף 130 מיליון דולר באסיה"), ("eslt", "אלביט מערכות: חוזה של 130 מיליון דולר ללקוח באסיה"), ("eslt", "אלביט זכתה בחוזה בהיקף 400 מיליון דולר באסיה")]
assert rung(twice) == [twice[i][1] for i in (0, 1, 2, 4)], rung(twice)
same_week = ["China Rare Earth Export Controls and US Chip Curbs", "Trump Told Xi That The U.S. is Willing to Export More Chips to China, Beijing News Agency Claims",
             "US Expands Export Controls on Quantum and Chip Technologies Worldwide"]
assert rung([("macro", t) for t in same_week]) == same_week, "sharing the week's subject is not repeating"
two_names = [("anduril", "Britain picks Anduril to develop drone wingmen for Apache helicopters"), ("anduril", "UK Hires Anduril to Build a Drone Wingman for Its Apaches"),
             ("krmn", "Karman Space & Defense Secures $300 Million L3Harris Long-Term..."), ("krmn", "Karman wins $300M L3Harris deal for missile nozzle assemblies"),
             ("ktos", "Kratos Receives Approximately $200 Million in Funding for Hypersonic System Related Programs"), ("ktos", "Kratos wins ~$200M in hypersonic and national security funding"),
             ("ant", "Anthropic halts work on 2M chips order"), ("ant", "אנתרופיק עברה שווי של 2 טריליון דולר"), ("ant", "Anthropic tops $2 trillion in market value for the first time")]
assert rung(two_names) == [two_names[i][1] for i in (0, 2, 4, 6, 7)], rung(two_names)
assert notify.told_titles([{"s": "nvda", "t": affair[6], "w": 4, "d": -1, "at": scan.iso(DAY["at"])}], DAY["at"])["macro"] == [affair[6]]

fresh()                                                               # and through the scans, one after the other
MOVES.clear()
tale = ["NVIDIA wins contract worth $2 billion with US agency", "NVIDIA awarded $2 billion contract by US agency",
        "Regulators approve: NVIDIA wins contract worth $2 billion with US agency"]
for i, title in enumerate(tale):
    NEWS[:] = [story("nvda", title, DAY["at"] + timedelta(minutes=5 * i))]
    clear()
    scan.run(DAY["at"] + timedelta(minutes=5 * i))
    assert len(sent) == (1, 0, 1)[i], (i, title, sent)
rows = {e["title"]: e for e in public()["updates"]}
assert len({rows[t]["story"] for t in tale}) == 1, "all three are chained into one story, and the third rang all the same"
assert [rows[t].get("noAlert") for t in tale] == [None, "again", None]
one = [story("nvda", tale[0], DAY["at"] + timedelta(hours=1), source=x) for x in ("Reuters", "Bloomberg")] + \
    [story("nvda", "NVIDIA wins $2 billion contract with a US agency", DAY["at"] + timedelta(hours=1), source="CNBC")]
fresh()
NEWS[:] = one
scan.run(DAY["at"] + timedelta(hours=1))
assert len(sent) == 1 and sent[0].count("🔗") == 1 and "דווח גם" in sent[0], sent

read_ones = [{"stockId": "macro", "title": "US Senate passes chip export restrictions", "at": scan.iso(DAY["at"]), "classifiedBy": "model"}]
unread = [{"id": str(i), "stockId": "macro", "title": t, "at": scan.iso(DAY["at"]), "quality": 0.6} for i, t in enumerate((
    "House passes chip export restrictions 331-0", "Senate passes chip export restrictions bill", "Congress passes chip export restrictions, 331-0"))]
assert [e["rep"] for e in scan.mark_repeats(unread, read_ones, BY)] == [0, 2, 1], "a new step is read before the repeats of the old one"
print("16 ok: a new step of an affair rings, and only that")
print("ALL OK")
