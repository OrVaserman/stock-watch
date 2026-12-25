"""Paper trading on the bot's own forecasts.

A simulation only: no broker, no orders, no real money. Each strategy below is an account that starts with
the same virtual capital in shekels and trades the watched stocks by fixed rules, so the forecasts are judged
by the money they would have made after fees and tax, not only by how often their direction was right.

Rules that keep the simulation honest:
- A decision is filled only at a price seen after it, at the first scan with a fresh bar for that
  stock's market (never at the forecast's own price, which would be looking ahead).
- Every order is keyed by strategy, stock, day and side, so a restarted scan never trades twice.
- It runs forward from its start date; nothing is replayed on past forecasts.
- Every shekel is in the ledger: the cash balance always equals the sum of the ledger's cash movements.
  Fees (the bank's online list price) leave the cash when the order fills.
- Tax is accrued the way a bank withholds it: 25% of the year's net realized gain, losses offset gains,
  fees reduce the gain, and on a dollar stock the part of the gain that only comes from a rise in the dollar
  is exempt. An estimate, not tax advice.
- A dividend is paid into the account on the ex-dividend day, less the 25% withheld from it, to whoever held the stock
  the day before; whoever was short pays it. The price drops by it that morning, so without this every dividend was a
  loss (on Dec 25 2026: 1,180 shekels on Aryt).
- No strategy is tuned or crowned until there are enough trading days and closed trades.
"""
from datetime import date, datetime, timedelta, timezone

START_CASH = 100_000.0           # shekels, per account
MIN_DAYS_TO_JUDGE = 30           # trading days before any strategy is called better than another
MIN_TRADES_TO_JUDGE = 60
FRESH_MINUTES = {"ILS": 60, "USD": 30}   # a bar newer than this means that market is trading now
TAX_RATE = 0.25                  # capital gains tax on an individual's real gain from traded securities
PRIMARY = "every"                # the account shown first: it acts on every direction the news names, so it
                                 # always shows what trading the news would have earned. The accounts with a
                                 # confidence bar stay in cash until news calls have earned that confidence.
LEDGER_KEEP = 400

# cost assumptions per order (one side): a percentage with a minimum, plus half a spread, and on a dollar
# stock the shekel-dollar conversion (a percentage with a minimum).
# "bank" is Bank Hapoalim's online list price (TheMarker's comparison of the bank's tariff, Oct 2026): Tel Aviv
# 0.40%, min 20 ILS; US 0.30%, min $20, plus a foreign broker's 0.4 cents a share, min $3 (counted as its
# minimum); conversion 0.17%, min $5.7. A customer with a personal deal pays less.
COSTS = {
    "bank":  {"ILS": (0.0040, 20.0), "USD": (0.0030, 23.0), "spread": 0.0005, "fx": (0.0017, 5.7)},
    "cheap": {"ILS": (0.0008, 5.0),  "USD": (0.0005, 1.5),  "spread": 0.0005, "fx": (0.0010, 0.0)},
}

