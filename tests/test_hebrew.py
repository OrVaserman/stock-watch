"""Broken Hebrew words: finding them, and having them corrected without anything else changing."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import hebrew
import scan

# 1. What is broken, and what only looks it
for text in ("ארה״ב וסין האריכו את ההפוגה המסחרית בחצי שנה", "אנדוריל, פלנטיר ו-SpaceX זכו במכרז של הפנטגון", "מנכ\"ל אנתרופיק דריו אמודיי מזהיר",
             "השוק מתמחר סיכוי של 83% להעלאת ריבית", "אופנהיימר מעלה את ההמלצה לאדבנסד מיקרו דבייס", "הווארד לוטניק מגן על המדיניות",
             "ג'נסן הואנג נגד 'וינגמן' ונסד״ק", "Nvidia (NVDA)", "", None):
    assert hebrew.broken(text) == [], (text, hebrew.broken(text))
SLIPS = {"ארה״ב וסין האריכו את הפפוס המסחרי בחצי שנה": ["הפפוס"], "השפעה שלילית על ספקית השבקים": ["השבקים"],
         "אלכס קארפ מהמר עלחוזים קצרים": ["עלחוזים"], "השפעה על סנטימנט המשקיעים בסקטอร์.": ["בסקטอร์"],
         "מתקפות סייבר צריכות להיות מודפות על ידי מודלים": ["מודפות"], "קרמן הოლדינגס רווחה ב-11%": ["הოლדינגס"]}
for text, words in SLIPS.items():
    assert hebrew.broken(text) == words, (text, hebrew.broken(text))
print("1 ok: broken words are told from names, acronyms and rare words")

# 2. A correction may change the broken word and the word or two that go with it, and nothing else
was = "ארה״ב וסין האריכו את הפפוס המסחרי בחצי שנה, עד 30.6"
assert hebrew.kept_to_it(was, "ארה״ב וסין האריכו את ההפוגה המסחרית בחצי שנה, עד 30.6")
assert not hebrew.kept_to_it(was, "ארה״ב וסין האריכו את ההפוגה המסחרית בשנה, עד 31.6"), "a figure changed"
assert not hebrew.kept_to_it(was, "הארכת ההסכם בין שתי המעצמות מרגיעה את השווקים, עד 30.6"), "another sentence"
assert not hebrew.kept_to_it(was, was) and not hebrew.kept_to_it(was, "") and not hebrew.kept_to_it(was, "ארה״ב וסין האריכו את הפפואה המסחרית בחצי שנה, עד 30.6")
assert not hebrew.kept_to_it("מניית AMD בסקטרו השבבים", "מניית Nvidia בסקטור השבבים"), "an English name changed"
assert hebrew.kept_to_it("השפעה על סנטימנט המשקיעים בסקטอร์.", "השפעה על סנטימנט המשקיעים בסקטור.")
assert hebrew.kept_to_it("מאריכות את הפפסת מלחמת הסחר בזמן", "מאריכות את ההפוגה במלחמת הסחר בזמן")
# two the model corrected well on its first day and that were turned down
assert hebrew.kept_to_it("רישוי השבבים של ממשל טראמp.", "רישוי השבבים של ממשל טראמפ.")
assert hebrew.kept_to_it("מומנטום ע 인수 וצמיחה חזקה במוצרי הליבה כמו Claude Opus", "מומנטום חזק וצמיחה חזקה במוצרי הליבה כמו Claude Opus")
assert not hebrew.kept_to_it("ב-AMD ובסקטרו", "ב-AMDX ובסקטור") and not hebrew.kept_to_it("ממשל טראמp ו-AMD", "ממשל טראמפ")
assert not hebrew.kept_to_it("מניית השבקים עולה בחדות", "מניית השבבים יורדת בחדות"), "a sound word was exchanged for another"
assert not hebrew.kept_to_it("עלייה בסקטרו השבבים", "ירידה בסקטור השבבים")
assert hebrew.kept_to_it('מנכ"ל רפאל, ארה"ב, נאט"ו ודו"ח על השבקים', "מנכ״ל רפאל, ארה״ב, נאט״ו ודו״ח על השבבים"), "quote marks do not count"
print("2 ok: only the slip may change")

# 3. In a scan: at once for what may ring, otherwise when a few have gathered; nothing is asked twice
NOW = datetime(2026, 12, 24, 10, tzinfo=timezone.utc)
FIX = {"הפפוס המסחרי": "ההפוגה המסחרית", "השבקים": "השבבים", "עלחוזים": "על חוזים"}
asked = []


def proofreader(kind, system, user, max_tokens=0, models=6):
    assert system == scan.MEND_SYSTEM
    items = json.loads(user)
    asked.append(items)
    out = []
    for x in items:
        t = x["he"]
        for a, b in FIX.items():
            t = t.replace(a, b)
        out.append({"i": x["i"], "he": t})
    return {"items": out}


scan.ask_model = proofreader
scan.MEND_LIVE, scan.MEND_DAILY = True, 6
event = lambda i, he, **k: dict({"id": f"e{i}", "stockId": "amd", "title": f"English {i}", "titleHe": he, "summary": "הסבר תקין.", "at": "2026-12-24T09:00:00Z",
                                 "classifiedBy": "model"}, **k)
quiet = event(1, "השפעה על ספקית השבקים")
own = event(2, "אלכס קארפ מהמר עלחוזים", classifiedBy="filing")                       # not the model's words
source = dict(event(3, "x"), title="כותרת עם סקטות", titleHe="כותרת עם סקטות")       # an outlet's own headline is left alone
state, analysis = {}, {"amd": {"summary": "ניתוח תקין.", "bull": ["ביקוש לשבבים"], "score": 3}, "_note": "x"}
scan.CALLS.clear()
assert scan.mend([quiet, own, source], analysis, set(), state, NOW) is False and not asked, "one small slip waits for company"
ring = event(4, "ארה״ב וסין האריכו את הפפוס המסחרי", summary="דבר טברק.")            # "טברק" it does not mend
assert scan.mend([quiet, own, source, ring], analysis, {"e4"}, state, NOW) is False
assert ring["titleHe"] == "ארה״ב וסין האריכו את ההפוגה המסחרית" and quiet["titleHe"].endswith("השבבים") and "עלחוזים" in own["titleHe"] and "סקטות" in source["titleHe"]
assert [x["he"] for x in asked[0]][0].startswith("ארה״ב") and asked[0][0]["en"] == "English 4" and asked[0][0]["suspect"] == ["הפפוס"]
assert scan.CALLS["mend"] == 1 and len(scan.MENDED) == 2 and len(state["heOk"]) == 1, (scan.MENDED, state)
assert scan.mend([quiet, own, source, ring], analysis, {"e4"}, state, NOW) is False and len(asked) == 1, "what was left as it was is not asked about again"
many = [event(10 + i, f"סקטור השבקים {i}") for i in range(20)]
analysis["amd"]["bull"].append("ביקוש בסקטור השבקים")
assert scan.mend(many, analysis, set(), state, NOW) is True and analysis["amd"]["bull"][1] == "ביקוש בסקטור השבבים"
assert len(asked[1]) == scan.MEND_ITEMS and sum("השבבים" in e["titleHe"] for e in many) == scan.MEND_ITEMS - 1
scan.CALLS["mend"] = scan.MEND_DAILY - 2
assert scan.mend(many, analysis, set(), state, NOW) is False and len(asked) == 2, "the last two calls of a day are for alerts"
scan.mend(many, analysis, {many[-1]["id"]}, state, NOW)
assert len(asked) == 3 and scan.CALLS["mend"] == scan.MEND_DAILY - 1
scan.CALLS["mend"] = scan.MEND_DAILY
scan.mend(many + [event(50, "השבקים")], analysis, {"e50"}, state, NOW)
assert len(asked) == 3, "the day's limit"
print("3 ok: a slip in an alert is corrected before it goes out, the others together")

# 4. An answer that rewrote the text is not used, and no answer changes nothing
scan.CALLS.clear(); scan.MENDED.clear()
scan.ask_model = lambda *a, **k: {"items": [{"i": 0, "he": "טקסט אחר לגמרי על נושא אחר לחלוטין שאין לו קשר"}, {"i": 9, "he": "x"}, {"he": 1}]}
bad = event(60, "השפעה על ספקית השבקים")
scan.mend([bad], {}, {"e60"}, state, NOW)
assert bad["titleHe"].endswith("השבקים") and scan.MENDED[0]["dropped"] == 1
scan.ask_model = lambda *a, **k: None
bad = event(61, "השפעה על ספקית השבקים האחרת")
before = list(state["heOk"])
assert scan.mend([bad], {}, {"e61"}, state, NOW) is False and state["heOk"] == before, "without an answer it is asked again later"
print("4 ok: a rewrite is dropped")

# 4b. Switched off, it only writes down what it would do
scan.MEND_LIVE = False
scan.CALLS.clear(); scan.MENDED.clear()
scan.ask_model = proofreader
some = [event(70 + i, f"סקטור השבקים מספר {i}") for i in range(9)]
book = {}
assert scan.mend(some, {}, set(), book, NOW) is False and all("השבקים" in e["titleHe"] for e in some) and len(scan.MENDED) == 9 and len(book["heSeen"]) == 9 and "heOk" not in book
n = len(asked)
scan.mend(some, {}, set(), book, NOW)
assert len(asked) == n, "each text once"
scan.CLOCK["start"] = scan.time.monotonic() - scan.MODEL_SECONDS * 0.6
scan.mend([event(80 + i, f"עלחוזים {i}") for i in range(9)], {}, set(), book, NOW)
assert len(asked) == n, "a slow hour"
scan.CLOCK["start"] = 0
scan.MEND_LIVE = True
print("4b ok: for the record only")
for text, words in (("מניית AMD מזנקת לאחר שהסמנכ״ל ט כי השוק יגיע ל-3 טריליון", ["ט"]), ("וחתמה על ע עסקה בשווי 44.6 מיליארד דולר", ["ע"]), ("בזמן ש לקוחות בוחנים חלופות", ["ש"]),
                    ("מסחר צד ג בשווי גבוה", []), ("נתוני מסחר על אגח ד של אלביט", []), ("ב-2030 וה-AI, 300 מיליון ש' ו-5% ב' בשבט", []), ("קרטוס וAeroVironment עלו", [])):
    assert hebrew.broken(text) == words, (text, hebrew.broken(text))
assert hebrew.kept_to_it("לאחר שהסמנכ״ל ט כי השוק יגיע ל-3 טריליון", "לאחר שהסמנכ״ל טען כי השוק יגיע ל-3 טריליון") and hebrew.kept_to_it("וחתמה על ע עסקה", "וחתמה על עסקה")
assert not hebrew.broken("תחזיות אנליסטיות חיוביות בתהליך ההסמה") and hebrew.broken("ססקטור")

# 5. The summary is read over before it is sent
scan.CALLS.clear()
answers = [{"top": "חשש בסקטור השבקים", "lines": [{"stock": "AMD", "text": "ירדה"}, {"stock": "אנבידיה", "text": "מהמרים עלחוזים"}, 5]}]
scan.llm_ready = lambda: True
scan.ask_model = lambda kind, system, user, max_tokens=0, models=6: (proofreader(kind, system, user) if system == scan.MEND_SYSTEM else answers[0])
text = scan.digest([], [], NOW)
assert "חשש בסקטור השבבים" in text and "מהמרים על חוזים" in text and scan.CALLS["mend"] == 1, text
print("5 ok: the summary")
print("ALL OK")
