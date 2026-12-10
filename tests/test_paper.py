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
    assert state["strategies"]["longshort"]["pos"]["amd"]["qty"] < 0
    eq0 = paper.equity(state["strategies"]["longshort"], {"amd": {"p": 90}}, 3.6)
    eq1 = paper.equity(state["strategies"]["longshort"], {"amd": {"p": 85}}, 3.6)
    assert eq1 > eq0

    # the evidence strategy takes every directional call, even a hesitant one, and only it feeds the per-stock record
    d5 = d4 + timedelta(days=1)
    f5 = f4 + [fc("amd", "up", 45, d5)]
    t7 = d5 + timedelta(hours=8)
    state, _ = paper.step(state, STOCKS, f5, {"amd": q(91, t7, "USD")}, 3.6, t7, avoid=["amd"])
    assert state["strategies"]["every"]["pos"]["amd"]["qty"] > 0, "evidence strategy ignores the avoid list"
    assert "amd" not in state["strategies"]["follow"]["pos"], "45% is under the bar and amd is avoided"

    s = paper.summary(state, {x["id"]: x["name"] for x in STOCKS})
    ev = [t for t in state["trades"] if t["strategy"] == "every" and t["stockId"] == "amd"]
    assert s["byStock"]["amd"]["n"] == len(ev), "per-stock record counts each call once"
    assert 0 < s["feeHurdle"]["cheap"]["USD"] < s["feeHurdle"]["bank"]["USD"]
    assert not s["judging"] and s["days"] >= 3
    for k in paper.STRATEGIES:
        v = s["strategies"][k]
        assert v["valueBank"] <= v["valueCheap"] <= v["valueGross"], (k, v)
    assert "amd" in s["byStock"] and s["recent"]
    print("paper: all checks passed")


if __name__ == "__main__":
    main()
