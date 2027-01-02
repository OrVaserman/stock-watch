"""The bot looks itself over, once a day at ten, when the calls of the morning should be there and Tel Aviv has opened.

Most faults of its first month were quiet ones: nothing crashed, and a number was wrong or missing. Next Vision's yearly range stood
at a third of its real size for weeks, Anthropic had no bars to learn from for a month, a source refused the scanner for ten
days before anyone looked. Each of them could have been seen from what the bot already holds. What it finds goes to the owner
once, and again only if it is still there a week later; the page lists all of it.
"""
from datetime import datetime, timedelta

import outside
import ranges

HOUR = 10                  # Israel time
AGAIN_DAYS = 7             # the same finding is said again after so many days
THESIS_HOURS = 54          # an analysis is written every day; this old, two were missed
FEED_DAYS = 3              # daily looks in a row at which a source refused
OVERDUE_DAYS = 6           # a call for the next session is judged within a weekend and a holiday
SLOW_SCANS = 4             # slow scans in a day
GAP_MINUTES = 45           # between two scans: they come every 15 at the longest
JUMP = 30.0                # percent in a session
STUDY_DAYS = 3             # the nightly study of the past is made every night
NAMED = 5                  # names in one line
REACH_N, REACH_OK = 100, (70, 90)

PAGE_ONLY = ("silent",)    # listed on the page, and not worth a message: a small company may have had no news
# the same fault in many stocks is one fault, and is said in one line
MANY = {"price": "אין מחיר ל-{n} מניות", "stale": "המחיר לא התעדכן ב-{n} מניות", "call": "לא נרשמה הבוקר תחזית ל-{n} מניות", "grade": "ל-{n} מניות יש תחזיות שלא נבדקו מול המחיר",
        "thesis": "{n} ניתוחים לא התעדכנו כבר יומיים", "silent": "לא נמצאה אף ידיעה על {n} חברות", "feed": "{n} מקורות לא עונים כבר כמה ימים"}

_at = lambda t: datetime.fromisoformat(str(t).replace("Z", "+00:00"))
_to = lambda name: ("ל" if "\u05d0" <= name[:1] <= "\u05ea" else "ל-") + name


def gap(gaps, last_run, now_iso):
    """Written down when a scan begins long after the one before it. Returns the gaps to keep."""
    gaps = list(gaps or [])
    if last_run and _at(now_iso) - _at(last_run) > timedelta(minutes=GAP_MINUTES):
        gaps.append({"from": last_run, "to": now_iso})
    return gaps[-20:]


