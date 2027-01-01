"""How far the next close may be: two ends between which 80 closes of 100 are to fall.

Which way a stock goes tomorrow can hardly be told from its past. How far it may go can, for the size of its days changes slowly.
Measured on Jan 2 2027, each month by the months before it, on the twelve watched stocks from 2023 to 2026: between 1.1 usual
days down and 1.2 up fell 80 closes of 100, 77 to 83 of each stock and 78 to 81 of each year; on stocks of which only a month
was known, 79. Some days are not like the rest, and have ends of their own:

- the session that reacts to a company's results: the ordinary ends held 21 of 89 such days,
- the first session in Tel Aviv after a weekend or a longer break: 72 of 100,
- a session of an American stock that has already moved outside regular hours: the ends stand around the move it is expected to
  end the day with, and the bigger that is, the wider apart (model.outside_study),
- Elbit's, whose price in New York is known: likewise (model.dual_study).

The same for the close of the fifth session from now: between 2.7 usual days down and 3.1 up fell 79.5 of 100 in the last two
years, 74 to 85 of each stock; a week with the company's results in it has ends of its own.

Every night the ends are measured again, and the live ones are graded like the calls: inside or not. Not a promise, and no
advice: by its own definition one close in five falls outside.
"""
from datetime import date

import numpy as np

import model

WEEK = date(2026, 1, 5).toordinal()     # Tel Aviv trades on Fridays and not on Sundays since; a Monday before that held two sessions in the feed
START, DAYS = 120, 504                  # sessions before the first graded month; graded: the last two years
KINDS = ("day", "weekend", "results")
WEEK_DAYS = 5                           # sessions in the longer one


def kind_of(ticker, gap, results=False):
    """gap: days from the session before to this one."""
    return "results" if results else "weekend" if ticker.endswith(".TA") and gap >= 3 else "day"


def study(bars, reacts=None):
    """{"kinds": {kind: [low end, high end, days]}, in usual days of the stock; "in": how many closes of 100 fell inside in the last
    two years, every month by the months before it, "n": of so many; "by": {ticker: [in, n]}; "kindIn": {kind: [in, n]}}, or None."""
    rows = []
    for t, b in bars.get("t", bars).items():
        if b.get("role") not in ("watch", "peer") or len(b.get("d") or []) < 100:
            continue
        r, days = model._ret(np.array(b["c"], dtype=float)), model._days(b)
        vol, mine = model.ewma_vol(r), (reacts or {}).get(t, ())
        for i in range(61, len(r)):
            gap = int(days[i] - days[i - 1])
            if abs(r[i]) > model.BAD_MOVE or (t.endswith(".TA") and gap >= 3 and days[i] < WEEK):
                continue
            d = date.fromordinal(int(days[i]))
            rows.append((days[i], d.year * 12 + d.month, KINDS.index(kind_of(t, gap, int(days[i]) in mine)), r[i] / vol[i], b["role"] == "watch", t))
    if len(rows) < 1000:
        return None
    day, month, kind, z, watch, name = (np.array(c) for c in zip(*rows))
    every = np.unique(day)
    first = every[max(START, len(every) - DAYS)] if len(every) > START else None
    if first is None:
        return None
    inside = np.full(len(z), np.nan)
    for q in np.unique(month[day >= first]):
        for k in range(len(KINDS)):
            now, past = (month == q) & (day >= first) & (kind == k), (month < q) & (kind == k)
            if now.any() and past.sum() >= model.RANGE_MIN:
                a, b, _ = model.ends(z[past])
                inside[now] = (z[now] >= a) & (z[now] <= b)
    graded = watch & np.isfinite(inside)
    share = lambda s: [round(100 * float(np.mean(inside[s])), 1), int(s.sum())]
    if graded.sum() < 200:
        return None
    return {"week": week(bars, reacts), "kinds": {KINDS[k]: model.ends(z[kind == k]) for k in range(len(KINDS)) if (kind == k).sum() >= model.RANGE_MIN},
            "in": share(graded)[0], "n": int(graded.sum()), "from": date.fromordinal(int(day[graded].min())).isoformat(),
            "by": {str(t): share(graded & (name == t)) for t in np.unique(name[graded])},
            "kindIn": {KINDS[k]: share(graded & (kind == k)) for k in range(len(KINDS)) if (graded & (kind == k)).any()}}


