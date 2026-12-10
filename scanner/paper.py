"""Paper trading on the bot's own forecasts.

A simulation only: no broker, no orders, no real money. Each strategy below starts with the same virtual
capital in shekels and trades the watched stocks by fixed rules, so the forecasts are judged by what they
would have earned after costs, not only by how often their direction was right.

Rules that keep the simulation honest:
- A decision is filled only at a price seen after it, at the first scan with a fresh bar for that
  stock's market (never at the forecast's own price, which would be looking ahead).
- Every order is keyed by strategy, stock, day and side, so a restarted scan never trades twice.
- It runs forward from its start date; nothing is replayed on past forecasts.
- Results are reported before and after costs, under two cost profiles (a bank and a low-cost broker).
- No strategy is tuned or crowned until there are enough trading days and closed trades.
"""
from datetime import datetime, timedelta, timezone

START_CASH = 100_000.0           # shekels, per strategy
MIN_DAYS_TO_JUDGE = 30           # trading days before any strategy is called better than another
MIN_TRADES_TO_JUDGE = 60
FRESH_MINUTES = {"ILS": 60, "USD": 30}   # a bar newer than this means that market is trading now

# cost assumptions per trade (one side): a percentage with a minimum, plus half a spread
COSTS = {
    "bank":  {"ILS": (0.0020, 20.0), "USD": (0.0020, 15.0), "spread": 0.0005, "fx": 0.0025},
    "cheap": {"ILS": (0.0008, 5.0),  "USD": (0.0005, 1.5),  "spread": 0.0005, "fx": 0.0010},
}

STRATEGIES = {
    "follow":    {"name": "עוקב תחזית", "desc": "קונה כשהתחזית היא עלייה בביטחון 55% ומעלה, מוכר כשהיא כבר לא עלייה. 10% מהתיק לכל מניה.",
                  "min_conf": 55, "size": 0.10, "short": False, "stop": -6.0},
    "confident": {"name": "רק בביטחון גבוה", "desc": "כמו העוקב, אבל רק בביטחון 62% ומעלה, ו-15% מהתיק לכל מניה.",
                  "min_conf": 62, "size": 0.15, "short": False, "stop": -6.0},
    "every":     {"name": "כל תחזית כיוון", "desc": "קונה בכל תחזית עלייה ומוכר בחסר בכל תחזית ירידה (ארה\"ב בלבד), בלי סף ביטחון, 8% לכל פוזיציה. אוסף ראיות: ממנו נמדד אם התחזיות על כל מניה מרוויחות.",
                  "min_conf": 0, "size": 0.08, "short": True, "stop": -6.0, "evidence": True},
    "longshort": {"name": "לונג ושורט", "desc": "קונה בתחזית עלייה ומוכר בחסר בתחזית ירידה (מניות ארה\"ב בלבד), ביטחון 55% ומעלה, 10% לכל פוזיציה.",
                  "min_conf": 55, "size": 0.10, "short": True, "stop": -6.0},
    "hold":      {"name": "קנה והחזק (השוואה)", "desc": "קונה את כל המניות הנסחרות בחלקים שווים ביום הראשון ולא נוגע. הבסיס שכל אסטרטגיה צריכה לעבור.",
                  "hold": True},
}


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def new_state(now):
    return {"start": iso(now), "fx": None, "orders": {}, "trades": [], "days": [],
            "strategies": {k: {"cash": START_CASH, "pos": {}, "fees": {"bank": 0.0, "cheap": 0.0}, "history": []}
                           for k in STRATEGIES}}


def fee(profile, currency, value):
    pct, minimum = COSTS[profile][currency]
    cost = max(minimum, abs(value) * pct) + abs(value) * COSTS[profile]["spread"]
    if currency == "USD":
        cost += abs(value) * COSTS[profile]["fx"]          # converting shekels to dollars and back
    return cost


def to_ils(value, currency, fx):
    return value * fx if currency == "USD" else value


