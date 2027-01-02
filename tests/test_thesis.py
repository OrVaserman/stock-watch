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
scan.THESIS_REDO = {"nvda"}      # whoever is on the list today
written = lambda hours, v: {"summary": "ישן", "updatedAt": scan.iso(now - timedelta(hours=hours)), "source": "model", "v": v}
two = [by_id["nvda"], dict(by_id["nvda"], id="amd", name="AMD", nameEn="Advanced Micro Devices", ticker="AMD")]
a = {"nvda": written(9, scan.THESIS_V - 1), "amd": written(9, scan.THESIS_V - 1)}
assert scan.daily_thesis(two, [], loud + earlier[2:], [], a, now, None, lambda: earlier[:2], {}) and len(asked) == 1
assert a["nvda"]["v"] == scan.THESIS_V and a["nvda"]["now"] == ["הואנג חזר לתפקיד (24.11)"] and a["amd"]["summary"] == "ישן"
told = asked[0][1]
assert [r["date"] for r in told["turns"]] == ["2026-12-22 11:00", "2026-11-24 11:00"[:10]], "the hour in Israel for what is new, the day for the rest"
assert "settles its matter until a later headline reports a new step" in asked[0][0]
assert all("{glossary}" not in x and "Jensen Huang = ג'נסן הואנג" in x for x in (scan.THESIS_SYSTEM, scan.CLASSIFY_SYSTEM)), "names are written one way everywhere"
assert "{terms}" not in scan.CLASSIFY_SYSTEM and "Michael Burry = מייקל ברי" in scan.CLASSIFY_SYSTEM
assert not scan.daily_thesis(two, [], loud, [], a, now, None, lambda: [], {}) and len(asked) == 1, "once a day"
assert scan.daily_thesis(two, [], loud, [], a, now + timedelta(days=1), None, lambda: [], {}) and len(asked) == 3, "and each the next day"
scan.ask_model = lambda *x, **k: {"now": "הכול בסדר", "score": 1, "summary": "ניתוח."}
a = {}
assert scan.daily_thesis(two[:1], [], loud, [], a, now, None, lambda: [], {}) and a["nvda"]["now"] == [], "an answer of another shape does no harm"
# a point that holds no Hebrew is a headline copied, and is left out; known slips are put right in what is kept as well
scan.ask_model = lambda *x, **k: {"score": 1, "summary": "שני מקקים אינם מעידים על הכלל.", "bull": ["Kratos completes SRR for US Space Force", "קאתי ווד קנתה מניות"], "bear": [], "watch": []}
a = {}
assert scan.daily_thesis(two[:1], [], loud, [], a, now, None, lambda: [], {}) and a["nvda"]["bull"] == ["קתי ווד קנתה מניות"] and a["nvda"]["summary"].startswith("שני מקרים"), a
assert scan.clean_he("חברת אלביט מערכות או ליתר דיוק חברת הרחפנים Xtend נסחרת לפי שווי נמוך.") == "חברת הרחפנים Xtend נסחרת לפי שווי נמוך."
assert scan.clean_he("הרווח ירד. הוא קטן, או ליתר דיוק נמחק.") == "הרווח ירד. הוא קטן, או ליתר דיוק נמחק."
kept = {"x": {"source": "model", "summary": "שני מקקים אינם מעידים.", "bull": ["מייקל בורי מכר"], "watch": None}, "y": {"source": "claude", "summary": "מקקים"}, "z": None}
assert scan.tidy_theses(kept) and kept["x"]["summary"] == "שני מקרים אינם מעידים." and kept["x"]["bull"] == ["מייקל ברי מכר"] and kept["y"]["summary"] == "מקקים" and not scan.tidy_theses(kept)
print("3 ok: written again by the new rules")

# ---- 4. the archive learns that a story was an old one, and unlearns it
arch = {}
first = ev("x", "nvda", "2026-12-30", "After Jensen Huang's Resignation, the banquet becomes a thing of the past", 5)
assert research.archive_events(arch, [first]) == 1 and arch["events"][0]["weight"] == 5 and "past" not in arch["events"][0]
marked = dict(first, past="2026-12-09", weight=2, kind="recap")
assert research.archive_events(arch, [marked]) == 1 and arch["events"][0]["weight"] == 2 and arch["events"][0]["past"] == "2026-12-09"
assert research.archive_events(arch, [marked]) == 0, "said once"
assert research.archive_events(arch, [first]) == 1 and arch["events"][0]["weight"] == 5 and "past" not in arch["events"][0] and arch["events"][0]["kind"] == "fact"
# what the live list has forgotten is marked in the archive itself, once
long_gone = [{"id": "x", "stockId": "nvda", "rule": "management", "weight": 5, "kind": "fact", "title": "Huang resigns"}, {"id": "y", "stockId": "nvda", "rule": "deal", "weight": 5, "kind": "fact"},
             {"id": "z", "stockId": "nvda", "rule": "management", "weight": 2, "kind": "fact"}]
