"""Does Bank Hapoalim's share do better on Tuesdays?

The owner thought it has a weekly habit. On Dec 31 2026 its year was gone through day by day: on Tuesdays it gained 0.57
percent on average, on the other days it lost 0.07. Two things keep that from being a finding. It was picked out of five
days after looking at them, and nearly all of it sits on the Tuesdays that followed a falling day: 1.18 percent, 22 of 29
of them up, against a loss of 0.36 on the Tuesdays after a rise. The years before cannot settle it. Until the end of 2025
Tel Aviv traded from Sunday to Thursday, so Tuesday was the third session of the week and not the second.

So it is followed through 2027 with pretend money, by a rule and a bar that were both written before the first trade:
- 10,000 shekels buy the share at the close before every Tuesday and sell it at Tuesday's close.
- A Tuesday without trading is no trade. After a holiday the close before may be Friday's.
- Beside it: the same sum held in the share all along.
- NEED Tuesdays, about a year of them, before anything is said about it. It holds if Tuesdays gained at least BAR more a
  day than the other sessions did.
- That is read once, at the close of the last of them, on the sessions up to it, and it stands. Read again every week
  after, a bar that luck passes one time in twenty would be passed by luck far more often.

Here is only the changes of the settled sessions, by date, and what follows from them. Nothing is booked as it happens, so
a scan that was missed, or run twice, changes nothing, and a close the source corrects later corrects the account too.
A simulation: no broker, no orders. It does not touch the forecasts or the accounts of paper.py.
"""
from datetime import date

import paper

STOCK, TICKER = "poli", "POLI.TA"
START = "2027-01-04"        # a Monday. Its close is the first price paid; the first session that counts is the next one
CASH = 10_000.0
NEED = 48                   # Tuesdays before a verdict
BAR = 0.45                  # percent a day. The share moves 1.7 a day (2026), so the difference between 48 Tuesdays and the
                            # year's other sessions is known to 0.27: with no habit at all it passes this one time in twenty,
                            # and with one as strong as 2026's three times in four. In a wilder year luck passes it more often
LOOK = ("2025-12-31", "2026-12-31")      # the year the idea comes from: shown beside the trial, never counted in it


def is_tuesday(day):
    return date.fromisoformat(day).weekday() == 1


def record(state, closes):
    """Take in the settled closes at hand, [(time, close)], oldest first, dividends taken out: the change of every session
    from START on, in percent. What is at hand is written again each time; what is older stays as it was."""
    rows = dict((state or {}).get("r") or {})
    for (t0, a), (t1, b) in zip(closes, closes[1:]):
        before, day = t0.date().isoformat(), t1.date().isoformat()
        if day < START or not a or not b:
            continue
        change = b / a
        for d in rows:                # the source left out a session the record has: its part is counted there already
            if before < d < day:
                change /= 1 + rows[d] / 100
        rows[day] = round(100 * (change - 1), 4)
    return dict(state or {}, v=1, r=dict(sorted(rows.items())))


def split(rows):
    """[(day, change)], the first of them only to tell how the session before was. Tuesdays and the rest, and each of the
    two after a fall and after a rise: that is what can tell a habit of the day from a rebound after a bad one."""
    box = {k: [] for k in ("tue", "rest", "tueFall", "tueRise", "restFall", "restRise")}
    for (_, before), (day, r) in zip(rows, rows[1:]):
        k = "tue" if is_tuesday(day) else "rest"
        box[k].append(r)
        if before:
            box[k + ("Fall" if before < 0 else "Rise")].append(r)
    out = {k: {"n": len(v), "up": sum(x > 0 for x in v), "avg": round(sum(v) / len(v), 2) + 0.0 if v else None} for k, v in box.items()}
    if box["tue"] and box["rest"]:
        out["gap"] = round(sum(box["tue"]) / len(box["tue"]) - sum(box["rest"]) / len(box["rest"]), 2)
    return out


