"""Slips of writing in the analyses: which corrections can take the place of wrong words, and what is written down.
Run: python tests/test_proof.py"""
import json
import os
import sys
from datetime import datetime, timezone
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

# 2. A correction leaves the figures and the Latin names as they are, and brings no word that does not exist.
assert proof.text_fits("הבנק נסחר שווי שוק של 99.55 מיליארד", "הבנק נסחר בשווי שוק של 99.55 מיליארד")
assert not proof.text_fits("עלייה של 5% במכירות", "עלייה של 6% במכירות") and not proof.text_fits("החוזה עם SpaceX", "החוזה עם ספייס אקס")
assert not proof.text_fits("צבר הזמנות", "צבר שצקמנטיות")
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

# 5. In a scan: the analyses, three at a time until each was read over once; a record alone until it is switched on.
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
    raise AssertionError(system[:60])


scan.ask_model, scan.OUTAGE["on"], scan.CLOCK["start"] = model, False, 0.0
a_text = lambda **k: dict({"source": "model", "summary": "החברה נהנת מביקוש", "bull": ["צמיחה במכירות", "היא נהנת מכך"], "bear": [], "watch": ["הדוח הבא"]}, **k)
book, an = {}, {sid: a_text() for sid in "abcd"}
an["claude"] = a_text(source="claude")
scan.CALLS.clear()
assert scan.proof_theses(book, an, AT) is True and an["a"] == dict(a_text(), read=scan.SLIPS_V), "a record: the text is left alone"
assert scan.CALLS == {"slips": 2} and len(book["slips"]) == 6 and "read" not in an["d"], (scan.CALLS, book)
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
print("5 ok: the analyses in a scan")
