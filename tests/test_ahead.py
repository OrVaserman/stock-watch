"""Known dates ahead: the lists, Israel's clock, and who is told what. Run: python tests/test_ahead.py"""
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import ahead  # noqa: E402
import outside  # noqa: E402

il = lambda m, d, h=9, mi=1, y=2027: datetime(y, m, d, h, mi, tzinfo=ahead.IL)
ANT = {"id": "ant", "name": "Anthropic", "category": "ai", "fund": {}}
POLI = {"id": "poli", "name": "בנק <הפועלים>", "category": "banks", "fund": {"earnings": "2027-03-04", "div": {"d": "2027-01-11"}}}

# every date is a real one, a working day, and the American reports never fall on a day the offices there are closed
for g in ahead.GENERAL:
    days = [date.fromisoformat(d) for d in g["days"].split()]
    assert days == sorted(set(days)) and all(d.weekday() < 5 for d in days), g["kind"]
    if g["kind"] == "fed":
        assert all(d.weekday() == 2 for d in days) and not any(d.month == 10 for d in days) and len([d for d in days if d.year == 2027]) == 7
    if g["kind"] == "jobs":
        assert all(d.weekday() == 4 for d in days) and len(days) == 12
    if g["kind"] == "cpi":
        assert len(days) == 12 and not any(outside.closed_today(datetime(d.year, d.month, d.day, 12, tzinfo=ahead.NY)) for d in days)
# by Israel's clock, also in the weeks when only one of the two countries has moved its own
at = lambda now, kind: [(r["d"], r["t"]) for r in ahead.rows(now, [], 40) if r["kind"] == kind]
assert at(il(1, 20), "fed") == [("2027-01-27", "21:00")] and at(il(3, 15), "fed")[0] == ("2027-03-17", "20:00") and at(il(3, 15), "jobs") == [("2027-04-02", "15:30")]
assert at(il(1, 2), "boi")[0] == ("2027-01-04", "16:00") and at(il(1, 4, 15, 59), "boi")[0][0] == "2027-01-04" and at(il(1, 4, 16, 1), "boi") == [], "what was said already is not ahead"
# the morning's line: the week on Monday, today and tomorrow otherwise, over the weekend until Monday, and silence when there is nothing
line = lambda *d: "\n".join(ahead.morning(il(*d), [ANT, POLI], lambda t: t.replace("<", "&lt;")))
assert line(1, 4) == "📅 <b>השבוע</b>: היום 16:00 החלטת הריבית של בנק ישראל · מחר Anthropic: עד 303 מיליון מניות חסומות נפתחות למכירה · יום ו׳ 15:30 דוח התעסוקה בארה״ב", line(1, 4)
assert line(1, 2) == line(1, 3).replace("מחר", "יום ב׳") and "16:00" in line(1, 1) and line(1, 6) == ""
assert line(1, 10) == "📅 <b>מתקרב</b>: מחר בנק &lt;הפועלים>: יום האקס של הדיבידנד", line(1, 10)
# an analysis hears of its company's shares and of the decisions that touch its sector
assert [x["date"] for x in ahead.facts(il(1, 2, 7), ANT, "ai")] == ["2027-01-05", "2027-01-19", "2027-01-27", "2027-02-02"]
assert ahead.facts(il(1, 2, 7), POLI, "banks") == [{"date": "2027-01-04", "event": "Bank of Israel interest rate decision"}] and ahead.facts(il(1, 2, 7), {"id": "ktos"}, "defense") == []
assert ahead.runs_out(il(1, 2)) == "" and "03.12" in ahead.runs_out(il(11, 1))
print("ALL OK")
