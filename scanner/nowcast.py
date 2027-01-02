"""How will the day end for a stock that stands here now?

In the morning the direction of a day is close to a coin's throw, and nothing tried here made it much better. But the day is made
hour by hour, and what is left of it shrinks: a stock that is up by one of its usual days with an hour to go rarely ends the day down.
How rarely is measured here, on two years of hourly prices of the stocks and of those like them, in each market by itself: where a
stock stood at the end of every hour, as part of its own usual day (model.ewma_vol), and how far from there, in the same measure,
it closed. What a move does from there on is taken along with its size and with its direction, so that days which go on and days
which turn around are both in it.

That gives two things for any minute of a session: the chance that the day ends above yesterday's close, and the two prices
between which 80 of 100 such days closed. Every month is graded by the months before it alone. The bar was written down before the
first price was in: in every group of answers the share that came true within 5 points of the one that was said, and the range holding
76 to 84 of 100 closes at every hour, or the market is not shown. Every night decides again.

Three things were decided after the first result, and are to be read so. Tel Aviv passed on the chance and failed on the range, and the
bar was parted in two: each is shown where it held itself. A move of two usual days and more became a group of its own, for the
range held 72 of 100 there, which is where an alert quotes it. And the days of results were left out.

Jan 2 2027, the stocks of the list. New York, 413 days: said 54.5, 64.9, 74.9, 85.4 and 96.8, came true 55.1, 67.3, 76.8, 86.4 and 97.5,
and the range held 79 to 83. Tel Aviv, 286 days: said 53.3, 65.1, 74.8, 85.3 and 95.9, came true 52.3, 65.4, 75.6, 85.9 and 96.1; but its range
held 74 at the open and 87 in the last hour, and is not shown. The stock ended the day on the side that was named on 59 of 100 days by
the price of the open there, 80 by that of one o'clock, 90 by that of five; in New York on 67, 87 at half past twelve, 93 at half past three.
How the stock came to where it stands, by a gap or since the open, and what the other stocks of its market did, added nothing.
The day on which a stock reacts to its company's results goes on more than others do: on 44 of them what was said at 82 came true on 70,
so those days are left out here, and nothing is said on them.

It is no call to buy or sell: what the price has done by now is in the price, and from here on the chances of a rise and of a fall
are about even."""
from collections import Counter
from datetime import date

import numpy as np

import model

SLOTS = 9                                   # the hours of research.session_rows
SIZES = (0.25, 0.6, 1.2, 2.0)               # how far it stands from yesterday's close, in usual days: five groups
QS = (0.0, 2.5, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0, 45.0, 50.0, 55.0, 60.0, 65.0, 70.0, 75.0, 80.0, 85.0, 90.0, 95.0, 97.5, 100.0)
MIN_ROWS, FIRST_ROWS = 60, 1500             # rows a group needs; rows a market's hour needs before the first graded month
AGE = 61                                    # closes a stock needs behind it, here and where the forecast is shown: with fewer its usual day is a guess
ENDS = {"us": 960, "ta": 1045}              # minute of the day of the last trade: 16:00 in New York, 17:25 in Tel Aviv
BINS = (50, 60, 70, 80, 90, 100)
OFF, HOLD, BIN_MIN, DAYS_MIN = 5.0, (76.0, 84.0), 200, 100          # the bar, set before the first result was seen