STRATEGIES = {
    "follow":    {"name": "רק בביטחון 55%", "desc": "קונה רק כשתחזית לפי חדשות היא עלייה בביטחון 55% ומעלה. הביטחון נקבע לפי הרקורד של תחזיות החדשות, ולכן החשבון נשאר במזומן עד שהן יוכיחו את עצמן.",
                  "min_conf": 55, "size": 0.10, "short": False, "stop": -6.0},
    "confident": {"name": "רק בביטחון 62%", "desc": "כמו הקודם, אבל רק בביטחון 62% ומעלה, ו-15% מהחשבון לכל מניה.",
                  "min_conf": 62, "size": 0.15, "short": False, "stop": -6.0},
    "every":     {"name": "כל תחזית חדשות", "desc": "פועל לפי כל כיוון שהחדשות מצביעות עליו: קונה בעלייה ומוכר בחסר בירידה (ארה\"ב בלבד), בלי סף ביטחון, 8% לכל פוזיציה. כך תמיד רואים כמה כסף המסחר לפי החדשות היה מרוויח או מפסיד.",
                  "min_conf": 0, "size": 0.08, "short": True, "stop": -6.0, "evidence": True},
    "longshort": {"name": "קנייה ומכירה בחסר", "desc": "קונה בתחזית עלייה ומוכר בחסר בתחזית ירידה (מניות ארה\"ב בלבד), ביטחון 55% ומעלה, 10% לכל פוזיציה.",
                  "min_conf": 55, "size": 0.10, "short": True, "stop": -6.0},
    "hold":      {"name": "קנה והחזק", "desc": "קונה את כל המניות הנסחרות בחלקים שווים ביום הראשון ולא נוגע. קו ההשוואה שכל אסטרטגיה צריכה לעבור.",
                  "hold": True},
}


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def new_account(now):
    return {"cash": START_CASH, "held": 0.0, "pos": {}, "fees": 0.0, "feesCheap": 0.0, "realizedGross": 0.0,
            "taxable": {}, "taxPaid": 0.0, "history": [],
            "ledger": [{"at": iso(now), "side": "deposit", "d": START_CASH, "cash": START_CASH}]}


def new_state(now):
    return {"v": 2, "start": iso(now), "fx": None, "orders": {}, "trades": [], "days": [],
            "strategies": {k: new_account(now) for k in STRATEGIES}}


def fee(profile, currency, value):
    """The cost of one order, in the stock's own currency."""
    pct, minimum = COSTS[profile][currency]
    cost = max(minimum, abs(value) * pct) + abs(value) * COSTS[profile]["spread"]
    if currency == "USD":
        fx_pct, fx_min = COSTS[profile]["fx"]               # converting shekels to dollars and back
        cost += max(fx_min, abs(value) * fx_pct)
    return cost


def to_ils(value, currency, fx):
    return value * fx if currency == "USD" else value


def fresh(quote, now):
    """The quote is tradable now: its market printed a bar within the last few minutes."""
    if not quote or not quote.get("t") or not quote.get("p"):
        return False
    return (now - parse(quote["t"])) <= timedelta(minutes=FRESH_MINUTES.get(quote.get("cur"), 30))


def equity(st, quotes, fx):
    """What the account is worth now, after the fees already paid and before tax: cash, the collateral held
    against short sales, and every position at its latest price (a short counts as a debt)."""
    total = st["cash"] + st.get("held", 0.0)
    for sid, p in st["pos"].items():
        px = (quotes.get(sid) or {}).get("p") or p["last"]
        total += to_ils(p["qty"] * px, p["cur"], fx)
    return total


def _book(st, now, side, d, **more):
    st["cash"] = round(st["cash"] + d, 2)
    st["ledger"].append(dict(more, at=iso(now), side=side, d=round(d, 2), cash=st["cash"]))
    st["ledger"] = st["ledger"][-LEDGER_KEEP:]


def _taxable(gain_after_fees, cost, cur, fx_in, fx_out, short):
    """The part of a closed trade's result that counts for tax. On a long position in a dollar stock the
    gain that only mirrors a rise in the dollar is exempt; a loss counts in full."""
    if gain_after_fees <= 0 or short or cur != "USD" or not fx_in:
        return gain_after_fees
    return max(0.0, gain_after_fees - max(0.0, cost * (fx_out / fx_in - 1)))


