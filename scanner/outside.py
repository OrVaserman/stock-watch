"""Prices outside regular trading hours in New York: before the open (from 11:00 in Israel) and after the close.

They are kept apart from the regular prices on purpose. Trading then is thin, so such a price is shown, may raise an
alert, and is given to whoever writes the summary; it never enters the daily bars, the paper account's fills, the
grading of forecasts or the price alerts the owner set."""
from datetime import date, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
PRE, OPEN, CLOSE, END = 4 * 60, 9 * 60 + 30, 16 * 60, 20 * 60     # minutes after midnight in New York
STEP = timedelta(minutes=15)     # the bars' length; a bar is stamped with its beginning
BAD = 40.0                       # percent: a price further than this from the close is a bad print


def _nth(year, month, weekday, n):
    """The n-th given weekday of a month; n = -1 is the last one."""
    if n > 0:
        d = date(year, month, 1)
        return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    d = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e, f = b // 4, b % 4, (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    n = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * n) // 451
    return date(y, (h + n - 7 * m + 114) // 31, (h + n - 7 * m + 114) % 31 + 1)


@lru_cache(maxsize=16)
def calendar(y):
    """(days the New York Stock Exchange is closed, days it closes at 13:00) in one year, by its published rules."""
    near = lambda d: d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d
    first, thanks = date(y, 1, 1), _nth(y, 11, 3, 4)
    closed = {_nth(y, 1, 0, 3), _nth(y, 2, 0, 3), _easter(y) - timedelta(days=2), _nth(y, 5, 0, -1), near(date(y, 6, 19)),
              near(date(y, 7, 4)), _nth(y, 9, 0, 1), thanks, near(date(y, 12, 25))}
    if first.weekday() != 5:                 # a New Year's Day on a Saturday is not moved to the Friday
        closed.add(near(first))
    short = {d for d in (thanks + timedelta(days=1), date(y, 12, 24), date(y, 7, 3)) if d.weekday() < 5 and d not in closed}
    return frozenset(closed), frozenset(short)


def close_hour(d):
    """The hour, on New York's own clock, at which its regular session ends on a date: 16, and 13 on a short day."""
    return 13 if d in calendar(d.year)[1] else 16


def phase(t):
    """Which part of New York's day it is: "pre", "day", "post", or "" when nothing trades."""
    z = t.astimezone(NY)
    m, d = z.hour * 60 + z.minute, z.date()
    closed, short = calendar(d.year)
    if d.weekday() > 4 or d in closed:
        return ""
    early = 3 * 60 if d in short else 0      # a short day ends at 13:00, and its evening at 17:00
    return "pre" if PRE <= m < OPEN else "day" if OPEN <= m < CLOSE - early else "post" if CLOSE - early <= m < END - early else ""


def closed_today(now):
    """Is it a holiday in New York: a weekday without a session?"""
    d = now.astimezone(NY).date()
    return d.weekday() < 5 and d in calendar(d.year)[0]


def last_session(now):
    """The date of the last regular session in New York that has closed by now."""
    z = now.astimezone(NY)
    d = z.date()
    if phase(now) in ("pre", "day") or z.hour * 60 + z.minute < CLOSE - 3 * 60:
        d -= timedelta(days=1)
    while d.weekday() > 4 or d in calendar(d.year)[0]:
        d -= timedelta(days=1)
    return d.isoformat()


def since_close(bars, day, now):
    """How far an index future, which trades nearly around the clock, has moved since 16:00 in New York on that day:
    (percent, the price then, the last price), or None. bars: [(time, price)] in quarter hours, stamped with their beginning."""
    got = sorted((b for b in bars or [] if b[1] and b[0] <= now), key=lambda b: b[0])
    before = [p for t, p in got if (t.astimezone(NY) + STEP).strftime("%Y-%m-%d %H:%M") <= day + " 16:00"]
    if not before or got[-1][0].astimezone(NY).date().isoformat() < day:
        return None
    return round((got[-1][1] / before[-1] - 1) * 100, 3), round(before[-1], 2), round(got[-1][1], 2)


def moment(t):
    """Which of the moments the nightly study grades (model.OUT_MOMENTS) this one is: "night" until 05:00 in New York,
    then the last full hour before the open. "" while the regular session is on."""
    k = phase(t)
    if k == "day":
        return ""
    z = t.astimezone(NY)
    return str(z.hour - 1) if k == "pre" and z.hour >= 6 else "night"


def last_regular(bars, day):
    """The last price inside regular hours on that day, for a fund whose daily bars are not followed."""
    mine = [(t, p) for t, p in bars or [] if phase(t) == "day" and t.astimezone(NY).date().isoformat() == day]
    return max(mine, key=lambda b: b[0])[1] if mine else None


def latest(bars, day, close, now):
    """The last price outside regular hours since the session `day` closed at `close`, or None when there is none.

    bars: [(time, price)] in quarter hours, regular hours included. Returns {"after": day, "k": "pre" or "post",
    "p": price, "t": its time, "pc": percent from that close, "held": the part of the move that was there in both of
    the last two quarter hours, so that one odd trade is not taken for a move}."""
    if not close:
        return None
    seen = []
    for t, p in sorted(bars or [], key=lambda b: b[0]):
        z, k = t.astimezone(NY), phase(t)
        d = z.date().isoformat()
        if k in ("pre", "post") and p and p > 0 and t <= now and (d > day or (d == day and k == "post")):
            pc = (p / close - 1) * 100
            if abs(pc) < BAD:
                seen.append((t, p, k, pc))
    if not seen:
        return None
    t, p, k, pc = seen[-1]
    two = [x[3] for x in seen[-2:]]
    held = min(two, key=abs) if len(two) == 2 and two[0] * two[1] > 0 else 0.0
    return {"after": day, "k": k, "p": round(p, 4), "t": min(now, t + STEP), "pc": round(pc, 2), "held": round(held, 2)}