def day_rows(session, bars, skip=None):
    """One row an hour: (market, slot, day, ticker, watched, x, u). Slot 0 is the open, k the end of the k-th hour of session_rows.
    x: how far it stood from yesterday's close, u: how far from there it closed, both in usual days. skip: {ticker: days, as ordinals,
    on which it reacted to its company's results}, which are not like the rest. Only whole sessions: on the eve
    of a holiday in New York, on a Friday in Tel Aviv and where the feed stopped early an hour says something else of the close."""
    last = {}
    market = lambda t: "ta" if t.endswith(".TA") else "us"
    for t, rec in (session.get("t") or {}).items():
        for d, row in rec["x"].items():
            k = max((i for i, p in enumerate(row) if p), default=-1)
            key = (market(t), d)
            last[key] = max(last.get(key, -1), k)
    usual = {m: Counter(k for (n, _), k in last.items() if n == m).most_common(1)[0][0] for m in {n for n, _ in last}}
    out = []
    for t, rec in (session.get("t") or {}).items():
        b = bars.get(t)
        if not b or len(b.get("d") or []) < 80 or b.get("role") not in ("watch", "peer"):
            continue
        c = np.array(b["c"], dtype=float)
        r = model._ret(c)
        vol, at, m, out_of = model.ewma_vol(r), {d: i for i, d in enumerate(b["d"])}, market(t), (skip or {}).get(t, ())
        for d, row in rec["x"].items():
            i = at.get(d)
            k = max((j for j, p in enumerate(row) if p), default=-1)
            if i is None or i < AGE or k < 0 or k != usual[m] or abs(r[i]) > model.BAD_MOVE:
                continue
            f = c[i] / row[k]                                   # dividends and splits taken out, as in the daily prices
            num, v = date.fromisoformat(d).toordinal(), vol[i]
            if num in out_of:
                continue
            points = [(0, b["o"][i])] + [(j + 1, row[j] * f) for j in range(k) if row[j]]
            for s, p in points:
                if p and p > 0 and abs(p / c[i - 1] - 1) * 100 < model.BAD_MOVE:
                    out.append((m, s, num, t, b["role"] == "watch", (p / c[i - 1] - 1) * 100 / v, (c[i] / p - 1) * 100 / v))
    return out


def size_of(a):
    return int(np.searchsorted(SIZES, abs(a), side="right"))


def _curves(slot, x, u, now):
    """{slot: [the spread of what was left, along the day's own direction, for each size]}. A size with too few days has the next
    smaller one's; the smallest, the whole hour's."""
    v, a, out = u * np.where(x < 0, -1.0, 1.0), np.searchsorted(SIZES, np.abs(x), side="right"), {}
    for s in np.unique(slot[now]):
        here = now & (slot == s)
        last, out[int(s)] = np.percentile(v[here], QS), []
        for k in range(len(SIZES) + 1):
            mine = here & (a == k)
            last = np.percentile(v[mine], QS) if mine.sum() >= MIN_ROWS else last
            out[int(s)].append(last)
    return out


def chance(curve, a):
    """The share of days that end on the side on which the stock stands, a usual days away from yesterday's close."""
    return 1 - float(np.interp(-a, curve, np.array(QS) / 100))


def _grade(rows):
    """One market, month by month: (said, came true, slot, inside the range) of every row of a watched stock."""
    slot, day, watch, x, u = (np.array([r[k] for r in rows]) for k in (1, 2, 4, 5, 6))
    month = np.array([date.fromordinal(int(d)).year * 12 + date.fromordinal(int(d)).month for d in day])
    said, true, slots, inside, days = [], [], [], [], set()
    for q in np.unique(month):
        past = month < q
        known = [s for s in np.unique(slot) if (past & (slot == s)).sum() >= FIRST_ROWS]
        now = (month == q) & watch & np.isin(slot, known)
        if not now.any():
            continue
        curves = _curves(slot, x, u, past & np.isin(slot, known))
        for i in np.where(now)[0]:
            a, sign = abs(x[i]), -1.0 if x[i] < 0 else 1.0
            curve = curves[int(slot[i])][size_of(a)]
            v, end = u[i] * sign, (1 + x[i] * 0.01) * (1 + u[i] * 0.01) - 1
            said.append(chance(curve, a))
            true.append(end * sign > 0)
            slots.append(int(slot[i]))
            inside.append(curve[QS.index(10.0)] <= v <= curve[QS.index(90.0)])
            days.add(int(day[i]))
    return np.array(said), np.array(true), np.array(slots), np.array(inside), len(days)