seen_ = []
assert research.mark_old({"events": long_gone}, lambda e: seen_.append(e["id"]) or "2026-11-12") == 1 and seen_ == ["x"]
assert (long_gone[0]["past"], long_gone[0]["weight"], long_gone[0]["kind"]) == ("2026-11-12", 2, "recap") and long_gone[1]["weight"] == 5
assert research.mark_old({"events": long_gone}, lambda e: "2026-11-12") == 0 and research.mark_old({"events": [dict(long_gone[1], rule="ipo")]}, lambda e: "") == 0
print("4 ok: the archive knows an old story")
# ---- 5. the last published quarter, from Yahoo's facts
info = {"mostRecentQuarter": int(datetime(2026, 10, 25, tzinfo=UTC).timestamp()), "revenueGrowth": 1.031, "earningsQuarterlyGrowth": 1.2,
        "profitMargins": 0.557, "totalRevenue": 350e9, "netIncomeToCommon": 195e9, "totalCash": 60e9, "totalDebt": 11e9, "financialCurrency": "USD", "currency": "USD", "marketCap": 3.2e12, "industry": "Semiconductors"}
r = scan.last_report(info, now)
assert r == {"rev": 103.1, "eps": 120.0, "net": 55.7, "cash": 60e9, "debt": 11e9, "q": "2026-10-25"}, r
assert scan.last_report(dict(info, mostRecentQuarter=int(datetime(2026, 3, 31, tzinfo=UTC).timestamp())), now) == {}, "nine months old: not the last quarter"
ended = lambda *d: scan.last_report(dict(info, mostRecentQuarter=int(datetime(*d, tzinfo=UTC).timestamp())), now)
assert ended(2026, 6, 30) == {} and ended(2026, 9, 30)["q"] == "2026-09-30", "September's results are out by the end of November"
on = lambda q, day, year_end=None: bool(scan.last_report(dict(info, mostRecentQuarter=int(datetime(*q, tzinfo=UTC).timestamp()), **({"lastFiscalYearEnd": int(datetime(*year_end, tzinfo=UTC).timestamp())} if year_end else {})),
                                                         datetime(*day, tzinfo=UTC)))
assert on((2026, 6, 30), (2026, 11, 28)) and not on((2026, 6, 30), (2026, 12, 10)), "two months for a quarter"
assert on((2026, 9, 30), (2027, 3, 28)) and not on((2026, 9, 30), (2027, 4, 20)), "three for the year's end"
assert on((2026, 10, 25), (2027, 4, 25), (2026, 1, 25)) and not on((2026, 10, 25), (2027, 5, 5), (2026, 1, 25)), "a year that ends in January"
assert not on((2026, 1, 25), (2026, 7, 10), (2026, 1, 25)), "and its first quarter is out in two"
assert scan.last_report({}, now) == {} and scan.last_report(dict(info, mostRecentQuarter="?"), now) == {}
odd = scan.last_report(dict(info, revenueGrowth="Infinity", profitMargins=0.31, totalCash=9e15), now)
assert "rev" not in odd and "net" not in odd and "cash" not in odd and odd["eps"] == 120.0, "a margin that its own sums do not bear out is not shown"
assert scan.last_report(dict(info, profitMargins=-2.4, netIncomeToCommon=-841e9), now)["net"] == -240.0, "a loss of more than the sales"
bank = scan.last_report(dict(info, industry="Banks - Regional", financialCurrency="ILS", currency="ILA"), now)
assert "debt" not in bank and "cash" not in bank and bank["rev"] == 103.1, "a bank's deposits are debt"
assert "cash" not in scan.last_report(dict(info, currency="ILA"), now), "books in dollars, a share in agorot: no sum in the wrong currency"
fig = scan.thesis_figures({"report": r, "finCurrency": "USD"}, 135.0, "USD")["last_report"]
assert fig == {"quarter_ended": "2026-10-25", "sales_growth_from_a_year_before_pct": 103.1, "profit_growth_from_a_year_before_pct": 120.0,
               "net_profit_pct_of_sales_12m": 55.7, "cash": "$60 billion", "debt": "$11 billion"}, fig
assert "last_report" not in scan.thesis_figures({"pe": 10}, 1.0, "USD")
print("5 ok: the last quarter's figures")
print("ALL OK")