def _fill(state, key, strat, sid, side, quote, now, signal=None, conf=None, why="", qty=None):
    """Execute one order at the quote, once. side: buy, sell, short, cover."""
    if key in state["orders"]:
        return None
    st = state["strategies"][strat]
    fx = state["fx"] or 3.7
    cur, px = quote["cur"], quote["p"]
    rate = fx if cur == "USD" else 1.0
    out = None
    if side in ("buy", "short"):
        if qty is None:
            target = (st.get("_equity") or START_CASH) * STRATEGIES[strat].get("size", 0.1)
            qty = int(target / (px * rate))
        value = round(qty * px * rate, 2)
        cost_fee = round(fee("bank", cur, qty * px) * rate, 2)
        if qty <= 0 or (value if side == "buy" else 0) + cost_fee > st["cash"]:
            state["orders"][key] = {"at": iso(now), "skipped": "no cash"}
            return None
        if side == "buy":
            _book(st, now, "buy", -(value + cost_fee), sid=sid, qty=qty, p=px, cur=cur, fx=rate, value=value, fee=cost_fee)
        else:                                   # the sale's proceeds are held as collateral, not free cash
            st["held"] = round(st.get("held", 0.0) + value, 2)
            _book(st, now, "short", -cost_fee, sid=sid, qty=qty, p=px, cur=cur, fx=rate, value=value, fee=cost_fee)
        st["pos"][sid] = {"qty": qty if side == "buy" else -qty, "entry": px, "at": iso(now), "cur": cur, "last": px,
                          "fxIn": rate, "cost": value, "feeIn": cost_fee, "signal": signal, "conf": conf}
        traded = qty * px
    else:
        p = st["pos"].pop(sid, None)
        if not p:
            state["orders"][key] = {"at": iso(now), "skipped": "no position"}
            return None
        n = abs(p["qty"])
        short = p["qty"] < 0
        cost = p.get("cost") or round(n * p["entry"] * rate, 2)
        fee_in = p.get("feeIn", 0.0)
        div_net, div_gross = p.get("divNet", 0.0), p.get("divGross", 0.0)
        value = round(n * px * rate, 2)
        cost_fee = round(fee("bank", cur, n * px) * rate, 2)
        if short:                               # buy the shares back out of the collateral
            st["held"] = round(st.get("held", 0.0) - cost, 2)
            gross = cost - value
            _book(st, now, "cover", cost - value - cost_fee, sid=sid, qty=n, p=px, cur=cur, fx=rate, value=value,
                  fee=cost_fee, pnl=round(gross + div_net - cost_fee - fee_in, 2))
        else:
            gross = value - cost
            _book(st, now, "sell", value - cost_fee, sid=sid, qty=n, p=px, cur=cur, fx=rate, value=value,
                  fee=cost_fee, pnl=round(gross + div_net - cost_fee - fee_in, 2))
        net = gross - cost_fee - fee_in          # of the shares alone: a dividend was taxed when it was paid
        st["realizedGross"] = round(st.get("realizedGross", 0.0) + gross, 2)
        year = str(now.year)
        taxable = _taxable(net, cost, cur, p.get("fxIn"), rate, short)
        st["taxable"][year] = round(st["taxable"].get(year, 0.0) + taxable, 2)
        cheap = (fee("cheap", cur, n * p["entry"]) + fee("cheap", cur, n * px)) * rate
        out = {"strategy": strat, "stockId": sid, "side": "short" if short else "long", "entryAt": p["at"],
               "exitAt": iso(now), "entry": p["entry"], "exit": px, "qty": n, "cur": cur, "why": why,
               "signal": p.get("signal"), "conf": p.get("conf"), "valueIls": cost, "exitIls": value,
               "feesIls": round(cost_fee + fee_in, 2), "grossIls": round(gross, 2), "pnlIls": round(net + div_net, 2),
               "taxableIls": round(taxable, 2), "grossPct": round(100 * (gross + div_gross) / cost, 2),
               "net_bank": round(100 * (net + div_net) / cost, 2), "net_cheap": round(100 * (gross + div_net - cheap) / cost, 2),
               **({"divIls": div_net} if div_net else {})}
        state["trades"].append(out)
        state["trades"] = state["trades"][-500:]
        traded = n * px
    st["fees"] = round(st["fees"] + cost_fee, 2)
    st["feesCheap"] = round(st.get("feesCheap", 0.0) + fee("cheap", cur, traded) * rate, 2)
    state["orders"][key] = {"at": iso(now), "side": side, "sid": sid, "p": px}
    return out