def study(session, bars, skip=None):
    """{market: {"m": the minute of each slot, "q": its curves, "bins": [[said, came true, n]], "hold": {slot: [inside, n]}, "n", "days",
    "ok": may the chance be shown, "okHold": and the two prices}} for the markets there is enough of, or None."""
    rows, out = day_rows(session, bars, skip), {}
    for m in ("ta", "us"):
        mine = [r for r in rows if r[0] == m]
        if len(mine) < FIRST_ROWS:
            continue
        said, true, slots, inside, days = _grade(mine)
        if not len(said):
            continue
        slot, x, u = (np.array([r[k] for r in mine]) for k in (1, 5, 6))
        full = [s for s in np.unique(slot) if (slot == s).sum() >= FIRST_ROWS]
        curves = _curves(slot, x, u, np.isin(slot, full))
        bins = []
        for lo, hi in zip(BINS, BINS[1:]):
            s = (said * 100 >= lo) & (said * 100 < hi + (hi == 100)) if lo > 50 else said * 100 < hi
            if s.any():
                bins.append([round(100 * float(said[s].mean()), 1), round(100 * float(true[s].mean()), 1), int(s.sum())])
        hold = {int(s): [round(100 * float(inside[slots == s].mean()), 1), int((slots == s).sum())] for s in np.unique(slots)}
        brier = lambda p: float(np.mean((p - true) ** 2))
        out[m] = {"qs": list(QS), "sizes": list(SIZES), "end": ENDS[m], "auction": m == "ta", "m": [minute(m, int(s)) for s in full], "q": [[[round(float(y), 3) for y in c] for c in curves[int(s)]] for s in full],
                  "bins": bins, "hold": hold, "n": len(said), "days": days,
                  "right": {int(s): round(100 * float(np.mean((said[slots == s] >= 0.5) == true[slots == s])), 1) for s in np.unique(slots)},
                  "brier": [round(brier(said), 4), round(brier(np.full(len(said), float(true.mean()))), 4)],
                  "ok": bool(days >= DAYS_MIN and all(abs(a - b) <= OFF for a, b, n in bins if n >= BIN_MIN)),
                  "okHold": bool(days >= DAYS_MIN and all(HOLD[0] <= a <= HOLD[1] for a, n in hold.values() if n >= BIN_MIN))}
    return out or None


STARTS = {"us": 570, "ta": 600}              # minute of the day at which trading opens


def minute(market, slot):
    """The minute of the day, by the exchange's clock, at which a slot stands: the open, then the end of each bar."""
    if slot == 0:
        return STARTS[market]
    return 570 + 60 * slot if market == "us" else 600 + 60 * slot


def curve_at(st, minute_now, size, end):
    """The curve of this minute: between the two hours around it. After the last of them it shrinks to nothing at the close (end) in New
    York; in Tel Aviv it stays as it is, for there the close is made in an auction, in the last minutes of the day."""
    at, q = st["m"], [np.array(c[size]) for c in st["q"]]
    if minute_now <= at[0]:
        return q[0]
    for k in range(len(at) - 1):
        if minute_now <= at[k + 1]:
            w = (minute_now - at[k]) / (at[k + 1] - at[k])
            return q[k] * (1 - w) + q[k + 1] * w
    left = float(minute_now < end) if st.get("auction") else max(0.0, (end - minute_now) / max(1, end - at[-1]))
    return q[-1] * left ** 0.5


def ahead(st, minute_now, move, vol, end):
    """What a stock that stands `move` percent from yesterday's close at this minute does until today's: {"up": the chance, in percent,
    that it ends above yesterday's close, "lo", "hi": between which 80 of 100 closes fall, in percent from yesterday's close}."""
    vol = max(float(vol), model.VOL_FLOOR)
    a, sign = abs(move) / vol, -1.0 if move < 0 else 1.0
    curve = curve_at(st, minute_now, size_of(a), end)
    same = 1 - float(np.interp(-a, curve, np.array(QS) / 100)) if curve[-1] > curve[0] else 1.0
    ends = sorted(sign * curve[QS.index(q)] * vol for q in (10.0, 90.0))
    at = lambda left: ((1 + move / 100) * (1 + left / 100) - 1) * 100
    return {"up": round(100 * (same if sign > 0 else 1 - same), 1), "lo": round(at(ends[0]), 2), "hi": round(at(ends[1]), 2)}


