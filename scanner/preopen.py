"""The call of the last minutes before New York opens, for the American stocks.

The day's calls are made at 09:00 in Israel. In New York it is two in the morning then, seven and a half hours before the open.
On two years of prices outside regular hours (model.outside_study, 2,268 days of six stocks, Jan 2 2027) a call made at that
hour was right on 49.6% of the days, the stock's habit on 47.0, and a call from the prices of nine o'clock there on 59.9. So a
second call is made twenty minutes before the open, by the same rule, and sent to the owner while it can still serve him.

It is kept apart from the call of the morning, which goes on being the one the bot is graded by: two calls for one session in
one record would count that session twice. Both are judged alike, from the close before to the close after.

It is a better forecast of how the day will end against yesterday, and no trade. On the same two years the way the calls
pointed was 2.24% long on average by the open, and from the open to the close 0.10% (between -0.16 and 0.37), on 49.8% of the
days: what the early trading knows is in the first price already. The message and the page say so with the nightly study's
own figures, and what was left is followed on the live calls too. No orders, no advice.
"""
from datetime import date
from zoneinfo import ZoneInfo

import outside

NY = ZoneInfo("America/New_York")
FROM, LAST = 9 * 60 + 10, 9 * 60 + 29        # minutes of the day in New York between which the call is made, once
LEAST = 3                                    # stocks with a price of this morning: with fewer the feed is not to be trusted
KEEP = 700                                   # rows kept, about four months of eight stocks
SHOWN = 30                                   # of the latest sessions shown on the page
ICON = {"up": "🟢", "down": "🔴", "flat": "⚪"}
WORD = {"up": "עלייה", "down": "ירידה", "flat": "ללא כיוון ברור"}


def due(now, state):
    """The day of the session about to open, when its call is to be made now; otherwise ""."""
    t = now.astimezone(NY)
    day = t.date().isoformat()
    return day if outside.phase(now) == "pre" and FROM <= t.hour * 60 + t.minute <= LAST and (state or {}).get("day") != day else ""


def enough(calls):
    return sum(c.get("pc") is not None for c in calls.values()) >= LEAST


def record(state, day, calls, now_iso):
    """Take the calls in: {stock id: {"dir", "conf", "basis", "pc" (percent since the close, before the open), "am" (the
    direction called in the morning, or None), and "lo", "hi": the range of the close as it looks now (ranges.py)}}."""
    rows = list((state or {}).get("rows") or [])
    rows += [{"d": day, "s": sid, "at": now_iso, **{k: c.get(k) for k in ("dir", "conf", "basis", "pc", "am")}, **{k: c[k] for k in ("lo", "hi") if k in c}} for sid, c in calls.items()]
    return dict(state or {}, day=day, rows=rows[-KEEP:])


def right(direction, change):
    return change > 0.5 if direction == "up" else change < -0.5 if direction == "down" else abs(change) <= 1.5


def grade(state, sid, closes, first, settled):
    """Judge this stock's open rows. closes: [(time, close)], dividends taken out; first: {day: the first price of the
    session}; settled: may a day's close be read already?"""
    days = [t.date().isoformat() for t, _ in closes]
    at, n = {d: i for i, d in enumerate(days)}, 0
    for r in (state or {}).get("rows") or []:
        i = at.get(r["d"]) if r["s"] == sid and "c" not in r else None
        if not i or not settled(r["d"]):
            continue
        r["c"] = round((closes[i][1] / closes[i - 1][1] - 1) * 100, 2)
        r["ok"] = right(r["dir"], r["c"])
        if "lo" in r:
            r["in"] = bool(r["lo"] <= r["c"] <= r["hi"])
        if r.get("am"):
            r["amOk"] = right(r["am"], r["c"])
        if first.get(r["d"]):
            r["left"] = round((closes[i][1] / first[r["d"]] - 1) * 100, 2)
        n += 1
    return n


def score(rows):
    """How the graded calls did: {"n", "ok"}, the morning's on the same sessions {"amN", "amOk", "both": ok of the late ones
    there}, of the calls with a direction how many had the way from the first price to the close on their side, and of the ranges
    how many held the close {"inN", "in"}."""
    done = [r for r in rows if "ok" in r]
    pair = [r for r in done if "amOk" in r]
    way = [r for r in done if r["dir"] != "flat" and r.get("left")]
    return {"n": len(done), "ok": sum(r["ok"] for r in done), "amN": len(pair), "amOk": sum(r["amOk"] for r in pair), "both": sum(r["ok"] for r in pair),
            "wayN": len(way), "way": sum((r["left"] > 0) == (r["dir"] == "up") for r in way),
            "changed": sum(r["dir"] != r["am"] for r in pair), "inN": sum("in" in r for r in done), "in": sum(bool(r.get("in")) for r in done)}


