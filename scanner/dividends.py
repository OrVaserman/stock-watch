"""Dividends, and the price drop that is not a loss.

On its ex-dividend day a stock trades for the first time without its dividend. The price opens lower by about that sum,
which goes to whoever held the stock at the close before, so the exchange measures the day's change from the last close
less the dividend. The bot measured it from the last close itself. On Dec 25 2026 Aryt traded without 2.08 of its 13.02
shekels and rose 2.5%. The bot rang "down 14.7%, no reason found", counted its own forecast of a fall as right, and took
1,200 shekels off the paper account.

Here: what the price source says about a stock's dividends, its price history with them taken out, and what to tell the
owner. Splits need nothing: the source's prices are already adjusted for them.
"""
import bisect
import re
from datetime import date, timedelta

MAX_SHARE = 0.6          # a "dividend" of more than this part of the price is a mistake in the feed
SAME_DAYS = 4            # one dividend may come with two dates this close (the feed moves it when a day's bar is missing)
KEEP_DAYS = 150          # how long a dividend is remembered: longer than the price history the live scan reads
EVE_SHARE = 0.5          # percent of the price from which the owner is told the day before,
NOTE_SHARE = 2.0         # and from which the drop itself is explained on the day
UNIT_JUMP = (60, 170)    # a one-day jump of this many times is the feed changing between agorot and shekels


def day_of(t):
    return t.date().isoformat()


def read(ticker, hist):
    """{ex-dividend day: amount} from the source's answer to the last request for daily prices, in the unit of the
    prices. The library's own column puts a dividend on the row before when that day's bar is missing (Tel Aviv's
    Sundays, or a session the feed has not finished), so its list with the true dates is read when it is there."""
    try:
        got = ticker._lazy_load_price_history()._dividends
        got = got["Dividends"] if getattr(got, "ndim", 1) == 2 else got
        rows = [(day_of(t), float(a)) for t, a in got.items()]
    except Exception:
        rows = [(day_of(t), float(a)) for t, a in hist["Dividends"].items()] if "Dividends" in hist else []
    return {d: a for d, a in rows if a > 0}


def merge(known, got, today):
    """What is known of a stock's dividends after another answer from the source: {day: amount}. One that was seen
    stays when an answer comes without it, or the same day's drop would be reported after all. The latest figure
    wins, the first date stays."""
    out = {d: a for d, a in (known or {}).items()}
    for d, a in sorted((got or {}).items()):
        near = [k for k in out if abs((date.fromisoformat(k) - date.fromisoformat(d)).days) <= SAME_DAYS
                and abs(out[k] - a) <= 0.02 * a]
        out[near[0] if near else d] = a
    first = (date.fromisoformat(today) - timedelta(days=KEEP_DAYS)).isoformat()
    return {d: round(a, 6) for d, a in sorted(out.items()) if d >= first}


def with_announced(divs, coming, bar):
    """The dividends with the one the company's page announced, once its day has come (bar: the last session) and
    while the price feed does not list it yet. coming: announced()'s answer."""
    if not coming or not coming.get("a") or coming["d"] > bar:
        return divs
    first = (date.fromisoformat(bar) - timedelta(days=KEEP_DAYS)).isoformat()
    if coming["d"] < first or any(abs((date.fromisoformat(d) - date.fromisoformat(coming["d"])).days) <= SAME_DAYS for d in divs):
        return divs
    return dict(divs, **{coming["d"]: coming["a"]})


def same_unit(closes):
    """Closes in one unit throughout. In May 2026 the feed changed Next Vision from shekels to agorot in the middle of
    its history: 285.1 one day and 29,250 the next."""
    out = list(closes)
    for i in range(len(out) - 1, 0, -1):
        a, b = out[i - 1][1], out[i][1]
        if a > 0 and b > 0 and (UNIT_JUMP[0] <= b / a <= UNIT_JUMP[1] or UNIT_JUMP[0] <= a / b <= UNIT_JUMP[1]):
            f = 100.0 if b > a else 0.01
            out[:i] = [(t, c * f) for t, c in out[:i]]
    return out