# ---- what was said at the summaries of a day, and how it turned out -----------------------------------------------
KEEP, LEAST_SAID = 900, 30


def record(book, rows):
    """Take in what is said now: [{"d": day, "s": stock id, "t": the hour of the summary, "mv", "up", "lo", "hi"}], once an hour."""
    have = {(r["d"], r["s"], r["t"]) for r in (book or {}).get("rows") or []}
    return dict(book or {}, rows=(((book or {}).get("rows") or []) + [r for r in rows if (r["d"], r["s"], r["t"]) not in have])[-KEEP:])


def grade(book, sid, closes, settled):
    """Judge this stock's open rows by the day's close. closes: [(time, close)], dividends taken out; settled: may a day's close be read already?"""
    at, n = {t.date().isoformat(): i for i, (t, _) in enumerate(closes)}, 0
    for r in (book or {}).get("rows") or []:
        i = at.get(r["d"]) if r["s"] == sid and "c" not in r else None
        if i and settled(r["d"]):
            r["c"] = round((closes[i][1] / closes[i - 1][1] - 1) * 100, 2)
            r["ok"] = (r["c"] > 0) == (r["up"] >= 50)
            if "lo" in r:
                r["in"] = r["lo"] <= r["c"] <= r["hi"]
            n += 1
    return n


def score(book):
    """Of what was said: {"n", "ok": ended on the likelier side, "said": the chance given to that side on average, "inN", "in": how many
    were given with two prices, and ended between them}."""
    done = [r for r in (book or {}).get("rows") or [] if "ok" in r]
    return {"n": len(done), "ok": sum(r["ok"] for r in done), "inN": sum("in" in r for r in done), "in": sum(bool(r.get("in")) for r in done),
            "said": round(float(np.mean([max(r["up"], 100 - r["up"]) for r in done])), 1) if done else None}


def words(up):
    """The chance in words: "84% לסיים בעלייה"."""
    p, way = (up, "בעלייה") if up >= 50 else (100 - up, "בירידה")
    return "סיכוי כמעט שווה לסיים בעלייה או בירידה" if p < 55 else f"סיכוי של {'יותר מ-95' if p > 95 else round(p)}% לסיים {way}"


def line(a, prices):
    """The same in one line, for the alert on a sharp move."""
    return f"⏱ מכאן ועד הסגירה: {words(a['up'])}" + (f", במחיר שבין {prices[0]} ל-{prices[1]}." if prices else ".")


NOTE = ("למניות שנסחרות עכשיו כתוב הסיכוי לסיים את היום מעל הסגירה הקודמת או מתחתיה, לפי שנתיים של ימי מסחר: איפה מניות עמדו בשעה הזאת ואיפה סיימו. "
        "זה מה שכבר נמצא במחיר, ולא סימן לקנות או למכור.")


def between(rows):
    """The two prices alone, where the chances were told already, or ""."""
    rows = [(name, two) for name, _, _, two in rows if two]
    return "\n".join(["⏱ <b>היכן צפויה הסגירה מכאן</b>", *[f"• <b>{name}</b>: בין {lo} ל-{hi}" for name, (lo, hi) in rows],
                      "<i>בערך 80 מכל 100 ימים כאלה הסתיימו בתוך הטווח.</i>"]) if rows else ""


def message(rows, pct):
    """A block for the summary: rows [(name, move, {"up", "lo", "hi"}, the two prices as text, or None)], or ""."""
    if not rows:
        return ""
    return "\n".join(["⏱ <b>איך היום צפוי להסתיים</b>", *[f"• <b>{name}</b> {pct(move)} עכשיו. {words(a['up'])}" + (f". סגירה צפויה בין {two[0]} ל-{two[1]}" if two else "") for name, move, a, two in rows],
                      "<i>מול הסגירה הקודמת, לפי שנתיים של ימי מסחר: איפה מניות עמדו בשעה הזאת ואיפה סיימו. זה מה שכבר נמצא במחיר, ולא סימן לקנות או למכור.</i>"])
