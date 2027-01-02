"""Evidence for learning.

The daily forecasts give the bot about a dozen graded answers a day, which is far too little to learn from.
This module collects much more, from sources that are already dated and graded by the market itself:

- years of daily bars for the watched stocks, their market indices and a set of peer stocks,
- every news event the scanner ever classified (the live list keeps only the latest few hundred),
- the dated official filings of the US companies, going back years.

The studies and the forecasting model built on this evidence are in model.py. Nothing here talks to a
broker or changes a forecast by itself.
"""
import bisect
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import dividends
import net
import outside

ROOT = Path(__file__).resolve().parent.parent
BARS = ROOT / "docs" / "bars.json"          # kept on the "research" branch, not in the site's data
ARCHIVE = ROOT / "docs" / "archive.json"
MODEL = ROOT / "docs" / "model.json"        # the fitted forecasting model and its walk-forward grades
HOURS = ROOT / "docs" / "hours.json"        # what prices did outside regular trading hours

BAR_PERIOD = "5y"
BARS_V = 2                   # 2: dividends taken out by dividends.py; what an older version kept is fetched anew
BARS_PER_SCAN = 25           # tickers refreshed in one scan at most, and
BARS_SECONDS = 40            # the time one scan may spend on it
BARS_RETRY = 6               # hours until a ticker that never gave any is asked again; the others wait for the next day
ARCHIVE_MAX = 40000          # events kept; at the present pace that is most of a year
SEC_KEEP = ("8-K", "10-Q", "10-K", "S-1", "S-3", "S-3ASR", "424B5", "424B4", "SC 13D", "SC 13D/A", "6-K", "20-F")
SEC_REFRESH_DAYS = 7

# Indices and sector funds the stocks are compared with, and peers that are only used to learn from:
# effects such as "a jumpy stock stays jumpy" or "Tel Aviv follows last night's New York" are the same
# for similar stocks, and more stocks mean many more graded days.
BENCHMARKS = ["^GSPC", "^IXIC", "^TA125.TA", "^VIX", "ILS=X", "ITA", "SOXX", "XLF"]
PEERS = {
    "us": ["LMT", "RTX", "NOC", "GD", "LHX", "NVDA", "INTC", "MSFT", "GOOGL", "META", "JPM", "DAL", "UAL", "RKLB"],
    "ta": ["LUMI.TA", "DSCT.TA", "MZTF.TA", "FIBI.TA", "NICE.TA", "TEVA.TA", "ICL.TA", "AZRG.TA", "ESLT", "TSEM.TA",
           "BEZQ.TA", "ORA.TA"],
}


# The daily calls are made at 09:00 in Israel, hours after New York's evening trading ended and with the index
# futures still moving. How far that already tells the coming session needs hourly prices to be measured on.
HOURS_FUNDS = ["SPY", "QQQ"]                 # the market itself, before the open and after the close
FUTURES = ["ES=F", "NQ=F"]                   # trade nearly around the clock
HOURS_PER_SCAN, HOURS_SECONDS = 4, 20
HOURS_FROM = 4                               # Israel time: New York's evening session has ended by then
HOURS_V = 2                                  # 2: the price of every hour, not only the last one; collected anew