def fresh(quote, now):
    """The quote is tradable now: its market printed a bar within the last few minutes."""
    if not quote or not quote.get("t") or not quote.get("p"):
        return False
    return (now - parse(quote["t"])) <= timedelta(minutes=FRESH_MINUTES.get(quote.get("cur"), 30))


def equity(st, quotes, fx):
    total = st["cash"]
    for sid, p in st["pos"].items():
        q = quotes.get(sid) or {}
        px = q.get("p") or p["last"]
        total += to_ils(p["qty"] * px, p["cur"], fx)
    return total


def _fill(state, key, strat, sid, side, quote, now, signal=None, conf=None, why=""):
    """Execute one order at the quote, once. side: buy, sell, short, cover."""
    if key in state["orders"]:
        return None
    st = state["strategies"][strat]
    fx = state["fx"] or 3.7
    cur, px = quote["cur"], quote["p"]
    out, qty, out_qty = None, 0, 0
    if side in ("buy", "short"):
        target = (st.get("_equity") or START_CASH) * STRATEGIES[strat].get("size", 0.1)
        qty = int(target / to_ils(px, cur, fx))
        if qty <= 0 or (side == "buy" and to_ils(qty * px, cur, fx) > st["cash"]):
            state["orders"][key] = {"at": iso(now), "skipped": "no cash"}
            return None
        value = to_ils(qty * px, cur, fx)
        st["cash"] += value if side == "short" else -value
        st["pos"][sid] = {"qty": qty if side == "buy" else -qty, "entry": px, "at": iso(now), "cur": cur, "last": px,
                          "signal": signal, "conf": conf}
    else:
        p = st["pos"].pop(sid, None)
        if not p:
            state["orders"][key] = {"at": iso(now), "skipped": "no position"}
            return None
        out_qty = p["qty"]
        value = to_ils(p["qty"] * px, cur, fx)
        st["cash"] += value                       # a short buys back: qty is negative, so this pays out
        gross = (px / p["entry"] - 1) * 100 * (1 if p["qty"] > 0 else -1)
        out = {"strategy": strat, "stockId": sid, "side": "long" if p["qty"] > 0 else "short", "entryAt": p["at"],
               "exitAt": iso(now), "entry": p["entry"], "exit": px, "grossPct": round(gross, 2),
               "signal": p.get("signal"), "conf": p.get("conf"), "why": why, "cur": cur,
               "valueIls": round(abs(to_ils(p["qty"] * p["entry"], cur, fx)), 2)}
        for prof in COSTS:
            both = fee(prof, cur, abs(p["qty"]) * p["entry"]) + fee(prof, cur, abs(p["qty"]) * px)
            out[f"net_{prof}"] = round(gross - 100 * both / (abs(p["qty"]) * p["entry"]), 2)
        state["trades"].append(out)
        state["trades"] = state["trades"][-500:]
    traded = abs(qty if side in ("buy", "short") else out_qty) * px      # in the stock's own currency
    for prof in COSTS:
        st["fees"][prof] = round(st["fees"][prof] + to_ils(fee(prof, cur, traded), cur, fx), 2)
    state["orders"][key] = {"at": iso(now), "side": side, "sid": sid, "p": px}
    return out