def worth(days, fees=None):
    """What CASH came to over these sessions: on Tuesdays alone, and held all along and then sold. fees: whose
    (paper.COSTS), or none."""
    cost = (lambda v: paper.fee(fees, "ILS", v)) if fees else (lambda v: 0.0)
    tue = hold = CASH
    if days:
        hold -= cost(hold)
        for day, r in days:
            hold *= 1 + r / 100
            if is_tuesday(day):
                tue -= cost(tue)
                tue *= 1 + r / 100
                tue -= cost(tue)
        hold -= cost(hold)
    return {"tue": round(tue), "hold": round(hold)}


def result(rows):
    return dict(split(rows), worth={"plain": worth(rows[1:]), "cheap": worth(rows[1:], "cheap"), "bank": worth(rows[1:], "bank")})


def look_back(state, bars, today):
    """The same figures for the year the idea comes from, out of the years of daily prices ({"d": days, "c": closes}).
    Once a day: its last sessions arrive a day or two late."""
    state = dict(state or {}, pastOn=today)
    d, c = (bars or {}).get("d") or [], (bars or {}).get("c") or []
    rows = [(d[i], 100 * (c[i] / c[i - 1] - 1)) for i in range(1, len(d)) if d[i] <= LOOK[1] and c[i - 1]]
    first = next((i for i, (day, _) in enumerate(rows) if day > LOOK[0]), None)
    if first and len(rows) - first >= 200:
        rows = rows[first - 1:]
        state["past"] = dict(result(rows), first=rows[1][0], last=rows[-1][0])
    return state


def verdict(rows):
    """What is said of it, and from the NEED-th Tuesday on the day and the figure it was said by."""
    seen = 0
    for i, (day, _) in enumerate(rows):
        seen += i > 0 and is_tuesday(day)
        if seen == NEED:
            gap = split(rows[:i + 1])["gap"]
            return {"verdict": "yes" if gap >= BAR else "no" if gap <= 0 else "open", "judged": {"d": day, "gap": gap}}
    return {"verdict": "early" if seen else "wait"}


def summary(state):
    """What the page shows."""
    state = state or {}
    rows = list((state.get("r") or {}).items())
    if rows and rows[0][0] > START:           # the source has no price for the first day: how it was is not known
        rows.insert(0, (START, 0.0))
    out = dict(result(rows), **verdict(rows), stock=STOCK, start=START, cash=round(CASH), need=NEED, bar=BAR, past=state.get("past"))
    points, t, h = [], CASH, CASH
    for day, r in rows[1:]:
        h *= 1 + r / 100
        if is_tuesday(day):
            t *= 1 + r / 100
            points.append({"d": day, "r": round(r, 2), "t": round(t), "h": round(h)})
    out["points"] = points[-NEED - 4:]
    return out


VERDICT = {"yes": "הרף שנקבע מראש הושג: יום שלישי היה חזק משאר הימים.",
           "no": "הדפוס לא חזר: יום שלישי לא היה טוב משאר הימים.",
           "open": "יום שלישי היה חזק יותר, אבל מתחת לרף שנקבע מראש. זה יכול להיות מקרה."}      # said on the day it is read


def evening(s, today, pct):
    """The line in Tuesday's last summary, or nothing. pct: how a signed percentage is written there."""
    points = (s or {}).get("points") or []
    if not points or points[-1]["d"] != today:
        return ""
    n, up, w = s["tue"]["n"], s["tue"]["up"], s["worth"]
    money = lambda v: f"{v:,.0f} ₪"
    far = (f"זה יום שלישי הראשון מתוך {NEED}." if n == 1 else
           f"עברו {n} מתוך {NEED} ימי שלישי, {up} מהם בעלייה." if n < NEED else f"עברו {n} ימי שלישי, {up} מהם בעלייה.")
    return (f"🧪 <b>ניסוי יום שלישי בבנק הפועלים</b>\nהמניה היום: {pct(points[-1]['r'])}. {far}\n"
            f"{money(CASH)} מדומים שווים עכשיו {money(w['plain']['tue'])} לפני עמלות, ו-{money(w['bank']['tue'])} אחרי עמלות המחירון של הבנק. "
            f"מי שהחזיק במניה כל הזמן: {money(w['plain']['hold'])} לפני עמלות."
            + (f"\n{VERDICT[s['verdict']]}" if (s.get("judged") or {}).get("d") == today else ""))