def adjust(closes, divs):
    """The closes with every dividend taken out: the prices before an ex-dividend day are scaled so that the day's
    change is the exchange's own, price / (last close - dividend). closes: [(time, close)], oldest first; divs: {day:
    amount}, in the same unit. Returns (closes, [{"d": the day, "bar": the first session without it, "a": amount,
    "prev": the close before, "k": the scale}]). A dividend still ahead, or older than the history, changes nothing."""
    days, exs = [day_of(t) for t, _ in closes], []
    for d in sorted(divs or {}):
        i = bisect.bisect_left(days, d)
        if 0 < i < len(days):
            prev, a = closes[i - 1][1], divs[d]
            if prev > 0 and 0 < a < MAX_SHARE * prev:
                exs.append({"d": d, "bar": days[i], "a": a, "prev": prev, "k": 1 - a / prev})
    if not exs:
        return list(closes), []
    return [(t, c * factor(exs, d)) for (t, c), d in zip(closes, days)], exs


def factor(exs, day):
    """What a price of that day is multiplied by to be compared with today's: every dividend since is taken out."""
    k = 1.0
    for x in exs:
        if x["bar"] > day:
            k *= x["k"]
    return k


def on_last_bar(closes, exs):
    """The dividend the latest session is the first without: {"d", "a", "prev" (the close before), "raw" (the change
    that shows when the dividend is ignored, in percent), "y" (the dividend, in percent of that close)}, or None."""
    if len(closes) < 2:
        return None
    bar, prev = day_of(closes[-1][0]), closes[-2][1]
    a = sum(x["a"] for x in exs if x["bar"] == bar)
    if not a:
        return None
    return {"d": bar, "a": round(a, 4), "prev": round(prev, 4), "raw": round((closes[-1][1] / prev - 1) * 100, 2),
            "y": round(100 * a / prev, 1)}


