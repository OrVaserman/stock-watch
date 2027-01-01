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

# 3. A call: the faults of each headline, the corrected one, and the choice between the two, blind.
asked, ANSWERS = [], {}


def ask(system, items, room):
    asked.append((system, items))
    got = ANSWERS.get(system)
    return got(items) if callable(got) else got


items = [{"id": "a", "company": "general news", "en": "China vows countermeasures", "he": "סין מאיצה תגובות נגד"},
         {"id": "b", "company": "Nvidia", "en": "Nvidia shares jump", "he": "מניות אנבידיה קופצות"},
         {"id": "c", "company": "Nvidia", "en": "Nvidia shares slip 2%", "he": "מניות אנבידיה צונחות ב-2%"}]
fault = lambda w, r: {"wrong": w, "because": "x", "right": r}
ANSWERS[proof.HEADLINE_SYSTEM] = {"items": [{"i": 0, "back": "China speeds up", "faults": [fault("מאיצה תגובות נגד", "מבטיחה צעדי נגד")]}, {"i": 1, "back": "same", "faults": []},
                                            {"i": 2, "faults": [fault("צונחות", "יורדות"), fault("ב-2%", "ב-3%")]}, {"i": 2, "faults": []}, {"i": 9}, "?", {"i": None}]}
new_is = lambda x, want: next(k for k in "ab" if x[k] == want)
ANSWERS[proof.PICK_SYSTEM] = lambda q: {"items": [{"i": x["i"], "best": new_is(x, "סין מבטיחה צעדי נגד")} if x["i"] == 0 else {"i": x["i"], "best": ""} for x in q]}
rows = proof.headlines(items, ask)
assert [(r["id"], r.get("he"), r.get("pick")) for r in rows] == [("a", "סין מבטיחה צעדי נגד", 1), ("b", None, None), ("c", None, None)], rows
assert len(asked) == 2 and len(asked[1][1]) == 1 and set(asked[1][1][0]) == {"i", "company", "en", "a", "b"}, "only what was corrected is shown again; the corrected -3% is a figure nobody gave"
ANSWERS[proof.PICK_SYSTEM] = lambda q: {"items": [{"i": x["i"], "best": new_is(x, "סין מאיצה תגובות נגד")} for x in q]}
assert proof.headlines(items, ask)[0]["pick"] == 0, "the old one was chosen"
ANSWERS[proof.PICK_SYSTEM] = None
assert "pick" not in proof.headlines(items, ask)[0], "no answer is no choice"
assert "he" not in proof.headlines(items, ask, lambda eid, new: eid != "a")[0], "the caller's own test"
order = {proof.headlines([dict(items[0], id=f"n{i}")], ask) and asked[-1][1][0]["a"] for i in range(12)}
assert len(order) == 2, "which comes first is not always the same"
ANSWERS[proof.HEADLINE_SYSTEM] = None
n = len(asked)
assert proof.headlines(items, ask) is None and proof.headlines([], ask) == [] and len(asked) == n + 1
print("3 ok: a headline against its English")

# 4. The slips of an analysis: each mended where it stands, or written down as one that could not be.
ANSWERS[proof.TEXT_SYSTEM] = {"slips": [{"i": 0, "wrong": "נהנת", "right": "נהנית"}, {"i": 0, "wrong": "שלו", "right": "שלה"}, {"i": 1, "wrong": "5%", "right": "6%"}, {"i": 7, "wrong": "א", "right": "ב"}]}
rows, new = proof.texts(["החברה נהנת מהביקוש לשירותי הענן שלו", "עלייה של 5% במכירות"], ask)
assert new == ["החברה נהנית מהביקוש לשירותי הענן שלה", "עלייה של 5% במכירות"] and [r["ok"] for r in rows] == [1, 1, 0], (rows, new)
ANSWERS[proof.TEXT_SYSTEM] = {"slips": "none"}
assert proof.texts(["משפט"], ask) is None
ANSWERS[proof.TEXT_SYSTEM] = {"slips": []}
assert proof.texts(["משפט"], ask) == ([], ["משפט"])
print("4 ok: an analysis")