def load(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def plain(o):
    """What json does not know how to write, as something it does: numpy's values as Python's own, a set as a list, anything else
    as its text."""
    if hasattr(o, "tolist"):
        return o.tolist()
    return sorted(o, key=str) if isinstance(o, (set, frozenset)) else str(o)


def finite(o):
    """The same object with null in place of every number that is not one (NaN, infinity)."""
    if isinstance(o, dict):
        return {k: finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [finite(v) for v in o]
    o = o.tolist() if hasattr(o, "tolist") else o
    return finite(o) if isinstance(o, list) else None if isinstance(o, float) and not math.isfinite(o) else o


def to_json(obj, **how):
    """The text of a file. One value of an odd type must not keep a scan from saving what it did: unsaved, every scan after it
    would read the same headlines and send the same messages again (found on Jan 2 2027 in the nightly study, a yes or no of
    numpy's, hours before it would have happened). And the page cannot read NaN, which Python writes without a word."""
    how = {"ensure_ascii": False, "separators": (",", ":"), **how}
    try:
        return json.dumps(obj, default=plain, allow_nan=False, **how)
    except ValueError:
        return json.dumps(finite(obj), default=plain, **how)


def save(path, obj):
    Path(path).write_text(to_json(obj), encoding="utf-8")


def universe(stocks):
    """Every ticker whose bars are kept: [(ticker, role)], role is watch, bench or peer."""
    out, seen = [], set()
    for t, role in ([(s["ticker"], "watch") for s in stocks if s.get("ticker") and s.get("status") == "traded"]
                    + [(t, "bench") for t in BENCHMARKS] + [(t, "peer") for g in PEERS.values() for t in g]):
        if t not in seen:
            seen.add(t)
            out.append((t, role))
    return out


@net.boxed(45)
def fetch_daily(ticker):
    """Years of daily bars, adjusted for splits and dividends: {d, o, h, l, c, v} as parallel lists.

    The source's own adjusted prices are not used. In Tel Aviv it takes a dividend given in agorot for shekels, so its
    "adjusted" prices still held 99 hundredths of every dividend: Aryt's ex-dividend day of Aug 28 2026 was a fall of
    21.2% there, and 7.1% on the exchange. And Next Vision's prices change from shekels to agorot in May 2026."""
    import yfinance as yf
    tk = yf.Ticker(ticker)
    hist = tk.history(period=BAR_PERIOD, interval="1d", auto_adjust=False)
    divs = dividends.read(tk, hist)
    hist = hist.dropna(subset=["Close"])
    raw = [(t, float(c)) for t, c in hist["Close"].items()]
    level = dividends.same_unit(raw)                         # the closes in one unit
    whole, _ = dividends.adjust(level, divs)                 # and without the dividends
    k = [b / a if a else 1.0 for (_, a), (_, b) in zip(raw, whole)]
    r = lambda col: [round(float(x) * f, 4) for x, f in zip(hist[col].tolist(), k)]
    return {"d": [i.date().isoformat() for i in hist.index], "o": r("Open"), "h": r("High"), "l": r("Low"),
            "c": r("Close"), "v": [int(x) if x == x else 0 for x in hist["Volume"].tolist()]}


def refresh_bars(bars, tickers, today, fetch=fetch_daily, per_scan=BARS_PER_SCAN):
    """Bring a few tickers up to date: the ones never fetched first, then the stalest. Returns how many."""
    book = bars.setdefault("t", {})
    if bars.get("v") != BARS_V:                 # kept until its turn comes, but not counted as today's
        for b in book.values():
            b["asof"] = ""
    for t in list(book):
        if t not in dict(tickers):
            del book[t]                         # a stock that left the watchlist
    clock = datetime.now(timezone.utc)
    again = lambda b: b.get("err") and not b["d"] and (b.get("tried") or "") < (clock - timedelta(hours=BARS_RETRY)).isoformat()
    due = sorted((t for t, _ in tickers if book.get(t, {}).get("asof") != today or again(book[t])),
                 key=lambda t: (bool(book.get(t, {}).get("d")), book.get(t, {}).get("asof") or ""))
    done, started = 0, time.monotonic()
    for t in due[:per_scan]:
        if time.monotonic() - started > BARS_SECONDS:
            break
        try:
            got = fetch(t)
        except Exception as exc:                # one bad ticker must not stop the others
            print(f"[warn] bars {t}: {exc}")
            got = None
        if got and len(got["d"]) >= 20:          # a stock listed a month ago counts too (see model.OUT_YOUNG)
            book[t] = dict(got, asof=today, role=dict(tickers)[t])
            done += 1
        elif book.get(t, {}).get("d"):
            book[t]["asof"] = today             # keep what we have; try again tomorrow
        else:
            book[t] = {"d": [], "o": [], "h": [], "l": [], "c": [], "v": [], "asof": today, "role": dict(tickers)[t],
                       "err": True, "tried": clock.isoformat()}
    bars["v"] = BARS_V
    return done


@net.boxed(60)
def fetch_hours(ticker, first):
    """Hourly prices with the trading outside regular hours in them: two years the first time, then the last month."""
    import yfinance as yf
    hist = yf.Ticker(ticker).history(period="max" if first else "1mo", interval="1h", prepost=True, auto_adjust=False)
    return [(i.to_pydatetime(), float(c)) for i, c in hist["Close"].dropna().items()]


def outside_rows(bars):
    """Hourly bars of a New York stock as {date: [last regular price, [the evening's last price in each of the four
    hours after the close], [the morning's in each hour from 04:00 to 09:00, the last one up to the open]]}. Where the feed
    has the overnight session too (NYSE Arca trades from 21:00 to 04:00), a fourth list holds that date's prices in
    the hours 0, 1, 2, 3, 20, 21, 22 and 23."""
    out, ny = {}, MARKET_CLOSE["us"][0]
    for t, p in bars:
        z = t.astimezone(ny)
        m = z.hour * 60 + z.minute
        night = not 240 <= m < 1200
        if z.weekday() > 4 and not night:
            continue
        row = out.setdefault(z.date().isoformat(), [None, [None] * 4, [None] * 6])
        if night:
            if len(row) < 4:
                row.append([None] * 8)
            row[3][z.hour if z.hour < 4 else z.hour - 16] = round(p, 4)
            continue
        early = 16 - outside.close_hour(z.date())       # hours: a short day ends at 13:00, its evening at 17:00
        if 570 <= m < 960 - 60 * early:
            row[0] = round(p, 4)
        elif 960 - 60 * early <= m < 1200 - 60 * early:
            row[1][z.hour - 16 + early] = round(p, 4)
        elif m < 570:
            row[2][z.hour - 4] = round(p, 4)
    return out


def refresh_hours(book, tickers, today, hour, fetch=fetch_hours):
    """Bring a few tickers' prices outside regular hours up to date, the never fetched first. A later fetch
    replaces the days it covers, so a day seen while it was still trading is put right the next morning."""
    if book.get("v") != HOURS_V:
        book.clear()
    todo = [(t, "s") for t, _ in tickers if "." not in t and "=" not in t and not t.startswith("^")] + \
           [(t, "s") for t in HOURS_FUNDS] + [(t, "f") for t in FUTURES]
    for part in ("s", "f"):
        mine = book.setdefault(part, {})
        for t in [t for t in mine if (t, part) not in todo]:
            del mine[t]
    due = sorted(((t, p) for t, p in dict.fromkeys(todo)
                  if t not in book[p] or (book[p][t].get("asof") != today and hour >= HOURS_FROM)),
                 key=lambda x: (x[0] in book[x[1]], (book[x[1]].get(x[0]) or {}).get("asof") or ""))
    done, started = 0, time.monotonic()
    for t, part in due[:HOURS_PER_SCAN]:
        if time.monotonic() - started > HOURS_SECONDS:
            break
        rec = book[part].get(t) or {"x": {}}
        try:
            got = fetch(t, not rec["x"])
            rows = outside_rows(got) if part == "s" else {str(int(i.timestamp()) // 3600): round(p, 2) for i, p in got}
        except Exception as exc:                # one bad ticker must not stop the others
            print(f"[warn] hours {t}: {exc}")
            rows = {}
        rec["x"].update(rows)
        rec["asof"] = today                     # a failed one waits for tomorrow, like a daily bar
        book[part][t] = rec
        done += 1
    book["v"] = HOURS_V
    return done


# What a stock that stands so far from yesterday's close at this hour does until today's close (nowcast.py): the price at every hour of
# the regular session, in both markets, two years back. Kept apart from the hours outside it, and brought up to date once a week.
SESSION_PER_SCAN, SESSION_SECONDS, SESSION_DAYS = 6, 25, 7
SESSION_NIGHT = (1, 7)                       # Israel time: both markets are closed
SESSION_FROM = 9                             # the exchange's hour in which the first bar of a session begins; nine hours are kept


def session_path():
    return HOURS.with_name("session.json")   # on the research branch


def session_rows(bars, market):
    """Hourly bars as {date: [the price at the end of the bar that began in the hour 9, 10, ... 17 by the exchange's clock, or None]}."""
    zone, out = MARKET_CLOSE[market][0], {}
    for t, p in bars:
        z = t.astimezone(zone)
        if market == "us" and (z.weekday() > 4 or not 570 <= z.hour * 60 + z.minute < 60 * outside.close_hour(z.date())):
            continue
        if SESSION_FROM <= z.hour < SESSION_FROM + 9:
            out.setdefault(z.date().isoformat(), [None] * 9)[z.hour - SESSION_FROM] = round(p, 4)
    return out


def refresh_session(book, tickers, today, fetch=fetch_hours):
    """Bring a few tickers' hours of the regular session up to date: the never fetched first, then those not looked at for a week.
    Returns how many were asked for."""
    if book.get("v") != 1:
        book.clear()
        book.update(v=1, t={})
    want = {t for t, role in tickers if role in ("watch", "peer")}
    for t in [t for t in book["t"] if t not in want]:
        del book["t"][t]
    old = (datetime.fromisoformat(today) - timedelta(days=SESSION_DAYS)).date().isoformat()
    rec_of = lambda t: book["t"].get(t) or {}
    due = sorted((t for t in want if rec_of(t).get("asof", "") <= old or (not rec_of(t).get("x") and rec_of(t)["asof"] < today)), key=lambda t: (rec_of(t).get("asof", ""), t))
    done, started = 0, time.monotonic()
    for t in due[:SESSION_PER_SCAN]:
        if time.monotonic() - started > SESSION_SECONDS:
            break
        rec = book["t"].setdefault(t, {"x": {}})
        try:
            rec["x"].update(session_rows(fetch(t, not rec["x"]), "ta" if t.endswith(".TA") else "us"))
        except Exception as exc:                # one bad ticker must not stop the others
            print(f"[warn] session {t}: {exc}")
        rec["asof"] = today
        done += 1
    return done


ARCHIVE_FIELDS = ("id", "stockId", "at", "foundAt", "type", "rule", "dir", "weight", "size", "horizon", "quality",
                  "source", "via", "classifiedBy", "effects", "label", "kind", "subject", "lag", "past")


def archive_events(archive, events):
    """Add events the archive has not seen. The live list forgets after a few hundred; this one does not,
    so replays and event studies have real news to work with. A story found out to be an old one (past) is marked here
    too, with the weight it has since, and set back when that was a mistake: an analysis reads four months of this, and
    until Dec 31 2026 a second report of a resignation long undone kept its weight of 5 here. Returns how many were added
    or changed."""
    rows = archive.setdefault("events", [])
    known = archive.get("_ids")
    if known is None:
        known = archive["_ids"] = {e["id"] for e in rows}
    live, added = {e["id"]: e for e in events}, 0
    for row in rows:
        e = live.get(row["id"])
        if e and e.get("past") != row.get("past"):
            for k in ("past", "weight", "kind"):
                row.pop(k, None) if e.get(k) is None else row.update({k: e[k]})
            added += 1
    for e in events:
        if e["id"] in known:
            continue
        known.add(e["id"])
        row = {k: e[k] for k in ARCHIVE_FIELDS if e.get(k) is not None}
        row["title"] = (e.get("title") or "")[:160]
        rows.append(row)
        added += 1
    if len(rows) > ARCHIVE_MAX:
        del rows[:len(rows) - ARCHIVE_MAX]
        archive["_ids"] = {e["id"] for e in rows}
    archive["v"] = 1
    return added


def mark_old(archive, old):
    """Mark the rows that the live list no longer holds and that tell, under a new date, what is long known: old(row) gives its
    day, or "". The live list marks such a story only from the day the rule for it exists, and forgets within twelve days: on
    Jan 1 2027 three reports of December that Nvidia's chief resigned, back in office for a month by then, stood here as the
    weightiest facts there are. Returns how many."""
    n = 0
    for row in archive.get("events") or []:
        if row.get("past") or row.get("weight", 1) < 3 or row.get("rule") not in ("earnings", "ipo", "management"):
            continue
        day = old(row)
        if day:
            row.update(past=day, kind="recap", weight=2)
            n += 1
    return n


def sec_rows(recent):
    """The filings worth keeping from EDGAR's list: [[acceptance time, form, items]], oldest first."""
    out = []
    forms = recent.get("form", [])
    for i, form in enumerate(forms):
        if form not in SEC_KEEP:
            continue
        at = str((recent.get("acceptanceDateTime") or [""] * len(forms))[i] or "")
        if not at:
            at = (recent.get("filingDate") or [""] * len(forms))[i] + "T21:30:00.000Z"
        out.append([at[:19] + "Z", form, str((recent.get("items") or [""] * len(forms))[i] or "")])
    return sorted(out)


def refresh_sec(archive, ciks, today, fetch_recent, per_scan=1):
    """Years of dated filings for the US companies, one company a scan, refreshed weekly."""
    book = archive.setdefault("sec", {})
    due = [t for t in sorted(ciks) if not t.startswith("_")
           and (book.get(t, {}).get("asof") or "") < (datetime.fromisoformat(today) - timedelta(days=SEC_REFRESH_DAYS)).date().isoformat()]
    done = 0
    for t in due[:per_scan]:
        try:
            rows = sec_rows(fetch_recent(ciks[t]))
        except Exception as exc:
            print(f"[warn] sec history {t}: {exc}")
            rows = None
        if rows is not None:
            book[t] = {"asof": today, "f": rows}
            done += 1
    return done


INDEX = {"ta": "^TA125.TA", "us": "^GSPC"}
MARKET_CLOSE = {"ta": (ZoneInfo("Asia/Jerusalem"), 17, 25), "us": (ZoneInfo("America/New_York"), 16, 0)}
TA_FRIDAY_CLOSE = (13, 50)                # news after it on a Friday belongs to Monday's session
MOVE = 0.15                               # percent beyond the market that counts as the price having moved


def _tally(bucket, key, signed, move):
    b = bucket.setdefault(key, {"n": 0, "dir": 0, "hit": 0, "opp": 0, "sum": 0.0, "abs": 0.0})
    b["n"] += 1
    b["abs"] = round(b["abs"] + abs(move), 3)
    if signed is not None:
        b["dir"] += 1
        b["hit"] += int(signed > MOVE)
        b["opp"] += int(signed < -MOVE)
        b["sum"] = round(b["sum"] + signed, 3)


def news_study(events, book, ticker_of):
    """What prices did after every archived story, against the market: on the announcement day (from the
    close before the news to the first close after it) and, apart, in the session that followed. The second
    is the only part a forecast made after the news can still catch. One story counts once per stock, kind,
    direction and day, however many outlets carried it."""
    cache, seen = {}, set()
    out = {"byType": {}, "byTypeC": {}, "byReader": {}, "byReaderC": {}, "byViaC": {}, "byKind": {}, "byKindC": {},
           "stories": 0, "first": None}
    follow_days = set()

    def series(t):
        if t not in cache:
            b = book.get(t) or {}
            cache[t] = ([datetime.fromisoformat(d).toordinal() for d in b.get("d", [])], b.get("c", []),
                        dict(zip(b.get("d", []), b.get("c", []))))
        return cache[t]

    for e in events:
        t = ticker_of.get(e.get("stockId"))
        if not t or not e.get("at"):
            continue
        days, c, _ = series(t)
        if len(days) < 30:
            continue
        m = "ta" if t.endswith(".TA") else "us"
        tz, hh, mm = MARKET_CLOSE[m]              # by the market's own clock, so summer time does not shift a day
        at = datetime.fromisoformat(e["at"].replace("Z", "+00:00")).astimezone(tz)
        if m == "ta" and at.weekday() == 4:
            hh, mm = TA_FRIDAY_CLOSE              # Tel Aviv's short Friday (since January 2026)
        elif m == "us":
            hh = outside.close_hour(at.date())
        # the first session that closes after the news: today's if it came before the close, else the next
        i = bisect.bisect_left(days, at.date().toordinal() + (1 if (at.hour, at.minute) >= (hh, mm) else 0))
        if i < 1 or i >= len(days):
            continue
        idx = series(INDEX[m])[2]

        def move(a, b):
            r = (c[b] / c[a] - 1) * 100
            d0 = datetime.fromordinal(days[a]).date().isoformat()
            d1 = datetime.fromordinal(days[b]).date().isoformat()
            return r - ((idx[d1] / idx[d0] - 1) * 100 if idx.get(d0) and idx.get(d1) else 0.0)

        kind, d = e.get("rule") or "other", e.get("dir") or 0
        story = (e["stockId"], kind, d, days[i])
        if story in seen or abs(c[i] / c[i - 1] - 1) > 0.6:
            continue
        seen.add(story)
        out["stories"] += 1
        out["first"] = min(out["first"] or e["at"], e["at"])
        d1 = move(i - 1, i)
        reader = e.get("classifiedBy") or "?"
        _tally(out["byType"], kind, d * d1 if d else None, d1)
        _tally(out["byReader"], reader, d * d1 if d else None, d1)
        if e.get("kind"):       # a new fact, an opinion, a report of a move that already happened: do they differ?
            _tally(out["byKind"], e["kind"], d * d1 if d else None, d1)
        if i + 1 < len(days) and abs(c[i + 1] / c[i] - 1) <= 0.6:
            c1 = move(i, i + 1)
            _tally(out["byTypeC"], kind, d * c1 if d else None, c1)
            _tally(out["byReaderC"], reader, d * c1 if d else None, c1)
            # old headlines read today are kept apart: the reader may know how those stories ended
            _tally(out["byViaC"], "backfill" if e.get("via") == "backfill" else "live", d * c1 if d else None, c1)
            if e.get("kind"):
                _tally(out["byKindC"], e["kind"], d * c1 if d else None, c1)
            if d:
                follow_days.add(days[i + 1])
    out["followDays"] = len(follow_days)       # stocks move together: the evidence is counted in sessions
    for name, key in (("announce", "byType"), ("follow", "byTypeC")):
        hit = sum(v["hit"] for v in out[key].values())
        opp = sum(v["opp"] for v in out[key].values())
        out[name] = {"dir": sum(v["dir"] for v in out[key].values()), "hit": hit, "opp": opp,
                     "rate": round(100 * hit / (hit + opp), 1) if hit + opp else None}
    return out


MARKET_OPEN = {"ta": (ZoneInfo("Asia/Jerusalem"), 9, 59), "us": (ZoneInfo("America/New_York"), 9, 30)}
MEMORY_MIN_OWN = 5          # earlier cases of the same stock, kind and direction needed to speak from its own past
MEMORY_MIN_ALL = 8          # otherwise, cases of that kind and direction across all the stocks
MEMORY_PROMOTE_SESSIONS = 40  # sessions the memory must be tested on before it may make a call
MEMORY_EXAMPLES = 3


def _band(call, x, h=1):
    b = 0.5 if h == 1 else 1.0
    return x > b if call == "up" else x < -b if call == "down" else abs(x) <= 1.5 * h ** 0.5


def _mem_key(sid, e):
    return f"{sid}|{e.get('rule') or 'other'}|{e.get('dir') or 0}"


def memory_lookup(memory, sid, e):
    """What similar past news did to the price: the stock's own earlier cases of the same kind and direction
    when there are enough, otherwise the same kind and direction across all the stocks. None when too few."""
    t = (memory or {}).get("byKey") or {}
    own, every = t.get(_mem_key(sid, e)), t.get(_mem_key("*", e))
    got, scope = (own, "own") if own and own["n"] >= MEMORY_MIN_OWN else (every, "all") if every and every["n"] >= MEMORY_MIN_ALL else (None, None)
    if not got:
        return None
    rates = {c: got[c] / got["n"] for c in ("up", "down", "flat")}
    return dict(got, scope=scope, call=max(rates, key=rates.get), key=_mem_key(sid, e),
                examples=((memory.get("examples") or {}).get(_mem_key(sid, e)) or [])[:MEMORY_EXAMPLES])


def event_memory(events, book, ticker_of, seed=5):
    """The bot's memory of news: for every archived story, what the stock did in the first session that
    opened after it (the one a forecast can still catch) and over the five sessions from there. Grouped by
    stock, kind and direction, and tested the honest way: going forward in time, each story is called from
    the stories before it only, against the stock's habit on the same sessions. The memory may make a call
    only once it has beaten the habit, with the low end of its range above zero, over enough sessions."""
    from model import habit_one                    # numpy is only needed here
    rows, seen = [], set()
    cache = {}
    for e in sorted(events, key=lambda e: e.get("at") or ""):
        sid, t = e.get("stockId"), ticker_of.get(e.get("stockId"))
        if not t or not e.get("at"):
            continue
        if t not in cache:
            b = book.get(t) or {}
            cache[t] = (b.get("d", []), b.get("c", []))
        d, c = cache[t]
        if len(d) < 70:
            continue
        tz, hh, mm = MARKET_OPEN["ta" if t.endswith(".TA") else "us"]
        at = datetime.fromisoformat(e["at"].replace("Z", "+00:00")).astimezone(tz)
        day = at.date().isoformat()
        k = bisect.bisect_left(d, day) if (at.hour, at.minute) < (hh, mm) else bisect.bisect_right(d, day)
        if k < 61 or k >= len(d) or abs(c[k] / c[k - 1] - 1) > 0.6:
            continue
        story = (_mem_key(sid, e), d[k])
        if story in seen:
            continue
        seen.add(story)
        r = [(c[i] / c[i - 1] - 1) * 100 for i in range(k - 60, k)]
        rows.append({"sid": sid, "rule": e.get("rule") or "other", "dir": e.get("dir") or 0, "s": d[k],
                     "x1": (c[k] / c[k - 1] - 1) * 100,
                     "x5": (c[k + 4] / c[k - 1] - 1) * 100 if k + 4 < len(d) else None,
                     "hab": ("up", "down", "flat")[habit_one(r)], "title": (e.get("title") or "")[:140], "at": e["at"]})
    by, ex = {}, {}
    test = []
    sessions = sorted({r["s"] for r in rows})
    for s in sessions:
        today = [r for r in rows if r["s"] == s]
        mem = {"byKey": by}
        calls = {}
        for r in today:
            got = memory_lookup(mem, r["sid"], r)
            if got:
                calls.setdefault(r["sid"], []).append((got["n"], got["call"], r))
        for sid, lst in calls.items():
            n, call, r = max(lst, key=lambda z: z[0])     # the best-documented story of the day speaks
            test.append((s, _band(call, r["x1"]), _band(r["hab"], r["x1"])))
        for r in today:
            for key in (_mem_key(r["sid"], r), _mem_key("*", r)):
                b = by.setdefault(key, {"n": 0, "up": 0, "down": 0, "flat": 0, "sum1": 0.0, "n5": 0, "up5": 0, "down5": 0, "sum5": 0.0})
                b["n"] += 1
                for cc in ("up", "down", "flat"):
                    b[cc] += int(_band(cc, r["x1"]))
                b["sum1"] = round(b["sum1"] + r["x1"], 3)
                if r["x5"] is not None:
                    b["n5"] += 1
                    b["up5"] += int(r["x5"] > 1.0)
                    b["down5"] += int(r["x5"] < -1.0)
                    b["sum5"] = round(b["sum5"] + r["x5"], 3)
            ex.setdefault(_mem_key(r["sid"], r), []).insert(0, {"at": r["at"], "title": r["title"], "x1": round(r["x1"], 2),
                                                               "x5": round(r["x5"], 2) if r["x5"] is not None else None})
    for k in ex:
        del ex[k][MEMORY_EXAMPLES:]
    out = {"stories": len(rows), "byKey": by, "examples": ex, "test": {"n": len(test)}}
    if test:
        import numpy as np
        days = sorted({t[0] for t in test})
        gain = {}
        for s, a, h in test:
            gain.setdefault(s, []).append(a - h)
        rng = np.random.default_rng(seed)
        boot = []
        for _ in range(1000):
            v = [x for s in rng.choice(days, len(days)) for x in gain[s]]
            boot.append(100 * float(np.mean(v)))
        hit = round(100 * sum(t[1] for t in test) / len(test), 1)
        hab = round(100 * sum(t[2] for t in test) / len(test), 1)
        low, high = round(float(np.percentile(boot, 5)), 1), round(float(np.percentile(boot, 95)), 1)
        out["test"] = {"n": len(test), "sessions": len(days), "hit": hit, "habit": hab, "gainLow": low, "gainHigh": high,
                       "promoted": len(days) >= MEMORY_PROMOTE_SESSIONS and low > 0}
    return out


def step(stocks, events, ciks, now, fetch_bars=fetch_daily, fetch_recent=None, il_date=None, fetch_hourly=None, old=None, mend=None):
    """One scan's share of the collecting. Returns a short status for the site and the log. old: see mark_old. mend: (version, what
    puts right the times of headlines kept under an outlet's wrong clock), once for each version."""
    today = il_date or now.date().isoformat()
    bars = load(BARS, {"v": 1, "t": {}})
    archive = load(ARCHIVE, {"v": 1, "events": []})
    tickers = universe(stocks)
    n_bars = refresh_bars(bars, tickers, today, fetch_bars)
    hours, il_hour = load(HOURS, {}) if fetch_hourly else {}, now.astimezone(MARKET_CLOSE["ta"][0]).hour
    asked = refresh_hours(hours, tickers, today, il_hour, fetch_hourly) if fetch_hourly and not n_bars else 0
    if asked:
        save(HOURS, hours)                    # after the daily bars, so that one scan never carries both
    if fetch_hourly and not n_bars and not asked and SESSION_NIGHT[0] <= il_hour < SESSION_NIGHT[1]:
        session = load(session_path(), {})
        if refresh_session(session, tickers, today, fetch_hourly):
            save(session_path(), session)
    mended = bool(mend) and archive.get("clockV") != mend[0]
    if mended:
        mend[1](archive["events"])
        archive["clockV"] = mend[0]
    n_ev = archive_events(archive, [e for e in events if e.get("classifiedBy")]) + (mark_old(archive, old) if old else 0)
    n_sec = refresh_sec(archive, ciks or {}, today, fetch_recent) if fetch_recent else 0
    archive.pop("_ids", None)
    if n_bars or not BARS.exists():
        save(BARS, bars)
    if n_ev or n_sec or mended or not ARCHIVE.exists():
        save(ARCHIVE, archive)
    tick = {s["id"]: s["ticker"] for s in stocks if s.get("ticker")}
    news = news_study(archive["events"], bars["t"], tick)
    try:
        memory = event_memory(archive["events"], bars["t"], tick)
    except Exception as ex:                       # the memory is a study: it must never stop the collecting
        memory = {"error": str(ex)[:200]}
    have = [t for t, b in bars["t"].items() if b.get("d")]
    rows = sum(len(bars["t"][t]["d"]) for t in have)
    ev = archive["events"]
    return {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tickers": len(have), "wanted": len(tickers),
            "stockDays": rows, "firstBar": min((bars["t"][t]["d"][0] for t in have), default=None),
            "events": len(ev), "firstEvent": min((e["at"] for e in ev), default=None), "news": news, "memory": memory,
            "hours": {"tickers": sum(bool(r["x"]) for p in ("s", "f") for r in (hours.get(p) or {}).values()),
                      "days": sum(len(r["x"]) for r in (hours.get("s") or {}).values())},
            "secCompanies": len(archive.get("sec", {})), "secFilings": sum(len(v["f"]) for v in archive.get("sec", {}).values())}
