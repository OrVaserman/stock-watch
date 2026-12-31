"""What a company's analysis is written from: how its matters stand today.
Run: python tests/test_thesis.py"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import research  # noqa: E402
import scan  # noqa: E402

UTC = timezone.utc
now = datetime(2026, 12, 31, 16, tzinfo=UTC)
by_id = {"nvda": {"id": "nvda", "name": "NVIDIA", "nameEn": "NVIDIA", "ticker": "NVDA", "status": "traded", "category": "chips", "match": ["nvidia"]},
         "poli": {"id": "poli", "name": "בנק הפועלים", "nameEn": "Bank Hapoalim", "ticker": "POLI.TA", "status": "traded", "category": "banks",
                  "match": ["הפועלים", "hapoalim"]}}


def ev(i, sid, day, title, w, rule="management", **k):
    return dict({"id": i, "stockId": sid, "at": day + "T09:00:00Z", "title": title, "weight": w, "dir": -1, "rule": rule, "kind": "fact",
                 "subject": 2, "label": "", "quality": 0.9, "source": "Reuters", "classifiedBy": "model"}, **k)


# ---- 1. the end of a matter is told in fewer and lighter headlines than its outbreak, and must reach the analysis
loud = [ev(f"L{i}", "nvda", f"2026-12-{10 + i:02d}", t, 4, rule) for i, (t, rule) in enumerate([
    ("Senate summons directors over licences", "legal"), ("Broker cuts its estimates sharply", "analyst"), ("Two states open probes into sales", "legal"),
    ("Cloud customers pay more slowly", "earnings"), ("Beijing weighs a ban on imports", "geopolitics"), ("Buyback plan reaches a record", "dilution"),
    ("Samsung to build dedicated lines", "contract"), ("Court hears the first shareholder suit", "legal"), ("Minister defends permits", "macro"),
    ("Agency lowers the credit rating", "legal"), ("Union drive at the Texas plant", "management"), ("Largest customer doubles its order", "contract"),
    ("House votes on curbs", "geopolitics"), ("New chip unveiled in Las Vegas", "product"), ("Partner sells its whole stake", "deal"),
    ("Fund manager calls it a bubble", "analyst"), ("Rival wins a government order", "contract"), ("Prosecutors seek the board's papers", "legal")])]
earlier = [ev("out", "nvda", "2026-11-12", "Jensen Huang steps down as Nvidia chief", 5), ev("back", "nvda", "2026-11-24", "Huang returns as Nvidia CEO after Trump intervention in abrupt board reversal", 3, dir=1),
           ev("again", "nvda", "2026-12-22", "Huang says he’s ‘100 percent’ back as Nvidia CEO", 2, dir=1),
           ev("old", "nvda", "2026-12-30", "After Jensen Huang's Resignation, the banquet becomes a thing of the past", 2, past="2026-12-09")]
n = scan.thesis_news(by_id["nvda"], loud + earlier[2:], earlier[:2], by_id, now)
heads = lambda part: [r["headline"] for r in n[part]]
assert heads("turns") == [earlier[2]["title"], earlier[1]["title"]], heads("turns")
assert earlier[0]["title"] in heads("own_earlier") and earlier[1]["title"] in heads("own_earlier"), "both ends of it, with their dates"
assert not any("banquet" in h for part in n for h in heads(part)), "an old story under a new date would tell of a second resignation"
strike = [ev("s1", "poli", "2026-12-25", "ועד עובדי בנק הפועלים מאיים להשבית את הבנק ללא הגבלת זמן", 3), ev("s2", "poli", "2026-12-27", "מנכ\"ל בנק הפועלים הבטיח שלא יפטר עובדים - ואיום השביתה הוסר", 2, "statement"),
          ev("s3", "poli", "2026-12-27", "דעה: איום השביתה הוסר, אבל המשבר לא", 3, kind="opinion"), ev("s4", "poli", "2026-12-28", "בנק לאומי השלים מכירת סניפים, הפועלים בוחן", 2, "deal", subject=1)]
n = scan.thesis_news(by_id["poli"], strike, [], by_id, now)
assert heads("turns") == [strike[1]["title"]], "not a view, nor another company's deal"
# lately and before, each has its room: a company with an ending a day still shows how the matters of the autumn ended
many = [ev(f"r{i}", "nvda", f"2026-12-{18 + i}", f"Nvidia completes {w}", 2, "contract") for i, w in enumerate(
    ("alpha", "bravo", "carbon", "delta", "echo", "foxtrot", "gamma", "hotel", "india", "juliet", "kilo", "lima"))]
n = scan.thesis_news(by_id["nvda"], many, [earlier[1]], by_id, now)
assert len(n["turns"]) == scan.THESIS_TURNS[0] + 1 and heads("turns")[-1] == earlier[1]["title"] and heads("turns")[0].endswith("lima"), heads("turns")
print("1 ok: how a matter ended reaches the analysis")

# ---- 2. one kind of news does not take the whole list
law = [ev(f"g{i}", "nvda", "2026-12-20", f"{w} licence for {w}land", 4, "geopolitics") for i, w in enumerate(
    ("amber", "birch", "cedar", "daisy", "elder", "fern", "grape", "hazel", "iris", "jade", "karma", "lotus"))]
quiet = [ev("q1", "nvda", "2026-12-21", "Orders for next year are sold out", 2, "contract")]
n = scan.thesis_news(by_id["nvda"], law + quiet, [], by_id, now)
assert len(n["own_recent"]) == scan.THESIS_KIND + 1 and quiet[0]["title"] in heads("own_recent"), heads("own_recent")
print("2 ok: room for every kind of news")

# ---- 3. an analysis found to say what was no longer so is written again the same day, the others the next morning
asked = []
scan.ask_model = lambda models, system, user, **k: asked.append((system, json.loads(user))) or {
    "now": ["הואנג חזר לתפקיד (24.11)"], "score": 10, "summary": "ניתוח.", "bull": ["א"], "bear": [], "watch": []}
scan.llm_ready = lambda: True
written = lambda hours, v: {"summary": "ישן", "updatedAt": scan.iso(now - timedelta(hours=hours)), "source": "model", "v": v}
two = [by_id["nvda"], dict(by_id["nvda"], id="amd", name="AMD", nameEn="Advanced Micro Devices", ticker="AMD")]
a = {"nvda": written(9, scan.THESIS_V - 1), "amd": written(9, scan.THESIS_V - 1)}
assert scan.daily_thesis(two, [], loud + earlier[2:], [], a, now, None, lambda: earlier[:2], {}) and len(asked) == 1
assert a["nvda"]["v"] == scan.THESIS_V and a["nvda"]["now"] == ["הואנג חזר לתפקיד (24.11)"] and a["amd"]["summary"] == "ישן"
told = asked[0][1]
assert [r["date"] for r in told["turns"]] == ["2026-12-22 11:00", "2026-11-24 11:00"[:10]], "the hour in Israel for what is new, the day for the rest"
assert "The newest" not in asked[0][0] and "settles its matter until a later headline reports a new step" in asked[0][0]
assert not scan.daily_thesis(two, [], loud, [], a, now, None, lambda: [], {}) and len(asked) == 1, "once a day"
assert scan.daily_thesis(two, [], loud, [], a, now + timedelta(days=1), None, lambda: [], {}) and len(asked) == 3, "and each the next day"
scan.ask_model = lambda *x, **k: {"now": "הכול בסדר", "score": 1, "summary": "ניתוח."}
a = {}
assert scan.daily_thesis(two[:1], [], loud, [], a, now, None, lambda: [], {}) and a["nvda"]["now"] == [], "an answer of another shape does no harm"
print("3 ok: written again by the new rules")

# ---- 4. the archive learns that a story was an old one, and unlearns it
arch = {}
first = ev("x", "nvda", "2026-12-30", "After Jensen Huang's Resignation, the banquet becomes a thing of the past", 5)
assert research.archive_events(arch, [first]) == 1 and arch["events"][0]["weight"] == 5 and "past" not in arch["events"][0]
marked = dict(first, past="2026-12-09", weight=2, kind="recap")
assert research.archive_events(arch, [marked]) == 1 and arch["events"][0]["weight"] == 2 and arch["events"][0]["past"] == "2026-12-09"
assert research.archive_events(arch, [marked]) == 0, "said once"
assert research.archive_events(arch, [first]) == 1 and arch["events"][0]["weight"] == 5 and "past" not in arch["events"][0] and arch["events"][0]["kind"] == "fact"
print("4 ok: the archive knows an old story")
print("ALL OK")