def pay_dividends(st, divs, now, fx):
    """The dividends of the positions an account holds, once each. divs: {stock id: [(the first session without the
    dividend, amount a share in the stock's currency)]}. A position opened that day or later is not entitled."""
    for sid, p in st["pos"].items():
        for day, a in (divs or {}).get(sid) or []:
            if p["at"][:10] >= day or any(abs(date.fromisoformat(day) - date.fromisoformat(x)).days <= 4 for x in p.get("divDays", [])):
                continue                                       # paid already: the feed may move a dividend by a session
            rate = fx if p["cur"] == "USD" else 1.0
            gross = round(p["qty"] * a * rate, 2)              # of a short position: negative
            tax = round(TAX_RATE * max(0.0, gross), 2)
            _book(st, now, "dividend", gross - tax, sid=sid, qty=abs(p["qty"]), p=round(a, 4), cur=p["cur"], fx=rate, value=abs(gross),
                  tax=tax, note=f"יום האקס {int(day[8:])}.{int(day[5:7])}")
            p["divDays"] = p.get("divDays", []) + [day]
            p["div"] = round(p.get("div", 0.0) + a, 6)                     # a share, for the stop loss
            p["divGross"] = round(p.get("divGross", 0.0) + gross, 2)
            p["divNet"] = round(p.get("divNet", 0.0) + gross - tax, 2)
            st["dividends"] = round(st.get("dividends", 0.0) + gross - tax, 2)


def tax_due(st, year):
    """Tax accrued on this year's closed trades and not yet paid."""
    return round(TAX_RATE * max(0.0, st["taxable"].get(str(year), 0.0)), 2)


def _year_end(st, now):
    """On the first scan of a new year the old year's tax leaves the cash, and a net loss carries forward."""
    for year in sorted(y for y in st["taxable"] if int(y) < now.year):
        amount = st["taxable"].pop(year)
        tax = round(TAX_RATE * max(0.0, amount), 2)
        if tax:
            _book(st, now, "tax", -tax, note=year)
            st["taxPaid"] = round(st.get("taxPaid", 0.0) + tax, 2)
        elif amount < 0:
            st["taxable"][str(now.year)] = round(st["taxable"].get(str(now.year), 0.0) + amount, 2)


