"""Checks for the evidence collection. Run: python tests/test_research.py"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
import research  # noqa: E402

tmp = Path(tempfile.mkdtemp())
research.BARS, research.ARCHIVE, research.HOURS = tmp / "bars.json", tmp / "archive.json", tmp / "hours.json"
STOCKS = [{"id": "amd", "ticker": "AMD", "status": "traded"}, {"id": "poli", "ticker": "POLI.TA", "status": "traded"},
          {"id": "iai", "ticker": None, "status": "ipo"}]


def bars(n=60):
    return {"d": [f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(n)], "o": [1.0] * n, "h": [1.0] * n,
            "l": [1.0] * n, "c": [1.0] * n, "v": [5] * n}


def files():
    """Whatever a scan puts in them, the files are written, and the page can read them."""
    import json
    import numpy as np
    odd = {"yes": np.bool_(True), "n": np.int64(7), "x": np.float32(1.5), "no": float("nan"), "far": np.float64("inf"), "row": np.array([1.0, np.nan]),
           "set": {"b", "a"}, "day": datetime(2027, 1, 2).date(), "deep": [{"t": (1, float("-inf"))}], "he": "מניה"}
    research.save(tmp / "odd.json", odd)
    text = (tmp / "odd.json").read_text(encoding="utf-8")
    strict = json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(AssertionError(c)))      # a browser refuses NaN and Infinity
    assert strict == {"yes": True, "n": 7, "x": 1.5, "no": None, "far": None, "row": [1.0, None], "set": ["a", "b"], "day": "2027-01-02", "deep": [{"t": [1, None]}], "he": "מניה"}, strict
    plain = {"a": [1, 2.5, None, True, "ש"], "b": {"c": {}}}
    assert research.to_json(plain) == json.dumps(plain, ensure_ascii=False, separators=(",", ":")) and "מניה" in text
    print("files: whatever is in them, they are saved")


def main():
    files()
    uni = research.universe(STOCKS)
    names = [t for t, _ in uni]
    assert names[:2] == ["AMD", "POLI.TA"] and "^GSPC" in names and "LMT" in names and len(names) == len(set(names))
    assert dict(uni)["AMD"] == "watch" and dict(uni)["^TA125.TA"] == "bench"

    # a few tickers a scan: never-fetched first, a failing one does not stop the rest, a day's work is not repeated
    calls = []
    def fetch(t):
        calls.append(t)
        if t == "POLI.TA":
            raise RuntimeError("feed down")
        return bars()
    book = {}
    assert research.refresh_bars(book, uni, "2026-12-12", fetch, per_scan=3) == 2 and calls == names[:3]
    assert book["t"]["POLI.TA"].get("err") and book["t"]["AMD"]["role"] == "watch"
    for _ in range(40):
        research.refresh_bars(book, uni, "2026-12-12", fetch, per_scan=3)
    n = len(calls)
    assert n == len(names), "each ticker once a day"
    research.refresh_bars(book, uni, "2026-12-12", fetch, per_scan=3)
    assert len(calls) == n
    book["t"]["POLI.TA"]["tried"] = "2026-12-12T00:00:00+00:00"           # or six hours later the same day: a stock just listed may have some by then
    research.refresh_bars(book, uni, "2026-12-12", fetch, per_scan=3)
    assert calls[n:] == ["POLI.TA"] and book["t"]["POLI.TA"]["tried"] > "2026-12-13"
    n += 1
    research.refresh_bars(book, uni, "2026-12-13", fetch, per_scan=3)
    assert len(calls) == n + 3 and calls[n] == "POLI.TA", "the one that failed is first in line the next day"
    research.refresh_bars(book, [("AMD", "watch")], "2026-12-13", fetch)
    assert list(book["t"]) == ["AMD"], "a stock that left the list is dropped"

    # the archive only grows, keeps what a replay needs, and never stores an event twice
    ev = [{"id": "a1", "stockId": "amd", "at": "2026-12-10T10:00:00Z", "foundAt": "2026-12-10T10:05:00Z", "rule": "contract",
           "dir": 1, "weight": 3, "quality": 0.9, "source": "Reuters", "via": "google", "classifiedBy": "model",
           "title": "AMD wins a contract " + "x" * 300, "summary": "long text not needed", "url": "https://x"}]
    arch = {}
    assert research.archive_events(arch, ev) == 1 and research.archive_events(arch, ev) == 0
    row = arch["events"][0]
    assert row["rule"] == "contract" and len(row["title"]) == 160 and "summary" not in row and "url" not in row
    arch.pop("_ids")
    assert research.archive_events(arch, ev + [dict(ev[0], id="a2")]) == 1 and len(arch["events"]) == 2

    # official filings: only the kinds that matter, oldest first, refreshed weekly, one company a scan
    recent = {"form": ["4", "8-K", "10-Q", "8-K"], "acceptanceDateTime": ["2026-11-01T21:00:00.000Z", "2026-11-03T21:05:10.000Z",
              "2026-08-05T20:10:00.000Z", ""], "filingDate": ["2026-11-01", "2026-11-03", "2026-08-05", "2025-02-04"],
              "items": ["", "2.02,9.01", "", "5.02"]}
    rows = research.sec_rows(recent)
    assert rows == [["2025-02-04T21:30:00Z", "8-K", "5.02"], ["2026-08-05T20:10:00Z", "10-Q", ""],
                    ["2026-11-03T21:05:10Z", "8-K", "2.02,9.01"]], rows
    asked = []
    get = lambda cik: asked.append(cik) or recent
    assert research.refresh_sec(arch, {"AMD": 2488, "PLTR": 1321655}, "2026-12-12", get) == 1 and asked == [2488]
    assert research.refresh_sec(arch, {"AMD": 2488, "PLTR": 1321655}, "2026-12-12", get) == 1 and asked == [2488, 1321655]
    assert research.refresh_sec(arch, {"AMD": 2488, "PLTR": 1321655}, "2026-12-14", get) == 0
    assert research.refresh_sec(arch, {"AMD": 2488, "PLTR": 1321655}, "2026-12-20", get) == 1

    # the event study: the announcement day and the following session are measured apart, against the market
    from datetime import date, timedelta
    days = [d.isoformat() for d in (date(2026, 10, 1) + timedelta(days=i) for i in range(63)) if d.weekday() < 5]
    px = [100.0] * len(days)
    k = days.index("2026-11-10")
    for j in range(k, len(days)):
        px[j] = 104.0 if j == k else 105.04            # +4% on the day of the news, +1% the day after, then nothing
    book = {"AMD": {"d": days, "c": px}, "^GSPC": {"d": days, "c": [50.0] * len(days)}}
    mk = lambda i, at, d, by="model", kind="contract": {"id": i, "stockId": "amd", "at": at, "rule": kind, "dir": d, "classifiedBy": by}
    evs = [mk("n1", "2026-11-10T14:00:00Z", 1),          # during the session of the 10th
           mk("n2", "2026-11-10T15:00:00Z", 1),          # the same story from another outlet: counted once
           mk("n3", "2026-11-10T22:30:00Z", -1, "rules", "analyst"),   # after the close: its day is the 11th
           mk("n4", "2026-11-12T10:00:00Z", 0, "model", "statement")]  # no direction: size only
    ns = research.news_study(evs, book, {"amd": "AMD"})
    assert ns["stories"] == 3 and ns["byType"]["contract"] == {"n": 1, "dir": 1, "hit": 1, "opp": 0, "sum": 4.0, "abs": 4.0}, ns["byType"]
    assert ns["byTypeC"]["contract"]["hit"] == 1 and abs(ns["byTypeC"]["contract"]["sum"] - 1.0) < 1e-6
    assert ns["byType"]["analyst"]["opp"] == 1 and ns["byTypeC"]["analyst"]["hit"] == 0 and ns["byTypeC"]["analyst"]["opp"] == 0
    assert ns["byType"]["statement"]["dir"] == 0 and ns["announce"] == {"dir": 2, "hit": 1, "opp": 1, "rate": 50.0}
    assert ns["follow"]["hit"] == 1 and ns["byReader"]["rules"]["n"] == 1 and ns["first"] == "2026-11-10T14:00:00Z"
    assert ns["followDays"] == 2 and ns["byViaC"]["live"]["dir"] == 2, "evidence is counted in sessions, and old headlines apart"
    assert research.news_study([dict(evs[0], via="backfill")], book, {"amd": "AMD"})["byViaC"]["backfill"]["hit"] == 1
    # Tel Aviv's short Friday: news at 15:00 on a Friday came after the close, so its day is Monday
    tdays = days
    tpx = [10.0] * len(tdays)
    fri, mon = tdays.index("2026-11-13"), tdays.index("2026-11-16")
    for j in range(fri, len(tdays)):
        tpx[j] = 10.5 if j < mon else 10.5 * 1.02      # +5% on Friday (before the news), +2% on Monday
    tbook = {"POLI.TA": {"d": tdays, "c": tpx}, "^TA125.TA": {"d": tdays, "c": [50.0] * len(tdays)}}
    tev = {"id": "t1", "stockId": "poli", "at": "2026-11-13T13:00:00Z", "rule": "contract", "dir": 1, "classifiedBy": "model"}
    tn = research.news_study([tev], tbook, {"poli": "POLI.TA"})
    assert abs(tn["byType"]["contract"]["sum"] - 2.0) < 1e-6, ("Friday's own rise came before the news", tn["byType"])
    thu = dict(tev, at="2026-11-12T13:00:00Z")           # 15:00 on a Thursday is still inside the session
    assert abs(research.news_study([thu], tbook, {"poli": "POLI.TA"})["byType"]["contract"]["sum"]) < 1e-6
    nk = research.news_study([dict(evs[0], kind="fact"), dict(evs[2], kind="opinion")], book, {"amd": "AMD"})
    assert nk["byKind"]["fact"]["hit"] == 1 and nk["byKindC"]["fact"]["hit"] == 1 and nk["byKind"]["opinion"]["opp"] == 1, nk["byKind"]
    assert ns["byKind"] == {} and ns["byKindC"] == {}, "headlines read before the model named their kind are not counted by kind"

    # one scan's step writes both files and reports what there is
    info = research.step(STOCKS, ev, {"AMD": 2488}, datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc), lambda t: bars(), get)
    assert research.BARS.exists() and research.ARCHIVE.exists()
    assert info["tickers"] == research.BARS_PER_SCAN and info["events"] == 1 and info["secCompanies"] == 1 and info["stockDays"] == 60 * research.BARS_PER_SCAN
    assert "_ids" not in research.load(research.ARCHIVE, {})
    # what is kept from before a clock was put right is mended once for each version, and saved though nothing else is new
    times = []
    for version in (1, 1, 2):
        research.step(STOCKS, [], {}, datetime(2026, 12, 12, 19, 15, tzinfo=timezone.utc), lambda t: bars(), None, mend=(version, lambda rows: times.append(len(rows)) or rows[0].update(at="2026-12-12T00:00:00Z")))
    assert times == [1, 1] and research.load(research.ARCHIVE, {})["clockV"] == 2 and research.load(research.ARCHIVE, {})["events"][0]["at"] == "2026-12-12T00:00:00Z", times
    memory_checks()
    hours_checks(uni)
    print("research: all checks passed")


def hours_checks(uni):
    """Prices outside regular hours: which part of the day a price belongs to, and a few tickers a scan."""
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    at = lambda d, h, m=0: datetime(2026, 12, d, h, m, tzinfo=ny)
    day = [(at(21, 4), 99.0), (at(21, 9), 101.0), (at(21, 9, 30), 102.0), (at(21, 15, 30), 104.0), (at(21, 16), 105.0),
           (at(21, 19), 106.5), (at(22, 8), 107.0)]
    none = [None] * 4
    whole = [104.0, [105.0, None, None, 106.5], [99.0, None, None, None, None, 101.0]]
    assert research.outside_rows(day) == {"2026-12-21": whole, "2026-12-22": [None, none, [None, None, None, None, 107.0, None]]}
    assert research.outside_rows([(datetime(2026, 12, 21, 20, 30, tzinfo=timezone.utc), 5.0)]) == {"2026-12-21": [5.0, none, [None] * 6]}   # any clock
    short = [(at(24, 9), 1.0), (at(24, 12, 30), 2.0), (at(24, 13), 3.0), (at(24, 16), 4.0), (at(24, 18), 9.0)]     # it closes at 13:00
    assert research.outside_rows(short) == {"2026-12-24": [2.0, [3.0, None, None, 4.0], [None] * 5 + [1.0]]}
    sunday = research.outside_rows([(at(20, 22), 50.0), (at(21, 2), 51.0), (at(20, 12), 9.0)])      # the overnight session, from Sunday
    assert sunday == {"2026-12-20": [None, none, [None] * 6, [None] * 6 + [50.0, None]], "2026-12-21": [None, none, [None] * 6, [None, None, 51.0] + [None] * 5]}, sunday
    calls, down = [], {"NVDA"}

    def fetch(t, first):
        calls.append((t, first))
        if t in down:
            raise RuntimeError("feed down")
        return day
    book = {"v": 1, "s": {"AMD": {"asof": "2026-12-22", "x": {"2026-12-21": [104.0, 106.5, 101.0]}}}}     # the first form: collected anew
    n = research.refresh_hours(book, uni, "2026-12-22", 20, fetch)
    assert n == research.HOURS_PER_SCAN == len(calls) and all(f for _, f in calls), "the first time, whatever the hour, with the whole history"
    while research.refresh_hours(book, uni, "2026-12-22", 20, fetch):
        pass
    got = [t for t, _ in calls]
    assert len(got) == len(set(got)) and {"AMD", "ESLT", "SPY", "ES=F", "ITA"} <= set(got), got
    assert not [t for t in got if t.endswith(".TA") or t.startswith("^") or t == "ILS=X"], got
    assert book["s"]["AMD"]["x"]["2026-12-21"] == whole and len(book["f"]["ES=F"]["x"]) == 6 and book["s"]["NVDA"]["x"] == {}
    calls.clear()
    assert research.refresh_hours(book, uni, "2026-12-23", 1, fetch) == 0, "New York's evening is not over yet"
    down.clear()
    day[-1] = (at(22, 8), 108.0)
    while research.refresh_hours(book, uni, "2026-12-23", 4, fetch):
        pass
    assert dict(calls)["AMD"] is False and dict(calls)["NVDA"] is True, "what failed is asked for whole again"
    assert book["s"]["AMD"]["x"]["2026-12-22"][2][4] == 108.0 and book["s"]["AMD"]["x"]["2026-12-21"][0] == 104.0
    research.refresh_hours(book, [("AMD", "watch")], "2026-12-23", 5, fetch)
    assert "LMT" not in book["s"] and {"AMD", "SPY", "QQQ"} == set(book["s"]), "a stock that left the list is dropped"
    # in a scan: only once the daily bars are in, and never both in one scan
    research.HOURS.unlink(missing_ok=True)
    now = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)
    seen = [research.step(STOCKS, [], {}, now, lambda t: bars(), None, "2026-12-23", fetch)["hours"]["tickers"] for _ in range(5)]
    assert seen[0] == 0 and seen[-1] > seen[-2] >= research.HOURS_PER_SCAN and research.HOURS.exists(), seen
    assert not research.session_path().exists(), "the hours of the session are collected in the night alone"

    # the regular session hour by hour, by the exchange's own clock: the price at the end of each bar
    il = ZoneInfo("Asia/Jerusalem")
    assert research.session_rows(day, "us") == {"2026-12-21": [102.0] + [None] * 5 + [104.0, None, None]}, "what comes before the open and after the close is not in it"
    assert research.session_rows(short, "us") == {"2026-12-24": [None, None, None, 2.0] + [None] * 5}
    tel = [(datetime(2026, 12, 20, h, 0, tzinfo=il), float(h)) for h in (8, 10, 17)] + [(datetime(2026, 12, 21, 7, 59, tzinfo=timezone.utc), 5.0)]
    assert research.session_rows(tel, "ta") == {"2026-12-20": [None, 10.0] + [None] * 6 + [17.0], "2026-12-21": [5.0] + [None] * 8}, "a Sunday was a session there until 2026"
    calls.clear()
    down.update({"NVDA"})
    book = {}
    while research.refresh_session(book, uni, "2026-12-23", fetch):
        pass
    got = [t for t, _ in calls]
    assert len(got) == len(set(got)) and {"AMD", "ESLT", "POLI.TA"} <= set(got) and all(f for _, f in calls) and not [t for t in got if t.startswith("^") or t in ("SPY", "ITA", "ILS=X")], got
    assert book["t"]["AMD"]["x"]["2026-12-21"][0] == 102.0 and book["t"]["NVDA"] == {"x": {}, "asof": "2026-12-23"}
    calls.clear()
    down.clear()
    assert research.refresh_session(book, uni, "2026-12-24", fetch) == 1 and calls == [("NVDA", True)], "what failed is asked for again the next night"
    calls.clear()
    assert research.refresh_session(book, uni, "2026-12-30", fetch) == research.SESSION_PER_SCAN and not any(f for _, f in calls), "the rest after a week, the last month alone"
    research.refresh_session(book, [("AMD", "watch")], "2026-12-30", fetch)
    assert set(book["t"]) == {"AMD"}
    night = datetime(2026, 12, 23, 23, 30, tzinfo=timezone.utc)
    for _ in range(12):
        research.step(STOCKS, [], {}, night, lambda t: bars(), None, "2026-12-24", fetch)
    kept = research.load(research.session_path(), {})
    assert kept["v"] == 1 and "AMD" in kept["t"] and research.SESSION_PER_SCAN <= len(kept["t"]) and kept["t"]["AMD"]["x"], kept.keys()


def memory_checks():
    """Similar past news: a story is called only from earlier stories, and the memory is promoted only by
    beating the habit going forward in time."""
    import random
    from datetime import date, timedelta
    rnd = random.Random(4)
    d0, ds, cs, c = date(2026, 1, 1), [], [], 100.0
    for i in range(300):
        day = d0 + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        ds.append(day.isoformat())
        c *= 1 + rnd.choice((-0.02, 0.0, 0.02))
        cs.append(c)
    book = {"AMD": {"d": ds, "c": cs}}
    # a contract story before the open on 40 sessions: the day after the story always jumps 3%
    evs = []
    for k in range(70, 70 + 40 * 2, 2):
        cs[k] = cs[k - 1] * 1.03
        evs.append({"stockId": "amd", "at": ds[k] + "T12:00:00Z", "rule": "contract", "dir": 1, "title": f"deal {k}"})
    m = research.event_memory(evs, book, {"amd": "AMD"})
    assert m["stories"] == 40, m["stories"]
    t = m["test"]
    assert t["n"] == 40 - research.MEMORY_MIN_OWN and t["hit"] == 100.0, t   # the first five teach, the rest are called
    assert t["sessions"] < research.MEMORY_PROMOTE_SESSIONS and not t["promoted"], "too few sessions to be trusted yet"
    got = research.memory_lookup(m, "amd", {"rule": "contract", "dir": 1})
    assert got["scope"] == "own" and got["call"] == "up" and got["n"] == 40 and got["examples"][0]["title"] == "deal 148"
    assert research.memory_lookup(m, "amd", {"rule": "legal", "dir": -1}) is None, "nothing similar: no memory"
    # a story after the New York open belongs to the next session
    late = research.event_memory([{"stockId": "amd", "at": ds[80] + "T15:00:00Z", "rule": "x", "dir": 0}], book, {"amd": "AMD"})
    only = list(late["examples"].values())[0][0]
    assert abs(only["x1"] - round((cs[81] / cs[80] - 1) * 100, 2)) < 1e-9, only


if __name__ == "__main__":
    main()
