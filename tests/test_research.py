"""Checks for the evidence collection. Run: python tests/test_research.py"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
import research  # noqa: E402

tmp = Path(tempfile.mkdtemp())
research.BARS, research.ARCHIVE = tmp / "bars.json", tmp / "archive.json"
STOCKS = [{"id": "amd", "ticker": "AMD", "status": "traded"}, {"id": "poli", "ticker": "POLI.TA", "status": "traded"},
          {"id": "iai", "ticker": None, "status": "ipo"}]


def bars(n=60):
    return {"d": [f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(n)], "o": [1.0] * n, "h": [1.0] * n,
            "l": [1.0] * n, "c": [1.0] * n, "v": [5] * n}


def main():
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

    # one scan's step writes both files and reports what there is
    info = research.step(STOCKS, ev, {"AMD": 2488}, datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc), lambda t: bars(), get)
    assert research.BARS.exists() and research.ARCHIVE.exists()
    assert info["tickers"] == research.BARS_PER_SCAN and info["events"] == 1 and info["secCompanies"] == 1 and info["stockDays"] == 60 * research.BARS_PER_SCAN
    assert "_ids" not in research.load(research.ARCHIVE, {})
    print("research: all checks passed")


if __name__ == "__main__":
    main()