def migrate(state, now):
    """Accounts opened by the first version kept fees aside and counted short proceeds as cash. Rebuild each
    one as a proper account: fees leave the cash, short proceeds are held, and the ledger starts with the
    deposit and the open positions. A difference left by old exchange rates is booked as one adjustment."""
    if not state or state.get("v") == 2:
        return state
    fx_now = state.get("fx") or 3.7
    for k, old in state["strategies"].items():
        fees = old.get("fees") if isinstance(old.get("fees"), dict) else {"bank": 0.0, "cheap": 0.0}
        st = new_account(parse(state["start"]))
        st["bought"] = old.get("bought")
        mine = [t for t in state.get("trades", []) if t["strategy"] == k]
        # the dollar rate the old cash balance implies for the open positions (none were closed yet)
        usd = sum(p["qty"] * p["entry"] for p in old["pos"].values() if p["cur"] == "USD")
        ils = sum(p["qty"] * p["entry"] for p in old["pos"].values() if p["cur"] != "USD")
        fx = (START_CASH - old["cash"] - ils) / usd if (not mine and abs(usd) > 1) else fx_now
        if not 0.8 * fx_now < fx < 1.25 * fx_now:
            fx = fx_now
        raw = {sid: fee("bank", p["cur"], abs(p["qty"]) * p["entry"]) * (fx if p["cur"] == "USD" else 1.0)
               for sid, p in old["pos"].items()}
        scale = fees.get("bank", 0.0) / sum(raw.values()) if (raw and not mine and sum(raw.values())) else 1.0
        target = old["cash"] - fees.get("bank", 0.0)
        for sid, p in old["pos"].items():
            rate = fx if p["cur"] == "USD" else 1.0
            n = abs(p["qty"])
            value = round(n * p["entry"] * rate, 2)
            fee_in = round(raw[sid] * scale, 2)
            when = parse(p["at"])
            if p["qty"] > 0:
                _book(st, when, "buy", -(value + fee_in), sid=sid, qty=n, p=p["entry"], cur=p["cur"], fx=round(rate, 4), value=value, fee=fee_in)
            else:
                st["held"] = round(st["held"] + value, 2)
                target -= value
                _book(st, when, "short", -fee_in, sid=sid, qty=n, p=p["entry"], cur=p["cur"], fx=round(rate, 4), value=value, fee=fee_in)
            st["pos"][sid] = dict(p, fxIn=rate, cost=value, feeIn=fee_in)
        gap = round(target - st["cash"], 2)
        if abs(gap) >= 1:
            _book(st, now, "adjust", gap, note="התאמה במעבר לחשבון עם יומן מלא")
        elif gap and st["pos"]:                 # a few agorot of rounding go into the last order's fee
            last = st["ledger"][-1]
            last["fee"] = round(last["fee"] - gap, 2)
            last["d"] = round(last["d"] + gap, 2)
            st["cash"] = last["cash"] = round(st["cash"] + gap, 2)
            st["pos"][last["sid"]]["feeIn"] = last["fee"]
        mine = [t for t in state.get("trades", []) if t["strategy"] == k]
        for t in mine:
            t.setdefault("pnlIls", round(t["net_bank"] * t["valueIls"] / 100, 2))
            t.setdefault("grossIls", round(t["grossPct"] * t["valueIls"] / 100, 2))
            t.setdefault("feesIls", round(t["grossIls"] - t["pnlIls"], 2))
            t.setdefault("taxableIls", t["pnlIls"])
        st["realizedGross"] = round(sum(t["grossIls"] for t in mine), 2)
        if mine:
            st["taxable"][str(now.year)] = round(sum(t["taxableIls"] for t in mine), 2)
        st["fees"] = round(sum(e.get("fee", 0.0) for e in st["ledger"]), 2) if not mine else round(fees.get("bank", 0.0), 2)
        st["feesCheap"] = round(fees.get("cheap", 0.0), 2)
        st["history"] = [{"d": h["d"], "v": h["v"] if h["v"] == START_CASH else round(h["v"] - st["fees"], 2)}
                         for h in old.get("history", [])]
        state["strategies"][k] = st
    state["v"] = 2
    return state


def step(state, stocks, forecasts, quotes, fx, now, avoid=(), divs=None):
    """One scan. stocks: [{id, name, traded}]; forecasts: the recorded daily calls; quotes:
    {stock id: {p: latest price, t: time of that price, cur}}; fx: shekels per dollar; divs: see pay_dividends.
    Returns (state, the trades closed in this step)."""
    state = migrate(state, now) if state and state.get("strategies") else new_state(now)
    for k in STRATEGIES:                      # a strategy added later starts with fresh capital
        state["strategies"].setdefault(k, new_account(now))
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
        _year_end(st, now)
        pay_dividends(st, divs, now, fx)
        st["_equity"] = equity(st, quotes, fx)
        for sid, p in list(st["pos"].items()):    # mark to market and check stops on every fresh price
            q = quotes.get(sid)
            if q and q.get("p"):                  # also the closing auction's price, which comes when the market is shut:
                p["last"] = q["p"]                # the account's value counts it, and the lines have to add up to it
            if fresh(q, now):
                move = ((q["p"] + p.get("div", 0.0)) / p["entry"] - 1) * 100 * (1 if p["qty"] > 0 else -1)
                if cfg.get("stop") is not None and move <= cfg["stop"]:
                    t = _fill(state, f"{k}|{sid}|{day}|stop", k, sid, "cover" if p["qty"] < 0 else "sell", q, now,
                              why=f"עצירת הפסד של {abs(cfg['stop'])}%")
                    if t:
                        closed.append(t)
        if cfg.get("hold"):
            if not st.get("bought"):
                traded = [s for s in stocks if s.get("traded")]
                n = len(traded) or 1
                for s in traded:
                    q = quotes.get(s["id"])
                    if s["id"] in st["pos"] or not fresh(q, now):
                        continue
                    rate = fx if q["cur"] == "USD" else 1.0
                    qty = int((START_CASH * 0.98 / n) / (q["p"] * rate))      # a little is kept for the fees
                    _fill(state, f"hold|{s['id']}|start|buy", k, s["id"], "buy", q, now, qty=qty)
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
            # A call that only repeats the stock's usual behaviour is not a news forecast: nothing to trade.
            # The evidence account takes every direction the news named, also when habit made the official
            # call, so there is always a record of what trading the news would have earned.
            said = f.get("newsDir") if "newsDir" in f else (f["dir"] if f.get("basis") != "base" and f["dir"] != "flat" else None)
            # Nor is a call from a price outside this market's hours: its move is mostly gone at the opening price an
            # order would get.
            d = said if cfg.get("evidence") else (f["dir"] if f.get("basis") not in ("base", "newyork", "outside")
                                                  and (f.get("confidence") or 0) >= cfg["min_conf"] else None)
            if d == "up":
                want = 1
            elif d == "down" and cfg.get("short") and q["cur"] == "USD":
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


