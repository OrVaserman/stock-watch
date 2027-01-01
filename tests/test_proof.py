"""The check of the Hebrew the owner reads: which corrections can take the place of wrong words, and what is written down.
Run: python tests/test_proof.py"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["GEMINI_API_KEY"] = "test-key"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import proof  # noqa: E402
import scan  # noqa: E402

UTC = timezone.utc
AT = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)

# 1. Words are replaced only where they stand, whole and once.
T = 'עובד אנבידיה "השתלם" כדי לאפשר הברחת שבבים בשווי 2.5 מיליארד דולר לסין'
assert proof.swap(T, "השתלם", "קיבל שוחד") == T.replace("השתלם", "קיבל שוחד")
assert proof.swap(T, '"השתלם"', "קיבל שוחד") == T.replace('"השתלם"', "קיבל שוחד")
assert proof.swap("סין מאיצה תגובות נגד אם החוק ייושם.", "מאיצה תגובות נגד", "מבטיחה צעדי נגד") == "סין מבטיחה צעדי נגד אם החוק ייושם."
assert proof.swap("וחתמה על ע עסקה בשווי 44.6 מיליארד", "ע עסקה", "עסקה") == "וחתמה על עסקה בשווי 44.6 מיליארד"
assert proof.swap("מנכ״ל החברה התפטר", 'מנכ"ל', "יו״ר") == "יו״ר החברה התפטר", "the two kinds of quotation marks are one"
assert proof.swap("שואפת ל-80 אחוז מהכנסות מרכזי הנתונים", "80 אחוז מהכנסות מרכזי הנתונים", "80 אחוז מההכנסות ממרכזי נתונים") == "שואפת ל-80 אחוז מההכנסות ממרכזי נתונים"
assert proof.swap("זכייה במכרזים יוקרתים מול מתחרות", "מכרזים יוקרתים", "מכרזים יוקרתיים", most=1) == "זכייה במכרזים יוקרתיים מול מתחרות", "the word that differs is enough"
assert proof.swap("חוזים יוקרתים ומכרזים יוקרתים", "מכרזים יוקרתים", "מכרזים יוקרתיים") == "", "which of the two?"
for text, wrong, right, why in (
        (T, "שבב", "שבבים", "a part of a word"), (T, "שבבי", "שבבים", "not there"), ("ארה״ב תוקפת", "ארה", "איראן", "a part of an acronym"),
        ("סין וסין", "יפן", "סין", "not there"), ("סין נגד סין", "סין", "הודו", "twice"), (T, "השתלם", "", "nothing in its place"),
        ('מנכ"ל התפטר', "מנכ״ל", 'מנכ"ל', "the same but for the marks"), ("חברת אל-על רוכשת", "על", "אל", "half of a name with a hyphen"),
        ("א ב ג ד ה ו ז", "א ב ג ד ה ו", "ח", "too many words"), ("סין תוקפת", "סין", "ממשלת סין העממית הגדולה והחזקה", "much longer than what it replaces")):
    assert proof.swap(text, wrong, right) == "", why
print("1 ok: whole words, once")

# 2. What may stand in a headline, and in an analysis.
EN, HE = "Critical Metals jumps 20% as chip law sparks fears", "מניות המתכות הקריטיות מזנקות ב-20%"
assert proof.headline_fits(EN, HE, "מניית Critical Metals מזנקת ב-20%")
for new, why in (("מניית Critical Metals מזנקת ב-25%", "another figure"), ("מניית Intel מזנקת ב-20%", "a name the headline does not have"), ("Critical Metals jumps 20%", "not Hebrew"),
                 ("מניות המתכות הקריטיות מזנקות ב-20% שצקמנטיות", "a word that does not exist"), ("סין", "no headline")):
    assert not proof.headline_fits(EN, HE, new), why
assert proof.headline_fits("Palantir revenue jumps 95.9%", "זינוק של תשעים וחמישה אחוזים", "זינוק של 95.9%"), "a figure of the English"
assert proof.text_fits("הבנק נסחר שווי שוק של 99.55 מיליארד", "הבנק נסחר בשווי שוק של 99.55 מיליארד")
assert not proof.text_fits("עלייה של 5% במכירות", "עלייה של 6% במכירות") and not proof.text_fits("החוזה עם SpaceX", "החוזה עם ספייס אקס")
print("2 ok: what fits")

# 3. A correction of writing looks like the word it replaces.
for wrong, right in (("מכרזים יוקרתים", "מכרזים יוקרתיים"), ("בוקשת", "המבוקשת"), ("הזמני", "ההזמנות"), ("אבטחיים", "ביטחוניים"), ('באר"ב', "בארה״ב"), ("לקיפא", "לקיפאון")):
    assert proof.like(wrong, right), (wrong, right)
for wrong, right in (("להגבלת", "לעידוד"), ("עלייה", "ירידה"), ("גבוה", "נמוך"), ("חיובית", "שלילית"), ("לאחר", "לפני")):
    assert not proof.like(wrong, right), (wrong, right)
print("3 ok: the same word, written right")

# 4. An analysis: each slip is named, put in where that is sure, and shown beside what was there without telling which is which.
asked, ANSWERS = [], {}


def ask(system, items, room):
    asked.append((system, items))
    got = ANSWERS.get(system)
    return got(items) if callable(got) else got


def choose(*good):
    """The model that knows these words to be right: it chooses the version that has one of them."""
    return lambda q: {"items": [{"i": x["i"], "best": next((k for k in "ab" if any(g in x[k] for g in good) and not all(g in x["ab"[k == "a"]] for g in good if g in x[k])), "")} for x in q]}


L = ["החברה נהנת מהביקוש לשירותי הענן שלו, וצבר ההזמנות שלה צומח", "עלייה של 5% במכירות", "השלמת הרכישה וההסכם צפויים להגדיל את התזרים"]
slip = lambda i, w, r: {"i": i, "wrong": w, "right": r}
ANSWERS[proof.TEXT_SYSTEM] = {"slips": [slip(0, "נהנת", "נהנית"), slip(0, "שלו", "שלה"), slip(1, "עלייה", "ירידה"), slip(1, "5%", "6%"), slip(2, "צפויים", "צפויה"), slip(7, "א", "ב"), "?", {"i": None}]}
ANSWERS[proof.WORD_SYSTEM] = choose("נהנית", "הענן שלה", "צפויים")
rows, new = proof.texts(L, ask)
assert new == ["החברה נהנית מהביקוש לשירותי הענן שלה, וצבר ההזמנות שלה צומח", L[1], L[2]], new
assert [(r["ok"], r.get("pick")) for r in rows] == [(1, 1), (1, 1), (0, None), (0, None), (1, 0)], rows      # another word, another figure; a right word it preferred to keep
assert len(asked) == 2 and len(asked[1][1]) == 3 and set(asked[1][1][0]) == {"i", "a", "b"}, asked[1]
ANSWERS[proof.WORD_SYSTEM] = None
assert proof.texts(L, ask)[1] == L, "no choice: nothing is changed"
ANSWERS[proof.TEXT_SYSTEM] = {"slips": "none"}
assert proof.texts(["משפט"], ask) is None
ANSWERS[proof.TEXT_SYSTEM] = {"slips": []}
n = len(asked)
assert proof.texts(["משפט"], ask) == ([], ["משפט"]) and proof.texts([], ask) == ([], []) and len(asked) == n + 1
print("4 ok: an analysis")

# 5. A second translation: it passes the checks, and is chosen blind over the first or not.
items = [{"id": "a", "company": "general news", "en": "China vows countermeasures", "he": "סין מאיצה תגובות נגד"},
         {"id": "b", "company": "Nvidia", "en": "Nvidia shares jump", "he": "מניות אנבידיה קופצות"},
         {"id": "c", "company": "Nvidia", "en": "Nvidia shares slip 2%", "he": "מניות אנבידיה צונחות ב-2%"}]
ANSWERS[proof.TRANSLATE_SYSTEM] = {"items": [{"i": 0, "he": "סין מבטיחה צעדי נגד"}, {"i": 1, "he": "מניות אנבידיה קופצות"}, {"i": 2, "he": "מניות אנבידיה יורדות ב-3%"}, {"i": 2, "he": "פעמיים"}, {"i": 9}, "?"]}
ANSWERS[proof.PICK_SYSTEM] = choose("מבטיחה")
asked.clear()
rows = proof.translations(items, ask)
assert [(r["id"], r["fits"], r.get("pick")) for r in rows] == [("a", 1, 1), ("b", 1, None), ("c", 0, None)], rows
assert set(asked[0][1][0]) == {"i", "company", "en"} and len(asked[1][1]) == 1 and set(asked[1][1][0]) == {"i", "company", "en", "a", "b"}, "the first translation is not shown to the second translator"
assert proof.translations(items, ask, lambda eid, new: eid != "a")[0]["fits"] == 0, "the caller's own test"
order = {proof.translations([dict(items[0], id=f"n{i}")], ask) and asked[-1][1][0]["a"] for i in range(12)}
assert len(order) == 2, "which comes first is not always the same"
ANSWERS[proof.TRANSLATE_SYSTEM] = None
n = len(asked)
assert proof.translations(items, ask) is None and proof.translations([], ask) == [] and len(asked) == n + 1
print("5 ok: a second translation")

# 6. In a scan: the analyses, three at a time until each was read over once; a record alone until it is switched on.
calls = []


def model(kind, system, user, max_tokens=0, **k):
    q = json.loads(user)
    calls.append((system, q))
    if ANSWERS.get("silent"):
        return None
    scan.BUDGET["used"] += 1
    scan.LLM["ok"] = "now"
    if system == proof.TEXT_SYSTEM:
        return {"slips": [{"i": x["i"], "wrong": "נהנת", "right": "נהנית"} for x in q if "נהנת" in x["he"]]}
    if system == proof.WORD_SYSTEM:
        return choose("נהנית")(q)
    return {"items": [{"i": x["i"], "he": f"אנבידיה פתחה מעבדה מספר {x['en'].split()[-1]}", "best": "a"} for x in q]}


scan.ask_model, scan.OUTAGE["on"], scan.CLOCK["start"] = model, False, 0.0
a_text = lambda **k: dict({"source": "model", "summary": "החברה נהנת מביקוש", "bull": ["צמיחה במכירות", "היא נהנת מכך"], "bear": [], "watch": ["הדוח הבא"]}, **k)
book, an = {"proofV": 2, "proofs": [{"id": "old"}], "slipTest": ["x"]}, {sid: a_text() for sid in "abcd"}
an["claude"] = a_text(source="claude")
scan.CALLS.clear()
assert scan.proof_theses(book, an, AT) is True and an["a"] == dict(a_text(), read=scan.PROOF_V), "a record: the text is left alone"
assert scan.CALLS == {"slips": 2} and len(book["slips"]) == 6 and book["proofs"] == [] and "slipTest" not in book and "read" not in an["d"], (scan.CALLS, book)
assert {k: book["slips"][1][k] for k in ("s", "f", "ok", "pick")} == {"s": "a", "f": "bull.1", "ok": 1, "pick": 1}, book["slips"][1]
scan.SLIPS_LIVE = True
assert scan.proof_theses(book, an, AT) is True and an["d"]["summary"] == "החברה נהנית מביקוש" and an["d"]["bull"] == ["צמיחה במכירות", "היא נהנית מכך"]
assert scan.proof_theses(book, an, AT) is False and an["claude"] == a_text(source="claude"), "nothing is left to read"
an["b"] = a_text()
scan.CALLS["slips"] = scan.SLIPS_DAILY
assert scan.proof_theses(book, an, AT) is False, "its share of the day is used up"
scan.CALLS["slips"], ANSWERS["silent"] = 0, 1
assert scan.proof_theses(book, an, AT) is False and "read" not in an["b"], "no answer: again with the next scan"
scan.SLIPS_LIVE = False
ANSWERS.pop("silent")
print("6 ok: the analyses in a scan")

# 7. The trial of a second translation: once, in parts, outside the day's calls, on headlines that never rang.
nv = {"nvda": {"id": "nvda", "name": "אנבידיה", "nameEn": "Nvidia", "match": ["nvidia"]}}
head = lambda i, title, he, w=3, **k: dict({"id": i, "stockId": "nvda", "title": title, "titleHe": he, "at": scan.iso(AT), "source": "X", "weight": w, "classifiedBy": "model"}, **k)
quiet = [head(f"q{i}", f"Nvidia opens lab number {i}", f"אנבידיה פותחת מעבדה מספר {i}") for i in range(30)]
rest = [head("rang", "Nvidia closes lab", "אנבידיה סוגרת מעבדה", 4), head("light", "Nvidia fan art", "ציורים של אנבידיה", 1), head("he", "אנבידיה זכתה בחוזה", "אנבידיה זכתה בחוזה"),
        head("rules", "Nvidia wins deal", "אנבידיה זוכה בעסקה", 4, classifiedBy="rules")]
log = [{"s": "nvda", "t": "Nvidia closes lab", "at": scan.iso(AT)}]
scan.PROOF_TEST, state = 20, {}
scan.BUDGET["used"], scan.LLM["ok"] = 7, "before"
scan.CALLS.clear()
scan.proof_trial(state, quiet + rest, log, nv, AT)
assert len(state["proofs"]) == 16 and len(state["proofTest"]) == 4 and scan.BUDGET["used"] == 7 and scan.LLM["ok"] == "before" and scan.CALLS == {}, (state, scan.CALLS)
assert all(r["fits"] and r["id"].startswith("q") and r["new"].startswith("אנבידיה פתחה") for r in state["proofs"])
scan.proof_trial(state, quiet + rest, log, nv, AT)
n = len(calls)
scan.proof_trial(state, quiet + rest, log, nv, AT)
assert len(calls) == n and len({r["id"] for r in state["proofs"]}) == 20 and state["proofTest"] == [], "once"
ANSWERS["silent"], other = 1, {}
scan.proof_trial(other, quiet, log, nv, AT)
assert len(other["proofTest"]) == 20 and other["proofs"] == [], "no answer: the same ones next time"
print("7 ok: the trial")