# 5. In a scan: what rang is checked within its share of the day; the trial comes once, in parts, outside the day's calls.
nv = {"nvda": {"id": "nvda", "name": "אנבידיה", "nameEn": "Nvidia", "match": ["nvidia"]}}
head = lambda i, title, he, w=3, **k: dict({"id": i, "stockId": "nvda", "title": title, "titleHe": he, "at": scan.iso(AT), "source": "X", "weight": w, "classifiedBy": "model"}, **k)
calls = []


def model(kind, system, user, max_tokens=0, **k):
    q = json.loads(user)
    calls.append((system, q))
    if ANSWERS.get("silent"):
        return None
    scan.BUDGET["used"] += 1
    scan.LLM["ok"] = "now"
    if system == proof.TEXT_SYSTEM:
        return {"slips": [{"i": x["i"], "wrong": "מטרטרת", "right": "מפחיתה"} for x in q if "מטרטרת" in x["he"]]}
    return {"items": [{"i": x["i"], "back": "b", "faults": [], "best": ""} for x in q]}


scan.ask_model, scan.OUTAGE["on"], scan.CLOCK["start"] = model, False, 0.0
quiet = [head(f"q{i}", f"Nvidia opens lab number {i}", f"אנבידיה פותחת מעבדה מספר {i}") for i in range(20)]
loud = [head(f"r{i}", f"Nvidia closes lab number {i}", f"אנבידיה סוגרת מעבדה מספר {i}", 4) for i in range(5)]
rest = [head("light", "Nvidia fan art", "ציורים של אנבידיה", 1), head("he", "אנבידיה זכתה בחוזה", "אנבידיה זכתה בחוזה"), head("rules", "Nvidia wins deal", "אנבידיה זוכה בעסקה", 4, classifiedBy="rules")]
log = [{"s": "nvda", "t": e["title"], "at": scan.iso(AT)} for e in loud] + [{"s": "nvda", "t": "gone from the site", "at": scan.iso(AT)}]
scan.PROOF_TEST = (10, 80)
texts = {sid: {"summary": "הסרת האיום מטרטרת את החשש", "bull": ["צמיחה במכירות"], "bear": [], "watch": ["הדוח הבא"]} for sid in ("a", "b", "c", "d")}
state = {"proofs": [{"id": "old"}], "proofTest": []}
scan.BUDGET["used"], scan.LLM["ok"] = 7, "before"
scan.CALLS.clear()
scan.proof_step(state, [loud[0]], quiet + loud + rest, log, nv, texts, AT)
assert scan.CALLS["proof"] == 1 and scan.BUDGET["used"] == 8 and scan.LLM["ok"] == "now", (scan.CALLS, scan.BUDGET, scan.LLM)
kinds = [r.get("test") for r in state["proofs"]]
assert kinds == [None] + ["A"] * 10 + ["B"] * 4 and not state["proofTest"], (kinds, "the record of the other rules is gone; what rang now is not asked about twice")
assert [r["id"] for r in state["proofs"] if r.get("test") == "B"] == ["r4", "r3", "r2", "r1"] and not {"light", "he", "rules"} & {r["id"] for r in state["proofs"]}
assert [(r["s"], r["f"], r["ok"]) for r in state["slips"]] == [(s, "summary.0", 1) for s in "abc"] and state["slipTest"] == ["d"], state["slips"]
assert texts["a"]["summary"] == "הסרת האיום מטרטרת את החשש", "a record: the analysis itself is left alone"
n = len(calls)
scan.proof_step(state, [], quiet + loud, log, nv, texts, AT)
assert len(calls) == n + 1 and state["slipTest"] == [] and len(state["slips"]) == 4, "the last analysis"
scan.proof_step(state, [], quiet + loud, log, nv, texts, AT)
assert len(calls) == n + 1, "once"
scan.CALLS["proof"] = scan.PROOF_DAILY
scan.proof_step(state, [loud[1]], quiet + loud, log, nv, texts, AT)
assert len(calls) == n + 1, "its share of the day is used up"
ANSWERS["silent"] = 1
fresh = {}
scan.CALLS.clear()
scan.proof_step(fresh, [], quiet + loud, log, nv, texts, AT)
assert len(fresh["proofTest"]) == 15 and fresh["slipTest"] == ["a", "b", "c", "d"] and fresh["proofs"] == fresh["slips"] == [], "no answer: the same ones next time"
print("5 ok: in a scan, for the record")