def account(st, cfg, names, fx, year, trades):
    """One account as the site shows it: where the money is and what it earned, in shekels."""
    hist = st["history"]
    value = hist[-1]["v"] if hist else START_CASH
    prev = hist[-2]["v"] if len(hist) >= 2 else START_CASH
    positions, invested, short_debt, open_pnl, open_taxable, exit_fees = [], 0.0, 0.0, 0.0, 0.0, 0.0
    for sid, p in st["pos"].items():
        rate = fx if p["cur"] == "USD" else 1.0
        n = abs(p["qty"])
        now_value = round(n * p["last"] * rate, 2)
        cost = p.get("cost") or round(n * p["entry"] * rate, 2)
        short = p["qty"] < 0
        pnl = round((cost - now_value) if short else (now_value - cost), 2)
        out_fee = fee("bank", p["cur"], n * p["last"]) * rate
        exit_fees += out_fee
        open_pnl += pnl
        open_taxable += _taxable(pnl - out_fee - p.get("feeIn", 0.0), cost, p["cur"], p.get("fxIn"), rate, short)
        if short:
            short_debt += now_value
        else:
            invested += now_value
        paid = p.get("divNet", 0.0)                  # in the cash already; part of what the position earned
        positions.append({"stockId": sid, "name": names.get(sid, sid), "side": "short" if short else "long", "qty": n,
                          "entry": p["entry"], "last": p["last"], "cur": p["cur"], "at": p["at"], "costIls": cost,
                          "valueIls": now_value, "pnlIls": round(pnl + paid, 2),
                          "pnl": round(100 * (pnl + paid) / cost, 2) if cost else 0.0, **({"divIls": paid} if paid else {})})
    positions.sort(key=lambda x: -x["valueIls"])
    wins = [t for t in trades if t.get("pnlIls", t.get("net_bank", 0)) > 0]
    taxable = st["taxable"].get(str(year), 0.0)
    due = tax_due(st, year)
    if_sold = round(TAX_RATE * max(0.0, taxable + open_taxable), 2)
    return {
        "name": cfg["name"], "desc": cfg["desc"], "start": START_CASH, "value": round(value, 2),
        "pnlIls": round(value - START_CASH, 2), "ret": round((value / START_CASH - 1) * 100, 2),
        "retBank": round((value / START_CASH - 1) * 100, 2),
        "retGross": round(((value + st["fees"]) / START_CASH - 1) * 100, 2),
        "retCheap": round(((value + st["fees"] - st.get("feesCheap", 0.0)) / START_CASH - 1) * 100, 2),
        "today": round((value / prev - 1) * 100, 2) if prev else 0.0, "todayIls": round(value - prev, 2),
        "cash": st["cash"], "held": round(st.get("held", 0.0), 2), "invested": round(invested, 2),
        "shortDebt": round(short_debt, 2),
        "realizedGross": round(st.get("realizedGross", 0.0), 2), "openPnl": round(open_pnl, 2),
        "dividends": round(st.get("dividends", 0.0), 2),
        "adjust": round(sum(e["d"] for e in st["ledger"] if e["side"] == "adjust"), 2),
        "fees": st["fees"], "feesCheap": round(st.get("feesCheap", 0.0), 2),
        "taxable": round(taxable, 2), "taxDue": due, "taxPaid": round(st.get("taxPaid", 0.0), 2),
        "afterTax": round(value - due, 2), "afterTaxRet": round(((value - due) / START_CASH - 1) * 100, 2),
        "ifSold": round(value - exit_fees - if_sold, 2), "ifSoldTax": if_sold, "ifSoldFees": round(exit_fees, 2),
        "trades": len(trades), "wins": len(wins), "winRate": round(100 * len(wins) / len(trades)) if trades else None,
        "turnover": round(sum(e.get("value", 0.0) for e in st["ledger"] if e["side"] in ("buy", "sell", "short", "cover")), 2),
        "positions": positions, "history": hist[-120:],
        "ledger": [dict(e, name=names.get(e.get("sid"), e.get("sid"))) for e in st["ledger"][-60:]][::-1]}