def worth(study):
    """What two years say of a call at this hour and of one in the morning, and on how many of the days the stock went on that way
    after the open: (percent, percent, percent or None), or None."""
    out = (study or {}).get("outside") or {}
    late, night = out.get("8") or {}, out.get("night") or {}
    if not late.get("hitAll") or not night.get("hitAll"):
        return None
    left = (late.get("left") or {}).get("share")
    return round(late["hitAll"]), round(night["hitAll"]), round(left) if left is not None else None


def message(calls, names, now, study, rows, pct):
    """The owner's message, twenty minutes before the open."""
    t = now.astimezone(NY)
    left = 9 * 60 + 30 - t.hour * 60 - t.minute
    out = [f"🔔 <b>עוד {left} דקות נפתח המסחר בניו יורק</b>", "התחזית המעודכנת להיום, לפי המסחר המוקדם והחוזים העתידיים:"]
    order = sorted(calls, key=lambda s: (calls[s]["dir"] == "flat", -(calls[s].get("conf") or 0)))
    spoke = [s for s in order if calls[s]["basis"] != "base"]
    for sid in spoke:
        c = calls[sid]
        out.append(f"{ICON[c['dir']]} <b>{names.get(sid, sid)}</b> · {WORD[c['dir']]} ({c['conf']}%)"
                   + (f" · לפני הפתיחה {pct(c['pc'])}" if c.get("pc") is not None else "")
                   + (f" · סגירה צפויה בין ${c['pLo']:,.2f} ל-${c['pHi']:,.2f}" if c.get("pLo") else "")
                   + (f" · בבוקר: {WORD[c['am']]}" if c.get("am") and c["am"] != c["dir"] else ""))
    quiet = [s for s in order if s not in spoke]        # the early trading says nothing of these: the stock's habit, in one line
    if quiet:
        out.append(("בשאר המניות" if spoke else "בכל המניות") + " אין סימן במסחר המוקדם, והתחזית נשארת לפי ההרגל: "
                   + ", ".join(f"{names.get(s, s)} {ICON[calls[s]['dir']]} {calls[s]['conf']}%" for s in quiet))
    w, s = worth(study), score(rows)
    note = (f"במבחן על שנתיים תחזית מהשעה הזאת צדקה ב-{w[0]}% מהימים, ותחזית של 9:00 בבוקר ב-{w[1]}%. " if w else "")
    if s["amN"] >= 8:
        note += f"בפועל עד עכשיו: {s['both']} מתוך {s['amN']}, ובבוקר {s['amOk']} מתוך {s['amN']}. "
    way = (f"שתיהן נמדדות מהסגירה הקודמת, ורוב התנועה קורה לפני הפתיחה: מהפתיחה ועד הסגירה המניה המשיכה באותו כיוון רק ב-{w[2]}% מהימים. "
           if w and w[2] is not None else "היא נמדדת מהסגירה הקודמת, ולכן חלק מהתנועה כבר קרה. ")
    out.append(f"<i>{note}{way}תחזית, לא ייעוץ. לכיבוי ההודעה הזאת: /open off</i>")
    return "\n".join(out)


def morning(state):
    """One line on the last graded session for the first summary after it, or "". Said once."""
    rows = [r for r in (state or {}).get("rows") or [] if "ok" in r]
    day = rows[-1]["d"] if rows else ""
    if not day or state.get("said") == day or any(r["d"] == day and "ok" not in r for r in state["rows"]):
        return ""
    state["said"] = day
    s, d = score([r for r in rows if r["d"] == day]), date.fromisoformat(day)
    return (f"🔔 התחזית שלפני הפתיחה בניו יורק ({d.day}.{d.month}): {s['ok']} מתוך {s['n']} נכונות"
            + (f", ותחזית הבוקר של אותו יום: {s['amOk']} מתוך {s['amN']}" if s["amN"] else "")
            + (f". בתוך הטווח שנמסר אז: {s['in']} מתוך {s['inN']} סגירות" if s["inN"] else ""))


def summary(state, study):
    """What the page shows."""
    rows = (state or {}).get("rows") or []
    days = sorted({r["d"] for r in rows})
    last = [r for r in rows if r["d"] == days[-1]] if days else []
    by = [dict(d=d, **{k: v for k, v in score([r for r in rows if r["d"] == d]).items() if k in ("n", "ok", "amN", "amOk")}) for d in days[-SHOWN:]]
    w = worth(study)
    return {"total": score(rows), "last": last, "day": days[-1] if days else None, "days": [x for x in by if x["n"]], "test": {"late": w[0], "morning": w[1], "left": w[2]} if w else None}
