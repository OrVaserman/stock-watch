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
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
BARS = ROOT / "docs" / "bars.json"          # kept on the "research" branch, not in the site's data
ARCHIVE = ROOT / "docs" / "archive.json"
MODEL = ROOT / "docs" / "model.json"        # the fitted forecasting model and its walk-forward grades

BAR_PERIOD = "5y"
BARS_PER_SCAN = 25           # tickers refreshed in one scan at most, and
BARS_SECONDS = 40            # the time one scan may spend on it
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


def load(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def universe(stocks):
    """Every ticker whose bars are kept: [(ticker, role)], role is watch, bench or peer."""
    out, seen = [], set()
    for t, role in ([(s["ticker"], "watch") for s in stocks if s.get("ticker") and s.get("status") == "traded"]
                    + [(t, "bench") for t in BENCHMARKS] + [(t, "peer") for g in PEERS.values() for t in g]):
        if t not in seen:
            seen.add(t)
            out.append((t, role))
    return out


def fetch_daily(ticker):
    """Years of daily bars, adjusted for splits and dividends: {d, o, h, l, c, v} as parallel lists."""
    import yfinance as yf
    hist = yf.Ticker(ticker).history(period=BAR_PERIOD, interval="1d", auto_adjust=True)
    hist = hist.dropna(subset=["Close"])
    r = lambda col: [round(float(x), 4) for x in hist[col].tolist()]
    return {"d": [i.date().isoformat() for i in hist.index], "o": r("Open"), "h": r("High"), "l": r("Low"),
            "c": r("Close"), "v": [int(x) if x == x else 0 for x in hist["Volume"].tolist()]}


def refresh_bars(bars, tickers, today, fetch=fetch_daily, per_scan=BARS_PER_SCAN):
    """Bring a few tickers up to date: the ones never fetched first, then the stalest. Returns how many."""
    book = bars.setdefault("t", {})
    for t in list(book):
        if t not in dict(tickers):
            del book[t]                         # a stock that left the watchlist
    due = sorted((t for t, _ in tickers if book.get(t, {}).get("asof") != today),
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
        if got and len(got["d"]) >= 30:
            book[t] = dict(got, asof=today, role=dict(tickers)[t])
            done += 1
        elif t in book:
            book[t]["asof"] = today             # keep what we have; try again tomorrow
        else:
            book[t] = {"d": [], "o": [], "h": [], "l": [], "c": [], "v": [], "asof": today, "role": dict(tickers)[t],
                       "err": True}
    bars["v"] = 1
    return done


ARCHIVE_FIELDS = ("id", "stockId", "at", "foundAt", "type", "rule", "dir", "weight", "size", "horizon", "quality",
                  "source", "via", "classifiedBy", "effects", "label", "kind", "subject")


def archive_events(archive, events):
    """Add events the archive has not seen. The live list forgets after a few hundred; this one does not,
    so replays and event studies have real news to work with. Returns how many were added."""
    rows = archive.setdefault("events", [])
    known = archive.get("_ids")
    if known is None:
        known = archive["_ids"] = {e["id"] for e in rows}
    added = 0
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


def step(stocks, events, ciks, now, fetch_bars=fetch_daily, fetch_recent=None, il_date=None):
    """One scan's share of the collecting. Returns a short status for the site and the log."""
    today = il_date or now.date().isoformat()
    bars = load(BARS, {"v": 1, "t": {}})
    archive = load(ARCHIVE, {"v": 1, "events": []})
    tickers = universe(stocks)
    n_bars = refresh_bars(bars, tickers, today, fetch_bars)
    n_ev = archive_events(archive, [e for e in events if e.get("classifiedBy")])
    n_sec = refresh_sec(archive, ciks or {}, today, fetch_recent) if fetch_recent else 0
    archive.pop("_ids", None)
    if n_bars or not BARS.exists():
        save(BARS, bars)
    if n_ev or n_sec or not ARCHIVE.exists():
        save(ARCHIVE, archive)
    news = news_study(archive["events"], bars["t"], {s["id"]: s["ticker"] for s in stocks if s.get("ticker")})
    have = [t for t, b in bars["t"].items() if b.get("d")]
    rows = sum(len(bars["t"][t]["d"]) for t in have)
    ev = archive["events"]
    return {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tickers": len(have), "wanted": len(tickers),
            "stockDays": rows, "firstBar": min((bars["t"][t]["d"][0] for t in have), default=None),
            "events": len(ev), "firstEvent": min((e["at"] for e in ev), default=None), "news": news,
            "secCompanies": len(archive.get("sec", {})), "secFilings": sum(len(v["f"]) for v in archive.get("sec", {}).values())}
