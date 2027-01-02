"""News of the war: what counts as it, from where it comes, and how much of it rings.
Run: python tests/test_war.py"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ["GEMINI_API_KEY"] = "test-key"            # a reader exists: the headlines may wait for it
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import notify  # noqa: E402
import scan  # noqa: E402
import sources  # noqa: E402
import war  # noqa: E402

UTC, IL = timezone.utc, ZoneInfo("Asia/Jerusalem")
NOW = datetime(2027, 1, 2, 2, 40, tzinfo=UTC)

# 1. What counts: a side and an act, in either language and order
YES = ["U.S. strikes Iran nuclear sites", "US and Israel launch strikes on Iran", "Israel attacks Iran", "Trump says U.S. bombed Iranian targets",
       "Explosions heard in Tehran", "Iran fires dozens of missiles at Israel", "Iran vows retaliation after U.S. strikes", "Israel closes its airspace",
       "Houthis attack tanker in Red Sea", "Hezbollah rockets hit northern Israel", "Missiles at central Israel",
       "Oil prices climb, bitcoin slides as U.S. and Israel launch new strikes on Iran", "Oil jumps as Iran war widens",
       'ארה"ב וישראל תקפו באיראן', 'צה"ל תוקף בטהרן', "ישראל תקפה מטרות באיראן", "איראן שיגרה טילים לישראל", "מתקפת טילים מאיראן", "המרחב האווירי נסגר",
       "המרחב האווירי של ישראל נסגר עד להודעה חדשה", "פיקוד העורף: אין לימודים מחר", "הבורסה ביום שאחרי התקיפה באיראן", "חיזבאללה ירה טילים לצפון"]
NO = ["Elbit wins $100 million missile contract", "Israel's Rafael unveils new missile interceptor", "Software war heats up between OpenAI and Anthropic",
      "Iran nuclear talks resume in Oman", "Trump eases Iran sanctions", "Price war: Israeli supermarkets cut prices", "AI chip war with China escalates",
      "Elbit sells UK drone engine factory after years of anti-Israel attacks", "Iran ceasefire enters into force after strikes", "Warner Bros deal", "", None,
      "הפסקת האש עם איראן נכנסה לתוקף", "ההסכם עם איראן נכנס לתוקף", "אלביט זכתה בחוזה לטילים", "מלחמת המחירים של הבנקים", "איראן והסנקציות: מה הלאה"]
assert [t for t in YES if not war.about(t)] == [] and [t for t in NO if war.about(t)] == []
assert {scan.match_rule(t, scan.MACRO_RULES)["label"] for t in YES} == {"הסלמה ביטחונית"}
# its end, in the words papers use; and whose death is news of the war though no strike is named
for over in ("הפסקת האש נכנסה לתוקף", "טראמפ: המלחמה תסתיים בתוך ימים", "Trump says war will end within days", "Trump pushes to end the Iran war", "סיום המלחמה מתקרב", "הלחימה נפסקה"):
    assert scan.match_rule(over, scan.MACRO_RULES)["label"] == "רגיעה ביטחונית" and not war.about(over), over
for other in ("Chip war over AI exports heats up", "Trump moves to end trade war with China", "Streaming war over sports rights", "מלחמת המחירים של הבנקים"):
    assert scan.match_rule(other, scan.MACRO_RULES) is None, other
assert war.about("Khamenei killed in strike, Iranian media report") and war.about("חמינאי חוסל") and not war.about("חמינאי נאם בטהרן")
assert scan.match_rule("Iran and Israel agree to a ceasefire", scan.MACRO_RULES)["label"] == scan.match_rule("הפסקת אש עם איראן", scan.MACRO_RULES)["label"] == "רגיעה ביטחונית"
assert scan.match_rule("Elbit wins $100 million missile contract", scan.MACRO_RULES) is None and scan.match_rule("Fed cuts rates again", scan.MACRO_RULES)["label"] == "הורדת ריבית"
print("1 ok: what counts as the war")


# 2. It comes from the papers that are read whole, as general news; the rest of their front page does not
class R:
    def __init__(self, content=b""):
        self.status_code, self.content, self.text = 200, content, content.decode("utf-8", "ignore")


def rss(titles, at=NOW - timedelta(minutes=20)):
    row = lambda t: f"<item><title>{t}</title><link>https://x/{abs(hash(t))}</link><pubDate>{at:%a, %d %b %Y %H:%M:%S} GMT</pubDate></item>"
    return ("<?xml version='1.0' encoding='utf-8'?><rss><channel>" + "".join(map(row, titles)) + "</channel></rss>").encode("utf-8")


FRONT = {"cnbc.com/id/100003114": ["U.S. strikes Iran nuclear sites", "Ten recipes for the new year"], "StoryRss2.xml": ["צה״ל תוקף בטהרן", "הזמרת השיקה אלבום"],
         "twz.com": ["Iran fires missiles at a US base"]}            # a trade paper is not asked for general news
calls = []
scan.fetch_news = lambda q, lang, *a, **k: calls.append(q) or ([{"title": "הבורסה ביום שאחרי התקיפה באיראן", "at": NOW - timedelta(minutes=9), "url": "u", "source": "כלכליסט"}] if "calcalist" in q else [])
get = lambda url, headers=None, **kw: R(rss(next((v for k, v in FRONT.items() if k in url), [])))
STOCKS = [{"id": "poli", "name": "בנק הפועלים", "ticker": "POLI.TA", "category": "banks", "status": "traded", "match": ["הפועלים"]}]
got, _, _, status = scan.extra_sources(STOCKS, set(), NOW, {"started": {f["id"]: "2026-12-01" for f in sources.FEEDS}}, "2027-01-02", 4, get, {"id": "macro"})
assert sorted((e["via"], e["stockId"], e["title"]) for e in got) == [("cnbc", "macro", "U.S. strikes Iran nuclear sites"), ("s-calcalist", "macro", "הבורסה ביום שאחרי התקיפה באיראן"),
                                                                     ("ynet-news", "macro", "צה״ל תוקף בטהרן")], got
assert all(e["rule"] == "geopolitics" and e["weight"] == 3 and not e["important"] and not e["norule"] for e in got)
print("2 ok: from the papers that are read whole")

# 3. The reader sees it within a quarter of an hour, when it has used up its calls for now
asked = []
scan.classify_allowance = lambda now=None: 0


def reader(kind, system, user, max_tokens=0, **k):
    asked.append(json.loads(user))
    scan.LLM["ok"] = datetime.now(UTC).isoformat(timespec="seconds")
    return {"items": [{"i": x["i"], "relevant": True, "type": "geopolitics", "dir": 0, "weight": 4, "he": "ארה״ב תקפה באיראן", "kind": "fact", "effects": {"defense": 1, "aviation": -1}} for x in asked[-1]]}


scan.ask_model = reader
fresh = lambda title, **k: dict({"id": title[:9], "stockId": "macro", "title": title, "at": scan.iso(NOW), "foundAt": scan.iso(NOW), "source": "CNBC", "quality": 0.9, "norule": False,
                                 "rule": "geopolitics", "label": "הסלמה ביטחונית", "weight": 3, "classifiedBy": "rules", "dir": 0, "important": False, "impact": "flat", "url": ""}, **k)


def read(minutes, *events):
    asked.clear()
    scan.READ_IDS.clear()
    scan.CALLS.clear()
    scan.CALLS["read"], scan.BUDGET["used"] = 50, 0
    scan.LLM.clear()
    scan.LLM["ok"] = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    scan.refine_with_model(list(events), {}, waits=lambda e: True, ripe=lambda new: True)
    return len(asked)


assert read(war.WAIT_MIN - 2, fresh(YES[0])) == 0 and read(war.WAIT_MIN + 1, fresh(YES[0])) == 1
assert read(war.WAIT_MIN + 1, fresh("Fed officials differ on rates")) == 0, "the rest keep to the pace"
assert read(war.WAIT_MIN + 1, fresh(YES[0])) == 1 and scan.CALLS["war"] == 1 and scan.CALLS["read"] == 51, "counted by itself as well"


def spent(**k):
    asked.clear()
    scan.CALLS.clear()
    scan.CALLS.update(k)
    scan.LLM["ok"] = (datetime.now(UTC) - timedelta(minutes=war.WAIT_MIN + 1)).isoformat(timespec="seconds")
    scan.LLM.pop("readAt", None)
    scan.refine_with_model([fresh(YES[1])], {}, waits=lambda e: True, ripe=lambda new: True)
    return len(asked)


assert spent(read=10 ** 6) == 0, "a day's calls are a day's calls"
assert spent(read=50, war=war.CALLS_A_DAY) == 0 and spent(read=50, war=war.CALLS_A_DAY - 1) == 1, "so many a day out of pace"
assert "a war is weighed by its turns" in scan.CLASSIFY_SYSTEM
print("3 ok: read without waiting for the pace")

# 4. One alert in some hours, unless the next is weightier
ev = lambda title, weight=4, minutes=0, sid="macro": {"stockId": sid, "title": title, "weight": weight, "dir": 0, "at": scan.iso(NOW + timedelta(minutes=minutes))}
log = []
notify.remember(log, ev(YES[0]), scan.iso(NOW))
at = lambda minutes: NOW + timedelta(minutes=minutes)
weigh = notify.term_weights([])
assert notify.hold_back(ev(YES[5], minutes=90), log, at(90), (), weigh) == "again" and notify.hold_back(ev(YES[5], 5, 90), log, at(90), (), weigh) == ""
assert notify.hold_back(ev(YES[5], minutes=250), log, at(250), (), weigh) == "", "the next one, hours later"
assert notify.hold_back(ev("Iran and Israel agree to a ceasefire", minutes=60), log, at(60), (), weigh) == "", "its end is news of another kind"
assert notify.hold_back(ev("Fed raises rates by a quarter point", minutes=60), log, at(60), (), weigh) == ""
assert notify.hold_back(ev("Iran war lifts El Al shares", minutes=60, sid="elal"), log, at(60), (), weigh) == "", "a company's own news is not meant"
print("4 ok: one alert in some hours")

# 5. After a turn since the last close the morning's ranges come with a word of caution
il = lambda d, h, m=0: datetime(2027, 1, d, h, m, tzinfo=IL)
row = [{"id": "poli", "name": "בנק הפועלים", "focus": True, "currency": "ILS", "barDate": "2027-01-01", "reach": {"d": "2027-01-04", "lo": -2.3, "hi": 2.4, "pLo": 77.3, "pHi": 81.0, "why": "weekend"}}]
told = dict(fresh(YES[0]), classifiedBy="model", kind="fact", weight=4, titleHe="ארה״ב תקפה באיראן", at=scan.iso(il(2, 3)))
say = lambda *events: scan.reach_block(row, [], il(4, 9, 1), events)
assert "⚠️ מאז הסגירה האחרונה: ארה״ב תקפה באיראן." in say(told) and "ולא על ימים שאחרי אירוע כזה" in say(told)
for quiet in (dict(told, weight=3), dict(told, kind="opinion"), dict(told, classifiedBy="rules"), dict(told, at=scan.iso(il(1, 12))), dict(told, stockId="elal"), dict(told, title="Fed raises rates")):
    assert "⚠️" not in say(quiet) and "היכן צפויה הסגירה היום" in say(quiet), quiet
assert "⚠️" in say(dict(told, title="Israel and Iran agree to a ceasefire")) and "⚠️" not in say(dict(told, title="Russia and Ukraine agree to a ceasefire"))
assert war.turn([told, dict(told, id="b", weight=5, titleHe="מלחמה")], il(1, 14), scan.parse_iso)["titleHe"] == "מלחמה"
print("5 ok: a word of caution under the ranges")

# 6. When a war begins: what the stocks did the two times before, from their own closes
days = lambda start, n: [(datetime.fromisoformat(start) + timedelta(days=k)).date().isoformat() for k in range(n)]
book = {"d": days("2025-06-11", 8) + days("2026-02-26", 9), "c": [100, 100, 104, 0, 0, 0, 90, 90] + [200, 200, 190, 0, 0, 0, 210, 1, 1]}
assert war.then(book) == [(4.0, -10.0), (-5.0, 5.0)], war.then(book)          # the first close on the day it began or after it, and the fifth
assert war.then({"d": days("2026-02-26", 9), "c": [200, 200, 190, 0, 0, 0, 210, 1, 1]}) == [None, (-5.0, 5.0)] and war.then({}) == [None, None]
assert war.then({"d": days("2025-06-11", 8) + days("2026-02-26", 4), "c": [100] * 12})[1] is None, "the fifth close is not in yet"
assert str(war.then({"d": days("2025-06-11", 8) + days("2026-02-26", 9), "c": [10000, 10000, 9999.9, 1, 1, 1, 9999.9, 1] + [1] * 9})[0]) == "(0.0, 0.0)", "no minus before a zero"
text = war.precedents([("א", war.then(book)), ("חדשה", [None, (1.0, 2.0)])], scan.pct)
assert "• א: " in text and "חדשה" not in text and "יוני 2025 · פברואר 2026" in text and "לא סימן לקנות או למכור" in text and war.precedents([("חדשה", [None, None])], scan.pct) == ""
other = dict(book, c=[c * 3 if k > 9 else c for k, c in enumerate(book["c"])])
bars = {"t": {"^TA125.TA": book, "POLI.TA": book, "ESLT.TA": book, "ESLT": other, "PLTR": book, "AMD": book}}
site = lambda sid, name, cur, **k: dict({"id": sid, "ticker": sid.upper(), "name": name, "currency": cur, "barDate": "2027-01-01", "reach": {"d": "2027-01-04"}}, **k)
out = [site("poli", "בנק הפועלים", "ILS"), site("eslt", "אלביט", "ILS", focus=True), site("pltr", "Palantir", "USD", focus=True, barDate="2026-12-31"), site("amd", "AMD", "USD", barDate="2026-12-31")]
began = dict(told, weight=5)
load = lambda *a: bars
kept = scan.war_record(None, out, [began], il(2, 5), load)
assert (kept["opens"], kept["title"], kept["until"]) == ("2027-01-04", "ארה״ב תקפה באיראן", scan.iso(il(4, 17, 25))) and [r[0] for r in kept["rows"]] == ["ת״א-125", "בנק הפועלים", "אלביט", "Palantir"], kept
text = scan.war_block(kept, il(2, 9))
assert [x in text for x in ("ת״א-125", "בנק הפועלים", "אלביט", "Palantir", "AMD")] == [True, True, True, True, False] and text.count("+4.0%") == 4 and "לא נכנסה לחישוב" in text, text
assert scan.war_block(kept, il(3, 9)) == "" and scan.war_block(kept, il(4, 9)) == text and scan.war_block(None, il(4, 9)) == "", "on the first morning, and when Tel Aviv opens"
# what opens no record: a turn that is no beginning, one that the last close already knew, and the end of a war, which weighs as much
for e in (told, dict(began, at=scan.iso(il(1, 12))), dict(began, title="Israel and Iran agree to a ceasefire"), dict(began, kind="opinion")):
    assert scan.war_record(None, out, [e], il(2, 5), load) is None, e
# through the day it opens it stays, though the last bar is today's by then; and the same war, told of again, opens no other
open_ = [dict(s, barDate="2027-01-04") for s in out]
again = dict(began, id="again", at=scan.iso(il(5, 22)))
assert scan.war_record(kept, open_, [began], il(4, 12), load) is kept and scan.war_record(kept, [dict(s, barDate="2027-01-05", reach={"d": "2027-01-06"}) for s in out], [began, again], il(6, 8), load) is kept
far = {"at": "2026-06-01T00:00:00Z", "title": "", "opens": "2026-06-01", "until": "2026-06-01T14:25:00Z", "rows": []}
assert scan.war_record(far, out, [began], il(2, 5), load)["opens"] == "2027-01-04", "another war"
assert scan.war_record(None, [dict(s, reach=None) for s in out], [began], il(2, 5), load) is None and scan.war_record(None, [], [began], il(2, 5), load) is None
marked = lambda title, **fx: {"label": "גיאופוליטיקה", "title": title, "effects": dict({"banks": -1, "aviation": -1, "defense": 1}, **fx)}
strike = marked('ישראל וארה"ב תקפו באיראן; עשרות טילים שוגרו לישראל')
assert [scan.macro_lean(strike, c) for c in ("banks", "aviation", "defense", "tech")] == [0, -1, 1, 0], "the reader's mark for a bank is not taken from the fighting"
for money in ("Moody's cuts Israel's rating over war with Iran", "מודי'ס הורידה את דירוג ישראל בגלל המלחמה באיראן", "War with Iran widens Israel's deficit"):
    assert war.about(money) and scan.macro_lean(marked(money), "banks") == -1, money
assert scan.macro_lean(marked("Fed raises rates"), "banks") == -1 and scan.macro_lean(marked("Israel and Iran agree to a ceasefire", banks=1), "banks") == 1
assert scan.macro_lean({"label": "הסלמה ביטחונית"}, "banks") == 0 and scan.macro_lean({"label": "הסלמה ביטחונית"}, "defense") == 1
# a sharp move with no reason of its own is set against the war, until Tel Aviv has closed on it
block = lambda sid, tick, cat, when, why=None: notify.sharp_block(sid, -4.7, 2.4, True, why=why, behind=scan.war_behind(kept, {"ticker": tick, "category": cat}, when))
assert "💡 הרקע: ארה״ב תקפה באיראן. סיבה שנוגעת לחברה עצמה לא נמצאה." in block("אל על", "ELAL.TA", "aviation", il(4, 10, 20)) and "לא נמצאה סיבה בחדשות" not in block("אל על", "ELAL.TA", "aviation", il(4, 10, 20))
assert "הרקע" in block("Kratos", "KTOS", "defense", il(4, 12)) and "❓" in block("AMD", "AMD", "chips", il(4, 12)) and "❓" in block("אל על", "ELAL.TA", "aviation", il(4, 18))
alone = lambda b: notify.sharp_block("אל על", -4.7, 2.4, True, index=1.2, market=".TA", behind=b)
assert "לא זזו איתה.\n💡 הרקע" in alone("מלחמה") and "אז כנראה מדובר בחברה עצמה" not in alone("מלחמה") and "אז כנראה מדובר בחברה עצמה" in alone(""), alone("מלחמה")
assert "סיבה אפשרית: דוחות" in block("אל על", "ELAL.TA", "aviation", il(4, 10, 20), why="דוחות") and scan.war_behind(None, {"ticker": "ELAL.TA"}, il(4, 10)) == ""
print("6 ok: what happened the two times before")

# 7. The morning's analysis knows that the war began after the last close, and what the share did the two times before
st = {"id": "poli", "name": "בנק הפועלים", "nameEn": "Bank Hapoalim", "ticker": "POLI.TA", "category": "banks", "status": "traded", "match": ["הפועלים"]}
last = {"id": "poli", "barDate": "2027-01-01", "history": [{"p": 78.0}, {"p": 79.1}], "changePct": 1.4, "currency": "ILS", "price": 79.1}
got = scan.war_facts(kept, st, last, il(2, 7))
assert got == {"headline": "ארה״ב תקפה באיראן", "reported": "2027-01-02 03:00", "earlier_rounds": [
    {"broke_out": "יוני 2025", "first_close_pct": 4.0, "about_a_week_later_pct": -10.0}, {"broke_out": "פברואר 2026", "first_close_pct": -5.0, "about_a_week_later_pct": 5.0}]}, got
ny = {"name": "Kratos", "ticker": "KTOS", "category": "defense"}
assert set(scan.war_facts(kept, ny, {"barDate": "2026-12-31"}, il(3, 7))) == {"headline", "reported"}, "no prices from then are kept for it"
for nobody in ((ny | {"category": "chips"}, {"barDate": "2026-12-31"}, il(2, 7)), (ny | {"ticker": None}, {}, il(2, 7)), (st, last, il(4, 18)), (st, dict(last, barDate="2027-01-04"), il(4, 12))):
    assert scan.war_facts(kept, *nobody) is None, nobody
assert scan.war_facts(None, st, last, il(2, 7)) is None
asked = []
scan.llm_ready = lambda: True
scan.ask_model = lambda models, system, user, **k: asked.append((system, scan.json.loads(user))) or {"score": 0, "summary": "ניתוח."}
fight = [dict(told, id=f"w{k}", title=t, weight=5, at=scan.iso(il(2, 1, k))) for k, t in enumerate(
    ("U.S. launches airstrikes against Iran", "Missiles fired from Tehran hit a base", "Israel strikes Hezbollah in Lebanon", "Explosions heard across Iran"))]
other_ = [dict(told, id="m1", title="Fed officials backed a rate hike", weight=4, rule="macro", label="ריבית", effects={"banks": 1, "defense": -1}, at=scan.iso(il(1, 1)))]
fight = [dict(e, rule="geopolitics", effects={"banks": -1}) for e in fight]
assert scan.daily_thesis([st], [last], fight + other_, [], {}, il(2, 7), None, lambda: [], {}, kept)
system, facts = asked[-1]
assert facts["war"] == got and facts["price_stats"]["as_of"] == "2027-01-01" and system.count(scan.THESIS_WAR) == 1 and system.index(scan.THESIS_WAR) < system.index("- score: "), "the rule comes with it"
assert [r["headline"] for r in facts["general"]] == [other_[0]["title"]], "a bank reads of the war in its own place, without the reader's -1"
sky = [dict(fight[0], id="sky", title="המרחב האווירי של ישראל נסגר", weight=4, effects={"banks": -1, "aviation": -1}, at=scan.iso(il(2, 0)))]
both = {"banks": -1, "aviation": -1, "defense": 1}
part = scan.thesis_news(dict(st, category="defense"), [dict(e, effects=both) for e in fight] + other_, [], {"poli": st}, il(2, 7))["general"]
assert [r["headline"] for r in part] == [fight[3]["title"], fight[2]["title"], other_[0]["title"]], "two of the war, and the rest of the world beside them"
for sector, first in (("defense", False), ("aviation", True)):
    part = scan.thesis_news(dict(st, category=sector), [dict(e, effects=both) for e in fight + sky], [], {"poli": st}, il(2, 7))["general"]
    assert len(part) == 2 and (sky[0]["title"] in [r["headline"] for r in part]) is first, part
assert scan.daily_thesis([st], [last], fight + other_, [], {}, il(2, 7), None, lambda: [], {}) and "war" not in asked[-1][1] and asked[-1][0] == scan.THESIS_SYSTEM, "without one, nothing is said"
print("7 ok: the analysis knows of it")
print("ALL OK")
