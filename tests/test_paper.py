"""Checks for the paper-trading simulator. Run: python tests/test_paper.py"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
import paper  # noqa: E402

T0 = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)      # a Monday, 09:00 Israel time
STOCKS = [{"id": "amd", "name": "AMD", "currency": "USD", "traded": True},
          {"id": "poli", "name": "בנק הפועלים", "currency": "ILS", "traded": True},
          {"id": "anth", "name": "Anthropic", "currency": "USD", "traded": False}]


def q(p, t, cur):
    return {"p": p, "t": paper.iso(t), "cur": cur}


def fc(sid, d, conf, at):
    return {"id": f"{sid}-x", "stockId": sid, "dir": d, "confidence": conf, "horizonDays": 1, "at": paper.iso(at),
            "signal": "contract"}


def main():
    state, _ = paper.step(None, STOCKS, [], {}, 3.6, T0 - timedelta(hours=1))
    assert state["strategies"]["follow"]["cash"] == paper.START_CASH

    # forecast made at T0 from the price of T0: no fill on a price from before or at the decision
    f = [fc("amd", "up", 60, T0), fc("poli", "down", 70, T0)]
    state, _ = paper.step(state, STOCKS, f, {"amd": q(100, T0, "USD")}, 3.6, T0)
    assert "amd" not in state["strategies"]["follow"]["pos"], "filled at the decision's own price"

    # a fresh bar after the decision: buy
    t1 = T0 + timedelta(hours=7, minutes=35)       # US open
    state, _ = paper.step(state, STOCKS, f, {"amd": q(101, t1, "USD"), "poli": q(40, t1 - timedelta(hours=2), "ILS")},
                          3.6, t1)
    pos = state["strategies"]["follow"]["pos"]
    assert "amd" in pos and pos["amd"]["entry"] == 101 and pos["amd"]["qty"] == int(10000 / (101 * 3.6))
    assert "poli" not in pos, "traded on a stale price"
    assert "amd" not in state["strategies"]["confident"]["pos"], "60% is under the 62% bar"
    # a down call is not shorted in a long-only strategy, nor in Tel Aviv
    assert "poli" not in state["strategies"]["longshort"]["pos"]
    cash_after = state["strategies"]["follow"]["cash"]
    # the buy took its value and the bank's fee out of the cash, and the ledger says so
    buy = state["strategies"]["follow"]["ledger"][-1]
    assert buy["side"] == "buy" and buy["value"] == round(pos["amd"]["qty"] * 101 * 3.6, 2) and buy["fee"] >= 15 * 3.6
    assert cash_after == round(paper.START_CASH - buy["value"] - buy["fee"], 2) == buy["cash"]

    # the same scan again (a restart) changes nothing
    state, _ = paper.step(state, STOCKS, f, {"amd": q(101, t1 + timedelta(minutes=5), "USD")}, 3.6,
                          t1 + timedelta(minutes=5))
    assert state["strategies"]["follow"]["cash"] == cash_after, "bought twice"

    # buy and hold bought every traded stock with a fresh price, never the private one
    assert "anth" not in state["strategies"]["hold"]["pos"]
    assert "amd" in state["strategies"]["hold"]["pos"]
    t2 = T0 + timedelta(hours=3)
    state, _ = paper.step(state, STOCKS, f, {"poli": q(40, t2, "ILS")}, 3.6, t2)
    assert "poli" in state["strategies"]["hold"]["pos"] and state["strategies"]["hold"].get("bought")

    # next day the call turns flat: the follower sells, at a later price, and the trade is scored net of costs
    d2 = T0 + timedelta(days=1)
    f2 = f + [fc("amd", "flat", 45, d2)]
    t3 = d2 + timedelta(hours=8)
    state, closed = paper.step(state, STOCKS, f2, {"amd": q(104, t3, "USD")}, 3.6, t3)
    assert "amd" not in state["strategies"]["follow"]["pos"]
    tr = [t for t in closed if t["strategy"] == "follow"][0]
    assert tr["grossPct"] == round((104 / 101 - 1) * 100, 2)
    assert tr["net_bank"] < tr["net_cheap"] < tr["grossPct"], tr
    acct = state["strategies"]["follow"]
    assert tr["pnlIls"] == round(tr["exitIls"] - tr["valueIls"] - tr["feesIls"], 2)
    assert acct["cash"] == round(paper.START_CASH + tr["pnlIls"], 2), "all cash again: the start plus the trade's net result"
    # tax: a quarter of the year's net realized gain, accrued and shown apart from the cash
    assert acct["taxable"]["2026"] == tr["pnlIls"] and paper.tax_due(acct, 2026) == round(0.25 * tr["pnlIls"], 2)

    # a stop loss closes a position that falls 6%
    d3 = d2 + timedelta(days=1)
    f3 = f2 + [fc("amd", "up", 70, d3)]
    t4 = d3 + timedelta(hours=8)
    state, _ = paper.step(state, STOCKS, f3, {"amd": q(100, t4, "USD")}, 3.6, t4)
    assert "amd" in state["strategies"]["confident"]["pos"]
    t5 = t4 + timedelta(minutes=30)
    state, closed = paper.step(state, STOCKS, f3, {"amd": q(93, t5, "USD")}, 3.6, t5)
    assert "amd" not in state["strategies"]["confident"]["pos"], "stop did not fire"
    assert any(t["why"].startswith("עצירת") for t in closed)

    # long-short shorts a US stock on a confident down call, and the short gains when it falls
    d4 = d3 + timedelta(days=1)
    f4 = f3 + [fc("amd", "down", 66, d4)]
    t6 = d4 + timedelta(hours=8)
    state, _ = paper.step(state, STOCKS, f4, {"amd": q(90, t6, "USD")}, 3.6, t6)
    ls = state["strategies"]["longshort"]
    assert ls["pos"]["amd"]["qty"] < 0
    assert ls["held"] == ls["pos"]["amd"]["cost"] > 0 and ls["cash"] < paper.START_CASH, "short proceeds are held, not spendable cash"
    eq0 = paper.equity(ls, {"amd": {"p": 90}}, 3.6)
    eq1 = paper.equity(ls, {"amd": {"p": 85}}, 3.6)
    assert eq1 > eq0

    # the evidence strategy takes every directional call, even a hesitant one, and only it feeds the per-stock record
    d5 = d4 + timedelta(days=1)
    f5 = f4 + [fc("amd", "up", 45, d5)]
    t7 = d5 + timedelta(hours=8)
    state, _ = paper.step(state, STOCKS, f5, {"amd": q(91, t7, "USD")}, 3.6, t7, avoid=["amd"])
    assert state["strategies"]["every"]["pos"]["amd"]["qty"] > 0, "evidence strategy ignores the avoid list"
    assert "amd" not in state["strategies"]["follow"]["pos"], "45% is under the bar and amd is avoided"

    # habit made the official call but the news named a direction: only the evidence account acts on it
    d6 = d5 + timedelta(days=1)
    f6 = f5 + [dict(fc("poli", "flat", 60, d6), basis="base", newsDir="up")]
    t8 = d6 + timedelta(hours=3)
    state, _ = paper.step(state, STOCKS, f6, {"poli": q(41, t8, "ILS")}, 3.6, t8)
    assert "poli" in state["strategies"]["every"]["pos"] and "poli" not in state["strategies"]["follow"]["pos"]

    s = paper.summary(state, {x["id"]: x["name"] for x in STOCKS}, t7)
    ev = [t for t in state["trades"] if t["strategy"] == "every" and t["stockId"] == "amd"]
    assert s["byStock"]["amd"]["n"] == len(ev), "per-stock record counts each call once"
    assert 0 < s["feeHurdle"]["cheap"]["USD"] < s["feeHurdle"]["bank"]["USD"]
    assert not s["judging"] and s["days"] >= 3
    for k in paper.STRATEGIES:
        v, st = s["strategies"][k], state["strategies"][k]
        assert v["ret"] <= v["retCheap"] <= v["retGross"], (k, v)
        # every shekel is accounted for: the ledger reproduces the cash, and the parts add up to the value
        assert abs(sum(e["d"] for e in st["ledger"]) - st["cash"]) < 0.01, k
        assert abs(v["start"] + v["realizedGross"] + v["openPnl"] - v["fees"] - v["value"]) < 0.05, (k, v)
        assert abs(v["cash"] + v["held"] + v["invested"] - v["shortDebt"] - v["value"]) < 0.05, (k, v)
        assert v["afterTax"] == round(v["value"] - v["taxDue"], 2) and v["ifSold"] <= v["value"]
    assert "amd" in s["byStock"] and s["recent"] and s["strategies"]["follow"]["ledger"][0]["side"] in ("buy", "sell")

    # a loss offsets a gain within the year; a gain on a dollar stock that only mirrors the dollar is exempt
    assert paper._taxable(500.0, 10000.0, "USD", 3.5, 3.5, False) == 500.0
    assert abs(paper._taxable(500.0, 10000.0, "USD", 3.5, 3.6, False) - (500.0 - 10000.0 * (3.6 / 3.5 - 1))) < 1e-6
    assert paper._taxable(100.0, 10000.0, "USD", 3.5, 3.7, False) == 0.0
    assert paper._taxable(-300.0, 10000.0, "USD", 3.5, 3.7, False) == -300.0
    acct = {"taxable": {"2026": 800.0 - 300.0}}
    assert paper.tax_due(acct, 2026) == 125.0 and paper.tax_due({"taxable": {"2026": -50.0}}, 2026) == 0.0

    # new year: last year's tax leaves the cash once, and a net loss is carried into the new year
    ny = datetime(2027, 1, 4, 8, 0, tzinfo=timezone.utc)
    win = {"cash": 50000.0, "taxable": {"2026": 2000.0}, "taxPaid": 0.0, "ledger": [{"side": "deposit", "d": 50000.0}]}
    paper._year_end(win, ny)
    assert win["cash"] == 49500.0 and win["taxPaid"] == 500.0 and win["ledger"][-1]["side"] == "tax" and "2026" not in win["taxable"]
    paper._year_end(win, ny)
    assert win["cash"] == 49500.0, "tax is taken once"
    lose = {"cash": 50000.0, "taxable": {"2026": -800.0}, "taxPaid": 0.0, "ledger": []}
    paper._year_end(lose, ny)
    assert lose["cash"] == 50000.0 and lose["taxable"] == {"2027": -800.0}

    # an account opened by the first version becomes a full account without losing or inventing money
    old = {"start": paper.iso(T0), "fx": 3.6, "orders": {}, "trades": [], "days": ["2026-12-14"], "strategies": {
        "follow": {"cash": 100000 - 27 * 101 * 3.55 - 250 * 40.0, "fees": {"bank": 97.5, "cheap": 20.0}, "history": [{"d": "2026-12-14", "v": 100010.0}],
                   "pos": {"amd": {"qty": 27, "entry": 101, "cur": "USD", "at": paper.iso(T0), "last": 102},
                           "poli": {"qty": 250, "entry": 40.0, "cur": "ILS", "at": paper.iso(T0), "last": 40.1}}},
        "longshort": {"cash": 100000 + 20 * 101 * 3.55, "fees": {"bank": 60.0, "cheap": 9.0}, "history": [],
                      "pos": {"amd": {"qty": -20, "entry": 101, "cur": "USD", "at": paper.iso(T0), "last": 102}}}}}
    new = paper.migrate(old, T0 + timedelta(days=1))
    f2, l2 = new["strategies"]["follow"], new["strategies"]["longshort"]
    assert new["v"] == 2 and abs(f2["cash"] - (old_cash := 100000 - 27 * 101 * 3.55 - 250 * 40.0 - 97.5)) < 0.01, f2["cash"]
    assert abs(f2["pos"]["amd"]["fxIn"] - 3.55) < 1e-6 and abs(f2["fees"] - 97.5) < 0.02
    assert abs(sum(e["d"] for e in f2["ledger"]) - f2["cash"]) < 0.01 and not [e for e in f2["ledger"] if e["side"] == "adjust"]
    assert abs(l2["held"] - 20 * 101 * 3.55) < 0.01 and abs(l2["cash"] - (100000 - 60.0)) < 0.01
    assert f2["history"][-1]["v"] == round(100010.0 - f2["fees"], 2)
    print("paper: all checks passed")


if __name__ == "__main__":
    main()
