"""Evidence for learning.

The daily forecasts give the bot about a dozen graded answers a day, which is far too little to learn from.
This module collects much more, from sources that are already dated and graded by the market itself:

- years of daily bars for the watched stocks, their market indices and a set of peer stocks,
- every news event the scanner ever classified (the live list keeps only the latest few hundred),
- the dated official filings of the US companies, going back years.

The studies and the forecasting model built on this evidence are in model.py. Nothing here talks to a
broker or changes a forecast by itself.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
                  "source", "via", "classifiedBy", "effects", "label")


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
    have = [t for t, b in bars["t"].items() if b.get("d")]
    rows = sum(len(bars["t"][t]["d"]) for t in have)
    ev = archive["events"]
    return {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tickers": len(have), "wanted": len(tickers),
            "stockDays": rows, "firstBar": min((bars["t"][t]["d"][0] for t in have), default=None),
            "events": len(ev), "firstEvent": min((e["at"] for e in ev), default=None),
            "secCompanies": len(archive.get("sec", {})), "secFilings": sum(len(v["f"]) for v in archive.get("sec", {}).values())}