def week(bars, reacts=None):
    """The same for the close of the fifth session: {"ends", "endsResults": with the company's results in it, "in", "n"}, or None."""
    rows = []
    for t, b in bars.get("t", bars).items():
        if b.get("role") not in ("watch", "peer") or len(b.get("d") or []) < 100:
            continue
        c = np.array(b["c"], dtype=float)
        r, days, mine = model._ret(c), model._days(b), (reacts or {}).get(t, ())
        vol = model.ewma_vol(r)
        for i in range(61, len(r) - WEEK_DAYS + 1):
            j = i + WEEK_DAYS
            if np.any(np.abs(r[i:j]) > model.BAD_MOVE) or (t.endswith(".TA") and days[i] < WEEK):
                continue
            d = date.fromordinal(int(days[i]))
            rows.append((days[i], days[j - 1], d.year * 12 + d.month, any(int(x) in mine for x in days[i:j]), (c[j - 1] / c[i - 1] - 1) * 100 / vol[i], b["role"] == "watch"))
    if len(rows) < 1000:
        return None
    day, last, month, told, z, watch = (np.array(x) for x in zip(*rows))
    every = np.unique(day)
    if len(every) <= START:
        return None
    first, inside = every[max(START, len(every) - DAYS)], np.full(len(z), np.nan)
    for q in np.unique(month[day >= first]):
        for k in (False, True):
            now = (month == q) & (day >= first) & (told == k)
            if now.any():
                past = (last < day[now].min()) & (told == k)          # weeks that were over by then
                if past.sum() >= model.RANGE_MIN:
                    a, b, _ = model.ends(z[past])
                    inside[now] = (z[now] >= a) & (z[now] <= b)
    graded = watch & np.isfinite(inside)
    if graded.sum() < 200:
        return None
    return {"ends": model.ends(z[~told]), "endsResults": model.ends(z[told]) if told.sum() >= model.RANGE_MIN else None,
            "in": round(100 * float(np.mean(inside[graded])), 1), "n": int(graded.sum())}


def expected_week(st, vol, results=False):
    """{"lo", "hi"} of the fifth close from now, in percent from the last one, or None. results: the company's results come within it."""
    side = ((st or {}).get("week") or {}).get("endsResults" if results else "ends")
    v = max(float(vol), model.VOL_FLOOR)
    return {"lo": round(side[0] * v, 2), "hi": round(side[1] * v, 2)} if side else None


def expected(st, vol, kind, rec=None, own=None, future=None, dual=None, gap=None):
    """{"lo", "hi": percent from the last close, "why"}, or None when nothing measured fits the coming session. st: study;
    vol: the stock's usual day; rec: the record of this moment outside hours (model.outside_study), with own and future, the moves
    since the last close; dual: the record of a stock's price in New York (model.dual_study), with gap, the one it stands at now."""
    v = max(float(vol), model.VOL_FLOOR)
    if rec and rec.get("ends") and own is not None and future is not None:
        mu = model.outside_mu(own, future, v, rec["fit"]["beta"])
        if kind == "results":
            side, why = rec.get("endsResults"), "results"
        else:
            side = next((e[1:] for e in reversed(rec["ends"]) if abs(mu) >= e[0]), None)
            why = "outside" if abs(mu) >= model.OUT_MIN else "day"
    elif dual and dual.get("fit") and gap is not None and kind != "results":
        q = np.interp([(100 - model.RANGE_IN) / 200, (100 + model.RANGE_IN) / 200], np.linspace(0, 1, len(dual["fit"]["q"])), dual["fit"]["q"])
        mu, side, why = dual["fit"]["beta"] * gap / v, [float(x) for x in q], "newyork"
    else:
        mu, side, why = 0.0, ((st or {}).get("kinds") or {}).get(kind), kind
    if not side:
        return None
    return {"lo": round((mu + side[0]) * v, 2), "hi": round((mu + side[1]) * v, 2), "why": why}


def graded(forecasts, days=1):
    """The judged ones that were given with a range, of one horizon."""
    return [f for f in forecasts if "in" in f and int(f.get("horizonDays") or 1) == days]


def score(forecasts):
    """How the live ones did: {"n", "in": closes of the next session, "weekN", "weekIn": of the fifth}."""
    one, five = graded(forecasts), graded(forecasts, WEEK_DAYS)
    return {"n": len(one), "in": sum(f["in"] for f in one), "weekN": len(five), "weekIn": sum(f["in"] for f in five)}