def step(state, stocks, forecasts, quotes, fx, now, avoid=()):
    """One scan. stocks: [{id, name, currency, traded}]; forecasts: the recorded daily calls; quotes:
    {stock id: {p: latest price, t: time of that price, cur}}; fx: shekels per dollar.
    Returns the closed trades of this step."""
    state = state if state and state.get("strategies") else new_state(now)
    for k in STRATEGIES:                      # a strategy added later starts with fresh capital
        state["strategies"].setdefault(k, {"cash": START_CASH, "pos": {}, "fees": {"bank": 0.0, "cheap": 0.0}, "history": []})
    if fx:
        state["fx"] = fx
    fx = state["fx"] or 3.7
    day = now.date().isoformat()
    closed = []
    start = parse(state["start"])
    today_calls = {f["stockId"]: f for f in forecasts
                   if int(f.get("horizonDays") or 1) == 1 and parse(f["at"]) >= start and f["at"][:10] == day}
    for k, cfg in STRATEGIES.items():
        st = state["strategies"][k]
        st["_equity"] = equity(st, quotes, fx)
        for sid, p in list(st["pos"].items()):    # mark to market and check stops on every fresh price
            q = quotes.get(sid)
            if fresh(q, now):
                p["last"] = q["p"]
                move = (q["p"] / p["entry"] - 1) * 100 * (1 if p["qty"] > 0 else -1)
                if cfg.get("stop") is not None and move <= cfg["stop"]:
                    t = _fill(state, f"{k}|{sid}|{day}|stop", k, sid, "cover" if p["qty"] < 0 else "sell", q, now,
                              why=f"עצירת הפסד ב-{cfg['stop']}%")
                    if t:
                        closed.append(t)
        if cfg.get("hold"):
            if not st.get("bought"):
                live = [s for s in stocks if s.get("traded") and fresh(quotes.get(s["id"]), now)]
                n = len([s for s in stocks if s.get("traded")]) or 1
                for s in live:
                    if s["id"] in st["pos"]:
                        continue
                    key = f"hold|{s['id']}|start|buy"
                    if key in state["orders"]:
                        continue
                    q = quotes[s["id"]]
                    qty = int((START_CASH / n) / to_ils(q["p"], q["cur"], fx))
                    if qty > 0:
                        value = to_ils(qty * q["p"], q["cur"], fx)
                        st["cash"] -= value
                        st["pos"][s["id"]] = {"qty": qty, "entry": q["p"], "at": iso(now), "cur": q["cur"], "last": q["p"]}
                        for prof in COSTS:
                            st["fees"][prof] = round(st["fees"][prof] + to_ils(fee(prof, q["cur"], qty * q["p"]), q["cur"], fx), 2)
                        state["orders"][key] = {"at": iso(now), "side": "buy", "sid": s["id"], "p": q["p"]}
                if len(st["pos"]) >= n:
                    st["bought"] = True
            continue
        for s in stocks:
            sid, f, q = s["id"], today_calls.get(s["id"]), quotes.get(s["id"])
            if not s.get("traded") or not f or not fresh(q, now) or parse(q["t"]) <= parse(f["at"]):
                continue
            if f"{k}|{sid}|{day}|stop" in state["orders"]:
                continue                          # stopped out today: no re-entry until tomorrow's call
            pos = st["pos"].get(sid)
            want = 0
            if (f.get("confidence") or 0) >= cfg["min_conf"]:
                if f["dir"] == "up":
                    want = 1
                elif f["dir"] == "down" and cfg.get("short") and q["cur"] == "USD":
                    want = -1
            have = 0 if not pos else (1 if pos["qty"] > 0 else -1)
            if have and have != want:
                t = _fill(state, f"{k}|{sid}|{day}|exit", k, sid, "sell" if have > 0 else "cover", q, now,
                          why="התחזית השתנתה")
                if t:
                    closed.append(t)
                have = 0
            if want and not have and (sid not in avoid or cfg.get("evidence")):
                _fill(state, f"{k}|{sid}|{day}|{'buy' if want > 0 else 'short'}", k, sid,
                      "buy" if want > 0 else "short", q, now, f.get("signal"), f.get("confidence"))
    for k in STRATEGIES:                       # one value point per day, the latest of that day
        st = state["strategies"][k]
        st.pop("_equity", None)
        value = round(equity(st, quotes, fx), 2)
        if st["history"] and st["history"][-1]["d"] == day:
            st["history"][-1]["v"] = value
        else:
            st["history"].append({"d": day, "v": value})
        st["history"] = st["history"][-400:]
    if day not in state["days"] and any(fresh(q, now) for q in quotes.values()):
        state["days"].append(day)
    cut = (now - timedelta(days=10)).date().isoformat()
    state["orders"] = {k: v for k, v in state["orders"].items() if v.get("at", "")[:10] >= cut or k.endswith("|start|buy")}
    return state, closed