def summary(state, names, now=None):
    """What the site and the daily report show."""
    if not state or not state.get("strategies") or state.get("v") != 2:
        return None
    fx = state.get("fx") or 3.7
    year = (now or datetime.now(timezone.utc)).year
    out = {"start": state["start"], "days": len(state["days"]), "fx": state.get("fx"), "strategies": {},
           "primary": PRIMARY, "taxRate": TAX_RATE, "startCash": START_CASH,
           "judging": len(state["days"]) >= MIN_DAYS_TO_JUDGE and len(state["trades"]) >= MIN_TRADES_TO_JUDGE,
           "needDays": MIN_DAYS_TO_JUDGE, "needTrades": MIN_TRADES_TO_JUDGE, "costs": COSTS}
    for k, cfg in STRATEGIES.items():
        out["strategies"][k] = account(state["strategies"][k], cfg, names, fx, year,
                                       [t for t in state["trades"] if t["strategy"] == k])
    # what the forecasts on each stock earn: only the evidence strategy counts, one trade per call, so
    # several strategies taking the same call are not counted as several cases
    by = {}
    for t in state["trades"]:
        if not STRATEGIES.get(t["strategy"], {}).get("evidence"):
            continue
        b = by.setdefault(t["stockId"], {"n": 0, "win": 0, "sum": 0.0, "gross": 0.0, "ils": 0.0})
        b["n"] += 1
        b["win"] += t["net_cheap"] > 0
        b["sum"] += t["net_cheap"]
        b["gross"] += t["grossPct"]
        b["ils"] += t.get("pnlIls", 0.0)
    out["byStock"] = {sid: {"name": names.get(sid, sid), "n": b["n"], "winRate": round(100 * b["win"] / b["n"]),
                            "avgNet": round(b["sum"] / b["n"], 2), "avgGross": round(b["gross"] / b["n"], 2),
                            "pnlIls": round(b["ils"], 2)}
                      for sid, b in by.items()}
    # the cost of one round trip on a typical position, so a small edge is not mistaken for a loss of skill
    out["feeHurdle"] = {prof: {cur: round(200 * fee(prof, cur, 10000 / (fx if cur == "USD" else 1)) /
                                          (10000 / (fx if cur == "USD" else 1)), 2) for cur in ("ILS", "USD")}
                        for prof in COSTS}
    out["recent"] = [dict(t, name=names.get(t["stockId"], t["stockId"]), strategyName=STRATEGIES[t["strategy"]]["name"])
                     for t in state["trades"][-30:]][::-1]
    return out
