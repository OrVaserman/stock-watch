"""Sharp moves and late finds: one alert a bar, honest reasons, honest lessons. Run: python tests/test_moves.py"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import scan  # noqa: E402

tmp = Path(tempfile.mkdtemp())
shutil.copy(scan.WATCH, tmp / "watchlist.json")
scan.WATCH = tmp / "watchlist.json"
scan.DATA, scan.STATE, scan.ANALYSIS = tmp / "data.json", tmp / "state.json", tmp / "analysis.json"
sent = []
scan.send_telegram = lambda text: sent.append(text) or True
scan.fetch_commands = lambda offset: []
scan.translate_he = lambda text: "תרגום: " + text[:20]
scan.fetch_fundamentals = lambda ticker: None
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
scan.fetch_outside = lambda ticker: []
scan.research.fetch_daily = lambda ticker: None
scan.YOUNG_MIN = scan.BASE_MIN
P = scan.parse_iso


def bars(last_day, moves):
    """Thirty quiet daily bars ending the day before last_day, then one bar a move (percent), the last on last_day."""
    vals = [100 + i * 0.1 for i in range(30)]
    for m in moves:
        vals.append(vals[-1] * (1 + m / 100))
    day = last_day.replace(hour=14, minute=30)
    return [(day - timedelta(days=len(vals) - 1 - i), v) for i, v in enumerate(vals)]


def prices(last_day, us_moves, ta_moves=(0.1,)):
    def f(ticker):
        if ticker.endswith(".TA"):
            return [(t, c * 100) for t, c in bars(last_day, ta_moves)], "ILA"
        return bars(last_day, us_moves), "USD"
    return f


def marks(ch):
    n = sum(t.count(ch) for t in sent)
    return n


def state():
    return json.loads(scan.STATE.read_text(encoding="utf-8"))


# 1. One alert a bar. A New York move seen on Monday evening is not announced again after Israeli midnight,
#    and Tuesday's move is announced during Tuesday's session, not held back to the next midnight.
scan.STATE.write_text('{"seen": ["earlier"]}')
scan.fetch_news = lambda *a, **k: []
us = sum(1 for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]
         if s.get("status") == "traded" and s.get("ticker") and not s["ticker"].endswith(".TA"))
mon = datetime(2026, 12, 7, 19, 0, tzinfo=timezone.utc)                    # Monday 21:00 in Israel
scan.fetch_prices = prices(mon, (6.0,))
scan.run(mon)
assert marks("⚡") == us and marks("❓") == us, (marks("⚡"), marks("❓"), us)     # one message a stock: the move and the missing reason
assert len(sent) == 1 and sent[0].count("\n\n") == us - 1, sent
st = state()
assert st["alertV"] == 2 and all(u["bar"] == "2026-12-07" and u["id"].endswith("2026-12-07") for u in st["unexplained"])
n_moves = len(st["unexplained"])
sent.clear()
scan.run(mon + timedelta(hours=3, minutes=10))                              # Tuesday 00:10 in Israel, the same bars
assert marks("⚡") == 0 and marks("❓") == 0, sent
assert len(state()["unexplained"]) == n_moves
sent.clear()
tue = mon + timedelta(days=1)
scan.fetch_prices = prices(tue, (6.0, -5.0))                                # Tuesday's session: a fall of 5%
scan.run(tue)
assert marks("⚡") == us and marks("❓") == us, (marks("⚡"), marks("❓"))
assert sum(u["bar"] == "2026-12-08" for u in state()["unexplained"]) == us
sent.clear()
scan.run(tue + timedelta(hours=3, minutes=10))                              # after midnight again: nothing new
scan.run(tue + timedelta(days=1, hours=3, minutes=10))                      # and a day with no new bar (a holiday)
assert marks("⚡") == 0 and marks("❓") == 0, sent
print("1 ok: one alert a bar, the next session's alert in real time")

# 2. Stored keys from before: a key dated after the last bar is a midnight repeat and must not block the session.
alerted = {"krmn": "2026-12-22", "ktos": "2026-12-21", "amd": "2026-12-18"}
moves = [{"id": "ktos-2026-12-21", "stockId": "ktos", "at": "2026-12-21T14:30:00Z", "changePct": 3.02},
         {"id": "ktos-2026-12-22", "stockId": "ktos", "at": "2026-12-21T22:00:00Z", "changePct": 3.85},
         {"id": "krmn-2026-12-22", "stockId": "krmn", "at": "2026-12-22T15:00:00Z", "changePct": 6.0, "bar": "2026-12-22"}]
for sid in ("krmn", "ktos", "amd"):
    scan.mend_move_keys(alerted, moves, sid, "2026-12-21")
assert alerted == {"krmn": "2026-12-21", "ktos": "2026-12-21", "amd": "2026-12-18"}, alerted
assert [u["id"] for u in moves] == ["ktos-2026-12-21", "ktos-2026-12-22-rep", "krmn-2026-12-22"], moves
assert moves[1].get("explainedBy") and not moves[0].get("explainedBy")
print("2 ok: stored keys repaired once")

# 3. What may explain a move: weighty, not pointing the other way, not older than a day and a half before it.
mv = {"id": "x-2026-12-08", "stockId": "x", "at": "2026-12-08T15:00:00Z", "changePct": -3.2}
ev = lambda d, w, hours: {"stockId": "x", "dir": d, "weight": w, "at": scan.iso(P(mv["at"]) - timedelta(hours=hours)), "title": "t"}
assert scan.explains(ev(-1, 3, 5), mv) and scan.explains(ev(0, 4, 30), mv) and scan.explains(ev(-1, 3, -6), mv)
assert not scan.explains(ev(1, 3, 5), mv)            # good news does not explain a fall
assert not scan.explains(ev(-1, 2, 5), mv)           # a light item does not
assert not scan.explains(ev(-1, 5, 40), mv)          # nor one from two days before
assert not scan.explains(ev(-1, 5, -30), mv)         # nor a new story published more than a day after the move
# the move told again is not its reason, unless the headline says why; and real news speaks before such a report
told = lambda title, **k: dict(ev(-1, 3, 5), kind="move", title=title, stockId="amd", **k)
assert not scan.explains(told("AMD Stock (AMD) Falls 4.2% Premarket to $484, a $35B Drop"), mv)
assert not scan.explains(told("Why Anthropic shares are down 3% in premarket trading on Tuesday?"), mv)
assert scan.explains(told("AMD Stock Falls 2.4% on China Chip Curbs"), mv) and scan.explains(told("מניית AMD יורדת על רקע מגבלות הייצוא"), mv)
# the whole sector moved, and a headline on it says so: that is why this one did. Its opinions and looks back are not
bank = lambda d=-1, kind="move", w=2: dict(ev(d, w, 5), kind=kind, sect=1, title="הבנקים צונחים לפני החלטת הריבית")
assert scan.explains(bank(), mv) and scan.explains(bank(kind="fact"), mv) and not scan.explains(bank(1), mv) and not scan.explains(bank(0), mv)
assert not scan.explains(bank(kind="opinion"), mv) and not scan.explains(bank(kind="recap"), mv) and not scan.explains(bank(w=1), mv) and not scan.explains(dict(bank(), sect=0), mv)
law = dict(ev(-1, 4, 20), kind="fact", title="House passes the chip export bill", stockId="nvda")
view = dict(ev(-1, 3, 5), kind="opinion", title="Analyst cuts AMD to hold", stockId="amd")
why = lambda pool, peers=(), seen="": scan.best_reason(pool, "amd", mv, peers, seen)
assert why([told("AMD falls after the vote"), view]) is view and why([view, law], ["nvda"], "sector") is law
assert why([view, law], ["nvda"], "alone") is view and why([law], ["nvda"], "market") is None
# general news counts only for the sectors it is marked for, and only the way it pulls them
bill = dict(law, stockId="macro", dir=0, effects={"chips": -1, "ai": -1, "banks": 0})
tax = dict(law, stockId="macro", dir=0, effects={"banks": -1}, title="Bank of Israel proposes higher taxes", at=ev(-1, 4, 1)["at"])
rule = {k: v for k, v in dict(bill, label="מגבלות יצוא שבבים").items() if k != "effects"}
gen = lambda pool, cat, move=mv: scan.best_reason(pool, "amd", move, [], "market", cat)
assert gen([bill, tax], "chips") is bill and gen([tax], "chips") is None and gen([bill], "banks") is None and gen([rule], "chips") is rule
assert gen([bill, tax], "chips", dict(mv, changePct=5.0)) is None, "a rise is not explained by what pulls the sector down"
assert gen([dict(bill, weight=3)], "chips") is None and why([dict(law, dir=0)], ["nvda"], "sector") is None
own = dict(law, stockId="amd", at=ev(-1, 4, 25)["at"])
assert why([law, own], ["nvda"], "sector") is own, "of two equals, the company's own news"
assert scan.reason_from(law, "amd", {"nvda": "NVIDIA"}) == "ידיעה על NVIDIA" and scan.reason_from(own, "amd", {}) == ""
assert scan.reason_from(dict(law, stockId="macro"), "amd", {"nvda": "NVIDIA"}) == "חדשות כלליות"
# what was published well before the close the move is measured from was in that price already; a weekend is not too long
monday = {"at": "2026-12-14T15:00:00Z", "changePct": -5.0, "from": "2026-12-11T21:00:00Z"}
item = lambda at: dict(ev(-1, 4, 0), at=at, kind="fact")
assert scan.explains(item("2026-12-11T22:30:00Z"), monday) and scan.explains(item("2026-12-11T19:30:00Z"), monday)
assert not scan.explains(item("2026-12-11T15:00:00Z"), monday)
print("3 ok: a reason has to fit the move")

# 4. A move that had its reason when first seen keeps it: no "no reason found" once the reason has aged.
scan.STATE.write_text('{"seen": ["earlier"]}')
sent.clear()
wed = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)
names = {s["id"]: s for s in json.loads(scan.WATCH.read_text(encoding="utf-8"))["stocks"]}
target = next(s for s in names.values() if s.get("ticker") == "NVDA")
q0 = target["queries"][0]


def news_for(title, hours_ago, source="Reuters"):
    def f(query, lang, *a, **k):
        if query == q0:
            return [{"title": title, "source": source, "url": "https://example.com/n1", "at": wed - timedelta(hours=hours_ago)}]
        return []
    return f


scan.fetch_news = news_for("NVIDIA wins contract worth $2 billion with US agency", 2)
scan.fetch_prices = prices(wed, (6.0,))
scan.run(wed)
rec = next(u for u in state()["unexplained"] if u["stockId"] == target["id"])
assert rec.get("explainedBy"), rec
own = [b for t in sent for b in t.split("\n\n") if "⚡" in b and target["name"] in b.split("\n")[0]]     # others name it as a peer
assert len(own) == 1 and "❓" not in own[0] and "סיבה אפשרית" in own[0], sent
sent.clear()
scan.fetch_news = lambda *a, **k: []
scan.run(wed + timedelta(days=3))                                           # the weekend: same bar, the reason is old now
assert marks("❓") == 0 and marks("⚡") == 0, sent
print("4 ok: a move explained at first sight stays explained")

# 5. Late finds. The gap is from publication to the moment the search found the headline; a copy of a story
#    already held is not a late find; one such lesson a day for a stock; and the lesson says what changed.
scan.STATE.write_text('{"seen": ["earlier"]}')
scan.DATA.unlink()
scan.research.ARCHIVE.unlink(missing_ok=True)          # it has this very headline from days before (see mark_redated)
day = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
scan.fetch_prices = prices(day, (0.2,))
wed = day
scan.fetch_news = news_for("NVIDIA wins contract worth $2 billion with US agency", 30)
res, _ = scan.run(day)
late = [x for x in res["lessons"] if x["id"].startswith("l-late-")]
assert len(late) == 1 and "30 שעות" in late[0]["title"], [x["title"] for x in res["lessons"]]
assert "נסרק עכשיו" not in late[0]["fix"] and "לא נמצא חיפוש חדש" in late[0]["fix"], late[0]["fix"]
assert any(abs(x["h"] - 30) < 0.2 for x in state()["lags"]), state()["lags"]
# the same story from another site, a day and a half late: already held, so no lesson (and it is the same day anyway)
wed = day + timedelta(minutes=15)
scan.fetch_news = news_for("Nvidia awarded $2 billion contract by US agency, wins big", 36, "Benzinga")
res, _ = scan.run(wed)
assert len([x for x in res["lessons"] if x["id"].startswith("l-late-")]) == 1
# a different important story the next day, also late: a new lesson
wed = day + timedelta(days=1)
scan.fetch_prices = prices(wed, (0.2, 0.1))
scan.fetch_news = news_for("NVIDIA to acquire chip designer in $9 billion deal", 10)
res, _ = scan.run(wed)
assert len([x for x in res["lessons"] if x["id"].startswith("l-late-")]) == 2, [x["title"] for x in res["lessons"]]
stored = res["updates"]
copy = {"id": "zz", "stockId": target["id"], "title": "Nvidia awarded $2 billion contract by US agency, wins big",
        "at": scan.iso(day - timedelta(hours=20)), "foundAt": scan.iso(day + timedelta(hours=5))}
assert scan.told_before(copy, stored, names)
assert not scan.told_before(dict(copy, title="NVIDIA recalls graphics cards after fire reports"), stored, names)
# told by one lesser outlet alone and found nine hours late: it rings with a word of warning. One found at once has none
WARNING = "ייתכן שזו כתבה ישנה שקיבלה תאריך חדש"
sent.clear()
wed = day + timedelta(days=2)
scan.fetch_prices = prices(wed, (0.2, 0.1, 0.1))
scan.fetch_news = news_for("NVIDIA wins $4 billion contract for Lumora photonic racks in Poland", 9, "Some Blog")
scan.run(wed)
assert sum("Some Blog" in t and WARNING in t for t in sent) == 1, sent
sent.clear()
wed = day + timedelta(days=3)
scan.fetch_prices = prices(wed, (0.2, 0.1, 0.1, 0.1))
scan.fetch_news = news_for("NVIDIA sued for $7 billion by European publishers over training data", 1, "Some Blog")
scan.run(wed)
assert sum("Some Blog" in t for t in sent) == 1 and not any(WARNING in t for t in sent), sent
# and the same story, as the archive shows, of weeks ago: on the site as an old one, and no alert
sent.clear()
book = json.loads(scan.research.ARCHIVE.read_text(encoding="utf-8"))
book["events"].append(dict(book["events"][-1], id="dec1", stockId=target["id"], source="Reuters", at="2026-12-01T10:00:00Z", foundAt="2026-12-01T10:05:00Z", rule="contract",
                           title="NVIDIA lands $5 billion Quantara supercomputer order from Norway"))
scan.research.ARCHIVE.write_text(json.dumps(book), encoding="utf-8")
wed = day + timedelta(days=4)
scan.fetch_prices = prices(wed, (0.2, 0.1, 0.1, 0.1, 0.1))
scan.fetch_news = news_for("NVIDIA wins $5 billion order for Quantara supercomputer in Norway", 9, "Some Blog")
res, _ = scan.run(wed)
old_one = next(e for e in res["updates"] if "Quantara" in e["title"])
assert old_one["past"] == "2026-12-01" and not any("Some Blog" in t for t in sent), (old_one, sent)
print("5 ok: late finds are measured to the find, counted once a story and once a day")

# 6. Lessons shown: the late-find lessons no longer crowd out the rest.
many = [{"id": f"l-late-{i}", "at": f"2026-12-{10 + i // 6:02d}T10:00:00Z", "stockId": "ant" if i % 2 else "nvda", "title": "t"} for i in range(40)]
other = [{"id": f"l-x-{i}", "at": "2026-12-01T10:00:00Z", "title": "t"} for i in range(30)]
shown = scan.trim_lessons(many[:20] + other + many[20:])
assert sum(x["id"].startswith("l-late-") for x in shown) <= scan.LATE_SHOWN
assert all(x in shown for x in other) and len(shown) <= 80
keys = [(x["stockId"], x["at"][:10]) for x in shown if x["id"].startswith("l-late-")]
assert len(keys) == len(set(keys)), keys
assert '""' not in scan.trim_lessons([{"id": "l-k", "at": "2026-12-17T10:00:00Z", "title": "t", "fix": 'החיפוש "" נוסף לסריקה הקבועה של המניה.'}])[0]["fix"]
print("6 ok: at most a few late-find lessons shown, one a stock a day")

# 7. The weekly summary names as fallers only stocks that fell, and the search table drops silent sources.
hist = {"a": ("A", [(day - timedelta(days=9 - i), v) for i, v in enumerate([100] * 5 + [100, 101, 102, 103, 104])]),
        "b": ("B", [(day - timedelta(days=9 - i), v) for i, v in enumerate([100] * 5 + [100, 100.2, 100.5, 100.8, 101.1])])}
txt = scan.weekly_report([{"id": "a", "name": "אלפא"}, {"id": "b", "name": "ביתא"}], [], [], [], hist, day)
assert "עלו הכי הרבה" in txt and "ירדו הכי הרבה" not in txt, txt
# how soon a story that matters is found: by its first report, a story once, without old ones, light ones and general news
when = lambda h: scan.iso(day - timedelta(hours=h))
found = lambda i, out, after, **k: dict({"id": f"f{i}", "story": f"s{i}", "stockId": "eslt", "at": when(out), "foundAt": when(out - after / 60), "via": "google", "weight": 3}, **k)
week = [found(i, 30 + i, 10 + i) for i in range(19)]
assert scan.time_to_find(week, day) is None, "too few to say"
week += [found(50, 20, 700, story="s1"), found(51, 50, 120), found(52, 50, 900, weight=2), found(53, 50, 900, past="2026-11-01"), found(54, 50, 900, stockId="macro"),
         found(55, 24 * 9, 900), found(56, 50, 900, via="backfill")]
assert scan.time_to_find(week, day) == {"min": 20, "hour": 95, "n": 20}, scan.time_to_find(week, day)
info = scan.search_summary({"engines": {"2026-12-14": {"google": {"items": 5, "new": 1}, "globenewswire": {"items": 0, "new": 0}}}}, {}, {}, day)
assert list(info["engines"]) == ["google"], info
print("7 ok: weekly fallers really fell; a silent source is not listed")

# 8. A site's index page is not news: not taken from a search, and dropped from memory if it is already there.
assert scan.NOT_NEWS_RE.search("אלביט מערכות - כל הכתבות והמידע הקשורים לאלביט מערכות - עמוד 90")
assert not scan.NOT_NEWS_RE.search("אלביט מערכות זכתה בחוזה: עמוד התווך של ההגנה האווירית")
# the quote page of one option is no news; a report on options is
assert scan.NOT_NEWS_RE.search("AMD Feb 2027 670.000 call (AMD270219C00670000) interactive stock chart")
assert scan.NOT_NEWS_RE.search("AMD Dec 2026 487.500 put (AMD261230P00487500) Stock Price, News, Quote & History")
assert not scan.NOT_NEWS_RE.search("AMD call options surge as traders bet on $670 by February 2027")
assert not scan.NOT_NEWS_RE.search("Nvidia's Market Value Erased by $2.5 Trillion; Historical Data Shows Most Peers Rebounded")
old = [{"id": "p1", "stockId": "eslt", "at": scan.iso(day), "title": "אל על - כל הכתבות והמידע הקשורים לאל על - עמוד 77"},
       {"id": "p2", "stockId": "eslt", "at": scan.iso(day), "title": "אלביט מערכות זכתה בחוזה בגרמניה"}]
assert [e["id"] for e in scan.retain_events(old, day)] == ["p2"]
scan.STATE.write_text('{"seen": ["earlier"]}')
scan.DATA.unlink()
wed = day
scan.fetch_news = news_for("NVIDIA - כל הכתבות והמידע הקשורים ל-NVIDIA - עמוד 12", 1, "ביזפורטל")
res, _ = scan.run(day)
assert not res["updates"], res["updates"]
print("8 ok: an index page is not stored as news")

# 9. The digest calls a change "today's" only when the stock's market has traded today.
nine = datetime(2026, 12, 15, 7, 0, tzinfo=timezone.utc)                    # 09:00 in Israel: no market has opened
rows = [{"id": "a", "name": "אלפא", "changePct": -4.2, "barDate": "2026-12-14", "forecast": {"dir": "up", "confidence": 43, "basis": "base"}},
        {"id": "b", "name": "ביתא", "changePct": 1.0, "barDate": "2026-12-15", "forecast": {"dir": "flat", "confidence": 60, "basis": "base"}}]
scan.llm_ready = lambda: False
txt = scan.digest(rows, [], nine)
la, lb = [l for l in txt.split("\n") if "אלפא" in l][0], [l for l in txt.split("\n") if "ביתא" in l][0]
assert "ביום המסחר האחרון" in la and "היום" not in la.replace("ביום המסחר האחרון", ""), la
assert "היום" in lb and "ביום המסחר האחרון" not in lb, lb
by_habit = [dict(r, forecast=dict(r.get("forecast") or {"dir": "flat", "confidence": 60}, basis="base")) for r in rows]
said = scan.digest(by_habit, [], nine)          # the plain one: what holds for every line is said once
assert said.count("ההרגל") == 1 and "חוץ מאלה" not in said, said
said = scan.digest([dict(by_habit[0], forecast={"dir": "up", "confidence": 61, "basis": "newyork"}), *by_habit[1:]], [], nine)
assert said.count("ההרגל") == 1 and "חוץ מאלה שכתוב לידן אחרת" in said and said.count("לפי המחיר בניו יורק") == 1, said
early = scan.digest([dict(r, barDate="2026-12-14") for r in rows], [], nine)          # nothing has traded today: said once
assert "השווקים עוד לא נפתחו היום" in early and " היום ·" not in early and "ביום המסחר האחרון ·" not in early, early
asked = {}
scan.llm_ready = lambda: True
scan.ask_model = lambda kind, system, user, max_tokens=0: asked.update(user=json.loads(user), system=system) or None
scan.digest(rows, [], nine)
fa, fb = asked["user"]["stocks"]
assert "change_last_session_pct" in fa and "change_today_pct" not in fa and "change_today_pct" in fb, (fa, fb)
assert "change_last_session_pct" in asked["system"]
# ... nor is what came out after a session told as the reason for its change: on Jan 2 2027 El Al had closed at -1.3% eleven hours before the sky was closed
night = {"id": "n1", "stockId": "elal", "at": "2026-12-14T22:54:00Z", "foundAt": "2026-12-14T23:00:00Z", "title": "המרחב האווירי נסגר", "titleHe": "המרחב האווירי נסגר", "weight": 5, "impact": "down"}
scan.digest([dict(r, barDate="2026-12-14") for r in rows], [night], nine)
facts = asked["user"]
assert facts["news"][0]["at"] == "2026-12-15 00:54" and {s["session"] for s in facts["stocks"]} == {"2026-12-14"} and "never tell the two as cause and effect" in asked["system"]
scan.ask_model, scan.llm_ready = (lambda *a, **k: None), (lambda: False)
print("9 ok: yesterday's change is not reported as today's")

# 10. Hapoalim jumps, and no other bank is on the list: the alert says whether the others did
sent.clear()
scan.STATE.write_text('{"seen": ["earlier"]}')
scan.fetch_news = lambda *a, **k: []
tues = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
quiet, jump = prices(tues, (0.1,), (0.1, 0.2)), prices(tues, (0.1,), (0.1, 4.0))
asked_ = []
scan.fetch_prices = lambda t: asked_.append(t) or (jump if t in ("POLI.TA", "LUMI.TA", "DSCT.TA", "MZTF.TA") else quiet)(t)
scan.run(tues)
text = "\n".join(sent)
assert "בנק הפועלים" in text and "מניות בנקים אחרות: " in text and "לאומי" in text and "נראה כמו תנועה של כל הענף" in text, text
assert {"LUMI.TA", "FIBI.TA"} <= set(asked_)
asked_.clear()
scan.run(tues + timedelta(minutes=5))
assert not {"LUMI.TA", "FIBI.TA"} & set(asked_), "the others are asked only for an alert"
print("10 ok: the other banks when one of them jumps")
print("ALL OK")