def summary(state, names):
    """What the site and the daily report show."""
    if not state or not state.get("strategies"):
        return None
    out = {"start": state["start"], "days": len(state["days"]), "fx": state.get("fx"), "strategies": {},
           "judging": len(state["days"]) >= MIN_DAYS_TO_JUDGE and len(state["trades"]) >= MIN_TRADES_TO_JUDGE,
           "needDays": MIN_DAYS_TO_JUDGE, "needTrades": MIN_TRADES_TO_JUDGE, "costs": COSTS}
    for k, cfg in STRATEGIES.items():
        st = state["strategies"][k]
        hist = st["history"]
        value = hist[-1]["v"] if hist else START_CASH
        prev = hist[-2]["v"] if len(hist) >= 2 else START_CASH
        tr = [t for t in state["trades"] if t["strategy"] == k]
        wins = [t for t in tr if t["net_bank"] > 0]
        out["strategies"][k] = {
            "name": cfg["name"], "desc": cfg["desc"], "valueGross": round(value, 2),
            "valueBank": round(value - st["fees"]["bank"], 2), "valueCheap": round(value - st["fees"]["cheap"], 2),
            "retGross": round((value / START_CASH - 1) * 100, 2),
            "retBank": round(((value - st["fees"]["bank"]) / START_CASH - 1) * 100, 2),
            "retCheap": round(((value - st["fees"]["cheap"]) / START_CASH - 1) * 100, 2),
            "today": round((value / prev - 1) * 100, 2) if prev else 0.0,
            "trades": len(tr), "winRate": round(100 * len(wins) / len(tr)) if tr else None,
            "positions": [{"stockId": sid, "name": names.get(sid, sid), "side": "long" if p["qty"] > 0 else "short",
                           "entry": p["entry"], "last": p["last"], "cur": p["cur"],
                           "pnl": round((p["last"] / p["entry"] - 1) * 100 * (1 if p["qty"] > 0 else -1), 2)}
                          for sid, p in st["pos"].items()],
            "history": hist[-120:], "feesBank": st["fees"]["bank"], "feesCheap": st["fees"]["cheap"]}
    # what the forecasts on each stock earn: only the evidence strategy counts, one trade per call, so
    # several strategies taking the same call are not counted as several cases
    by = {}
    for t in state["trades"]:
        if not STRATEGIES.get(t["strategy"], {}).get("evidence"):
            continue
        b = by.setdefault(t["stockId"], {"n": 0, "win": 0, "sum": 0.0, "gross": 0.0})
        b["n"] += 1
        b["win"] += t["net_cheap"] > 0
        b["sum"] += t["net_cheap"]
        b["gross"] += t["grossPct"]
    out["byStock"] = {sid: {"name": names.get(sid, sid), "n": b["n"], "winRate": round(100 * b["win"] / b["n"]),
                            "avgNet": round(b["sum"] / b["n"], 2), "avgGross": round(b["gross"] / b["n"], 2)}
                      for sid, b in by.items()}
    # the cost of one round trip on a typical position, so a small edge is not mistaken for a loss of skill
    out["feeHurdle"] = {prof: {cur: round(200 * fee(prof, cur, 10000 / (fx_ if cur == "USD" else 1)) /
                                          (10000 / (fx_ if cur == "USD" else 1)), 2) for cur in ("ILS", "USD")}
                        for prof, fx_ in ((p, state.get("fx") or 3.7) for p in COSTS)}
    out["recent"] = [dict(t, name=names.get(t["stockId"], t["stockId"]), strategyName=STRATEGIES[t["strategy"]]["name"])
                     for t in state["trades"][-15:]][::-1]
    return out
