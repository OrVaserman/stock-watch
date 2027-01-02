"""General news of Israel that touches every stock of Tel Aviv: taken from the papers read whole, by rule.
Run: python tests/test_home.py"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import home  # noqa: E402
import scan  # noqa: E402
import war  # noqa: E402

label = lambda t: (scan.match_rule(t, scan.MACRO_RULES) or {}).get("label")
YES = {"פעילות הבורסה בתל אביב": ["הבורסה בתל אביב תפעל ביום שני כרגיל למרות המלחמה", "הבורסה תיפתח כרגיל ביום שני", "הבורסה בתל אביב לא תיפתח מחר",
                                  "המסחר בבורסה יופסק מוקדם", "Tel Aviv Stock Exchange to open as usual on Monday"],
       "בנק ישראל": ["בנק ישראל ימכור עד 30 מיליארד דולר כדי לתמוך בשקל", "בנק ישראל דוחה את החלטת הריבית", "הנגיד הותיר את הריבית ללא שינוי",
                    "Bank of Israel holds rates at 4% as war resumes", "Bank of Israel to sell dollars in emergency step"],
       "דירוג האשראי של ישראל": ["מודי'ס הורידה את דירוג האשראי של ישראל", "S&P affirms Israel rating, outlook negative", "Fitch cuts Israel's credit rating to A-",
                                "סוכנות הדירוג פיץ' אישררה את הדירוג של ישראל"],
       "נתב״ג": ['נתב"ג נסגר לטיסות עד הודעה חדשה', 'טיל פגע בשטח נתב"ג', "נתב״ג חוזר לפעילות: הטיסות מתחדשות", "Ben Gurion Airport closed to all traffic"]}
for name, titles in YES.items():
    for t in titles:
        assert label(t) == name, (t, label(t))
NO = ["הבורסה בתל אביב תיפתח בירידות חדות", "הבורסה בתל אביב פותחת את 2027: הבנקים מזנקים", "הבורסה נפרדת מ-2026 בירידות של 0.8% במדדי הדגל",
      "בנק ישראל אישר את פתיחת בנק אש", 'ידין ענתבי: "כמו ש-AI מייעל את המגזר העסקי"', "Israel Aerospace Industries wins contract", "S&P 500 ends the year at a record",
      "מודי'ס העלתה את הדירוג של בנק הפועלים", "Fitch upgrades Teva", "Nvidia rating cut by S&P"]
assert [(t, label(t)) for t in NO if label(t)] == []
# the fighting and its end keep their own rules, and the decision on the rate its own when it raises or cuts
assert label("S&P 500 futures fall as Israel strikes Iran") == "הסלמה ביטחונית" and label("הפסקת האש נכנסה לתוקף") == "רגיעה ביטחונית"
assert label("בנק ישראל הוריד את הריבית ברבע אחוז") == "הורדת ריבית"
print("1 ok: known by rule")

# it comes in from a paper that brings general news, waits for the reader like the rest, and does not ring by the rule alone
now = datetime(2027, 1, 3, 9, 0, tzinfo=timezone.utc)
item = {"title": YES["פעילות הבורסה בתל אביב"][0], "at": now - timedelta(minutes=10), "url": "https://x.co.il/1", "summary": "", "tickers": set(), "source": "גלובס"}
scan.sources.FEEDS, scan.sources.SITES = [dict(f, macro=True) for f in scan.sources.FEEDS if f["id"] == "globes-all"], []
scan.sources.side_by_side = lambda jobs, s: {k: ([item], None, 0) for k in jobs}
macro = {"id": "macro", "name": "מאקרו", "match": [], "leaders": []}
got = scan.extra_sources([], set(), now, {"started": {"globes-all": "2027-01-01"}}, "2027-01-03", 11, macro=macro)[0]
assert [(e["stockId"], e["label"], e["weight"], e["important"]) for e in got] == [("macro", "פעילות הבורסה בתל אביב", 3, False)], got
assert all(scan.macro_lean(got[0], c) == 0 for c in scan.CATEGORIES), "which way it pulls is for the reader to say"
assert not war.about(item["title"]) and len(home.RULES) == 4
print("2 ok: brought in, and silent")
print("ALL OK")