def look(now, il, stocks, forecasts, state, events, feed_names=None):
    """[(id, what is wrong, in words, whose)]. The id begins with the kind of fault. now: with a time zone; il: the same moment in Israel; stocks: as the page has them;
    events: the headlines kept."""
    out, today = [], il.date().isoformat()
    traded = [s for s in stocks if s.get("status") == "traded"]
    side = lambda s: "il" if s.get("currency") == "ILS" else "us"
    day = lambda d: f"{int(d[8:10])}.{int(d[5:7])}"
    for s in traded:
        name, bar = s["name"], s.get("barDate")
        others = sorted(o.get("barDate") or "" for o in traded if o is not s and side(o) == side(s))
        if not bar:
            out.append((f"price-{s['id']}", f"אין מחיר {_to(name)}.", name))
        elif len(others) >= 2 and bar < others[len(others) // 2]:
            out.append((f"stale-{s['id']}", f"המחיר של {name} נשאר מ-{day(bar)}, ושל רוב האחרות הוא כבר מ-{day(others[len(others) // 2])}.", name))
        f = s.get("fund") or {}
        lo, hi, p = f.get("lo52"), f.get("hi52"), s.get("price")
        if lo and hi and p and not lo * 0.97 <= p <= hi * 1.03:
            out.append((f"range-{s['id']}", f"המחיר של {name} ({p:g}) מחוץ לטווח השנתי שלה ({lo:g} עד {hi:g}). אחד מהם שגוי.", name))
        if abs(s.get("changePct") or 0) >= JUMP and not s.get("exDiv"):
            out.append((f"jump-{s['id']}-{bar}", f"{name} זזה ביום אחד {s['changePct']:+.0f}%. אם לא הייתה סיבה, יכול להיות שזה פיצול מניות או שגיאה במחיר.", name))
        shut = il.weekday() > 4 or (side(s) == "us" and outside.closed_today(now))
        if not shut and bar and not any(x["id"] == f"{s['id']}-{today}" for x in forecasts):
            out.append((f"call-{s['id']}", f"לא נרשמה הבוקר תחזית {_to(name)}.", name))
        late = [x for x in forecasts if x["stockId"] == s["id"] and not x.get("outcome") and int(x.get("horizonDays") or 1) == 1
                and now - _at(x["at"]) > timedelta(days=OVERDUE_DAYS)]
        if late:
            out.append((f"grade-{s['id']}", f"{len(late)} תחזיות של {name} עוד לא נבדקו מול המחיר, הראשונה מ-{day(min(x['at'] for x in late))}.", name))
    for s in stocks:
        t = (s.get("thesis") or {}).get("updatedAt")
        if t and now - _at(t) > timedelta(hours=THESIS_HOURS):
            out.append((f"thesis-{s['id']}", f"הניתוח של {s['name']} לא התעדכן מ-{day(t)}.", s["name"]))
        if not any(e["stockId"] == s["id"] for e in events):
            out.append((f"silent-{s['id']}", f"לא נמצאה אף ידיעה על {s['name']} בימים ששמורים בבוט. ייתכן שלא היו, וייתכן שהחיפוש מפספס.", s["name"]))
    for fid, n in sorted(((state.get("checkup") or {}).get("feeds") or {}).items()):
        if n >= FEED_DAYS:
            out.append((f"feed-{fid}", f"המקור {(feed_names or {}).get(fid, fid)} לא עונה כבר {n} ימים.", (feed_names or {}).get(fid, fid)))
    day_ago = lambda t: now - _at(t) <= timedelta(hours=24)
    slow = [r for r in state.get("slowScans") or [] if day_ago(r["at"])]
    if len(slow) >= SLOW_SCANS:
        out.append(("slow", f"{len(slow)} סריקות ביממה האחרונה היו איטיות, הארוכה {max(r['sec'] for r in slow) // 60} דקות.", ""))
    gaps = [g for g in state.get("gaps") or [] if day_ago(g["to"])]
    if gaps:
        longest = max(gaps, key=lambda g: _at(g["to"]) - _at(g["from"]))
        local = lambda t: f"{_at(t).astimezone(il.tzinfo):%H:%M}"
        out.append((f"gap-{longest['from'][:10]}", f"לא הייתה סריקה בין {local(longest['from'])} ל-{local(longest['to'])}" + ("" if len(gaps) < 2 else ", ועוד הפסקה אחת כזאת" if len(gaps) == 2 else f", ועוד {len(gaps) - 1} הפסקות כאלה") + ".", ""))
    made = (state.get("study") or {}).get("trainedOn")
    if made and (il.date() - datetime.fromisoformat(made).date()).days >= STUDY_DAYS:
        out.append(("study", f"המבחן הלילי על נתוני העבר לא רץ מ-{day(made)}, ולכן התחזיות נשענות על מספרים ישנים.", ""))
    stuck = [u for u in state.get("unsent") or [] if now - _at(u["at"]) > timedelta(hours=1)]
    if stuck:
        out.append(("unsent", f"{len(stuck)} הודעות עוד לא הגיעו לטלגרם.", ""))
    done = [f["in"] for f in ranges.graded(forecasts)]
    if len(done) >= REACH_N and not REACH_OK[0] <= 100 * sum(done) / len(done) <= REACH_OK[1]:
        out.append(("reach", f"בטווח הצפוי נפלו {round(100 * sum(done) / len(done))}% מהסגירות, ולא בערך 80%. הוא {'צר' if sum(done) * 100 < REACH_OK[0] * len(done) else 'רחב'} מדי.", ""))
    return out


def lines(found):
    """In words, with a fault of more than two stocks in one line."""
    kinds, out = {}, []
    for i, text, name in found:
        kinds.setdefault(i.split("-")[0], []).append((text, name))
    for k, rows in kinds.items():
        if len(rows) > 2 and k in MANY:
            names = [n for _, n in rows]
            out.append(MANY[k].format(n=len(rows)) + ": " + ", ".join(names[:NAMED]) + (f" ועוד {len(names) - NAMED}" if len(names) > NAMED else "") + ".")
        else:
            out += [t for t, _ in rows]
    return out


def feeds(before, status):
    """How many daily looks in a row each source has refused: {id: n}."""
    return {k: (before or {}).get(k, 0) + 1 for k, v in (status or {}).items() if (v or {}).get("s") == "error"}


def step(book, found, today):
    """What to tell now, and the book to keep: {"day", "items": [all that was found, in words], "told": {id: the day it was said}}."""
    told = {k: d for k, d in ((book or {}).get("told") or {}).items() if k in {x[0] for x in found}}       # gone and back: it is said anew
    old = (datetime.fromisoformat(today) - timedelta(days=AGAIN_DAYS)).date().isoformat()
    new = [x for x in found if told.get(x[0], "") <= old and x[0].split("-")[0] not in PAGE_ONLY]
    told.update({x[0]: today for x in new})
    return new, {"day": today, "items": lines(found), "told": told}


def message(new, esc):
    """One message for what is new, or ""."""
    if not new:
        return ""
    rows = lines(new)
    return "\n".join([f"🔧 <b>בדיקה עצמית</b>: {'דבר אחד לא תקין' if len(rows) == 1 else f'{len(rows)} דברים לא תקינים'}", *[f"• {esc(t)}" for t in rows[:8]],
                      *([f"• ועוד {len(rows) - 8}, באתר"] if len(rows) > 8 else [])])