def announced(info, price=None):
    """The next dividend, or the latest, as the company's page shows it: {"d": ex-dividend day, "a": amount a share or
    None}, or None. The page gives Tel Aviv amounts in shekels, and the prices in agorot; price: in shekels."""
    out = None
    for x in (info or {}).get("corporateActions") or []:
        try:
            m = x["meta"]
            if m["eventType"] != "DIVIDEND":
                continue
            # midnight on the exchange's own clock: the nearest midnight in UTC has the right date
            d = (date(1970, 1, 1) + timedelta(days=(int(m["dateEpochMs"]) // 1000 + 43200) // 86400)).isoformat()
            a = float(m["amount"])
        except (KeyError, TypeError, ValueError):
            continue
        if price and a >= MAX_SHARE * price:
            a /= 100
        if a > 0 and (not price or a < MAX_SHARE * price) and (not out or d > out["d"]):
            out = {"d": d, "a": round(a, 4)}
    try:
        d = (date(1970, 1, 1) + timedelta(days=int(info["exDividendDate"]) // 86400)).isoformat()
    except (KeyError, TypeError, ValueError):
        return out
    return out if out and out["d"] >= d else {"d": d, "a": None}


BIG_SHARE = 3.0          # percent of the company's value from which a dividend is news worth an alert
_DIV = r"(?<![א-ת])[ובלהמשכ]{0,3}די(?:ב|וו?)ידנד(?:ים)?"
_PAY = r"(?<![א-ת])[ושה]{0,2}(?:לחלק|תחלק|יחלק|מחלקת|מחלק|חילקה|חילק|חלוקת|חלוקה)(?![א-ת])"
_SUM = (r"(?:(?P<pre>NIS|ILS|USD|[$₪])\s?)?(?P<n>\d[\d,]*(?:\.\d+)?|(?<![א-ת])חצי|(?<![א-ת])רבע)\s?"
        r"(?P<u>מיליון|מיליארד|million|billion|mn\b|bn\b|[mb]\b)(?:\s?(?P<post>שקלים|שקל|ש[\"״]ח|₪|דולר|\$))?")
# the sum after the word ("לחלק עוד 212 מיליון שקל", "דיבידנד של כ-211.6 מיליון"), or before it ("a $60 million special dividend")
DECLARED_RE = [re.compile(rf"(?:{_DIV}|{_PAY}|\bdividends?\b)(?P<gap>[^.;:|]{{0,30}}?){_SUM}", re.I),
               re.compile(rf"{_SUM}(?P<gap>[^.;:|]{{0,16}}?)\bdividend", re.I)]
# a sum of something else that stands near the word: "a dividend after a profit of 50 million"
OTHER_SUM_RE = re.compile(r"רווח|שווי|הכנס|מכירות|הנפק|גיוס|צבר|הזמנ|חוב|השקע|אחרי|לאחר|profit|income|revenue|sales|earning|valu|"
                          r"buyback|repurchase|after|debt|offering", re.I)
TO_HOLDERS_RE = re.compile(rf"{_DIV}|בעלי ה?מניות|\bdividend", re.I)


def declared(title, cap, fx=None):
    """How large the dividend a headline names is, in percent of the company's value, or None when it names no sum.
    cap: (value, "₪" or "$"); fx: shekels per dollar."""
    if not cap or not TO_HOLDERS_RE.search(title or ""):
        return None
    for rx in DECLARED_RE:
        m = rx.search(title)
        if not m or OTHER_SUM_RE.search(m["gap"]):
            continue
        n = {"חצי": 0.5, "רבע": 0.25}.get(m["n"]) or float(m["n"].replace(",", ""))
        v = n * (1e9 if m["u"].lower() in ("מיליארד", "billion", "bn", "b") else 1e6)
        mark = (m["pre"] or m["post"] or "").upper()
        sign = "$" if mark in ("$", "USD", "דולר") else "₪" if mark else cap[1]
        if sign != cap[1]:
            v = v * (fx or 3.5) if cap[1] == "₪" else v / (fx or 3.5)
        share = 100 * v / cap[0]
        return share if 0 < share < 100 * MAX_SHARE else None
    return None


def session_before(day, closed=lambda d: False):
    """The last trading day before a day: Monday to Friday, less the days closed() names."""
    d = date.fromisoformat(day) - timedelta(days=1)
    while d.weekday() > 4 or closed(d):
        d -= timedelta(days=1)
    return d.isoformat()


# ---- what the owner is told ----------------------------------------------------------------------------------
# money: how an amount is written for this stock ("2.08 ₪"); pct: a signed percentage. Both come from scan.py.

WEEKDAY_HE = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")


def eve_block(name, a, y, day, today, money):
    """The day before: tomorrow's price will be lower by the dividend, and who gets it."""
    d = date.fromisoformat(day)
    when = "מחר" if (d - date.fromisoformat(today)).days == 1 else f"ביום {WEEKDAY_HE[d.weekday()]}, {d:%d.%m}"
    return (f"📅 <b>{name}</b>: יום האקס לדיבידנד {when}\n"
            f"הדיבידנד: {money(a)} למניה, {y:.1f}% מהמחיר.\n"
            f"💡 באותו בוקר המחיר צפוי להיפתח נמוך יותר בערך בסכום הזה. זו לא ירידה: מי שמחזיק במניה בסוף יום המסחר "
            f"שלפני כן יקבל את הדיבידנד (לפני מס), גם אם ימכור אחר כך.")


def note_block(name, ex, price, change, money, pct):
    """On the day: why trading apps show a fall that did not happen."""
    return (f"💵 <b>{name}</b>: נסחרת מהיום בלי הדיבידנד (יום האקס)\n"
            f"המחיר ירד מ-{money(ex['prev'])} ל-{money(price)}, אבל {money(ex['a'])} מזה הם הדיבידנד, שישולם למי שהחזיק "
            f"במניה בסגירה הקודמת.\n"
            f"📊 השינוי האמיתי היום: {pct(change)}. באפליקציית המסחר זה עלול להופיע כירידה של {pct(ex['raw'])}.")


def fix_block(name, ex, told, change, today, money, pct):
    """An alert on this move went out before the dividend was known: take it back."""
    when = "היום" if ex["d"] == today else "ביום המסחר האחרון"
    return (f"🔧 <b>{name}</b>: תיקון להתראה על תנועה של {pct(told)}\n"
            f"זאת לא הייתה ירידה. {when} המניה נסחרה לראשונה בלי דיבידנד של {money(ex['a'])} למניה (יום האקס), והוא "
            f"ישולם למי שהחזיק בה בסגירה שלפני כן.\n"
            f"📊 השינוי האמיתי: {pct(change)}.")


def move_line(ex, money):
    """Under an alert on a move that is sharp also without the dividend."""
    if ex.get("a"):
        return f"💵 השינוי הוא אחרי ניכוי דיבידנד של {money(ex['a'])} למניה, שירד מהמחיר (יום האקס)."
    return "💵 זה יום האקס לדיבידנד של המניה, והסכום עוד לא ידוע לבוט. חלק מהירידה, או כולה, הוא הדיבידנד."


def reason_he(ex, money):
    """The reason kept with the move, instead of "no reason found"."""
    return f"יום האקס: דיבידנד של {money(ex['a'])} למניה ירד מהמחיר"
