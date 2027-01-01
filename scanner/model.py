"""A forecasting model that learns from years of graded days instead of a dozen calls a day.

What it predicts is exactly what the bot's calls are judged on: will the next session close more than 0.5%
above the last close, more than 0.5% below it, or within 1.5% of it. For each stock and day it estimates the
probability of each, from things known before the session opens:

- how jumpy the stock has been lately (a calm stock mostly "stays in range", a jumpy one rarely does),
- its own last day, week and month,
- what its market did yesterday, and for Tel Aviv what New York did after Tel Aviv closed,
- with the "at the open" variant, the gap between the opening price and the last close.

The model is a ridge regression on returns scaled by each stock's own volatility, pooled over all the stocks of
a market, with the spread around its estimate taken from what actually happened. It is graded walk-forward:
every month is predicted by a model that saw only earlier months.

Only the "morning" variant may ever replace the live call, and only if on those unseen months it beats the
simple "what does this stock usually do" rule by a margin that survives resampling whole days, and still
beats it on the latest months, which are kept aside and never used for choosing anything. The "open" variant
is a study, not a candidate: a call judged from yesterday's close already contains the opening gap, so its
high hit rate is the gap itself, and the rest of the session, the only part that could be traded, is graded
separately.
"""
import bisect
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np

import outside

UP, FLAT = 0.5, 1.5              # the bands the calls are judged with, in percent
VOL_SPAN = 20                    # sessions in the moving estimate of a stock's daily swing
VOL_FLOOR = 0.25
MIN_HISTORY = 60                 # sessions a stock needs before its days are used
BAD_MOVE = 60.0                  # a one-day "move" this large is a break in the price feed, not a market day
MIN_TRAIN = 2500                 # stock-days needed before the first test month
RIDGE = 25.0
HABIT_DAYS = 60                  # the live "usual behaviour" rule looks this far back
PROMOTE_EDGE = 2.0               # points of hit rate a variant must gain over the habit rule ...
PROMOTE_LOW = 0.0                # ... with the lower end of its 90% interval above this
HOLDOUT_SESSIONS = 120           # the latest sessions, graded apart and never used to choose a variant
PROMOTABLE = ("morning",)
BOOT = 400
QUANTILES = 201

FEATURES = ["const", "r1", "r5", "r20", "big1", "mkt1", "lead", "sector", "dual", "gap"]
VARIANTS = {"morning": [f for f in FEATURES if f != "gap"], "open": FEATURES}
GAP_RULE = 0.25                  # the naive rule at the open: follow a gap larger than this, in percent
DUAL = {"ESLT.TA": "ESLT"}       # the same company traded in New York after Tel Aviv closes
INDEX = {"ta": "^TA125.TA", "us": "^GSPC"}
SECTOR = {  # the fund or index whose overnight move says most about each stock
    "defense": "ITA", "banks": "XLF", "chips": "SOXX", "ai": "^IXIC", "tech": "^IXIC",
}
PEER_SECTOR = {"LMT": "defense", "RTX": "defense", "NOC": "defense", "GD": "defense", "LHX": "defense", "RKLB": "defense",
               "ESLT": "defense", "NVDA": "chips", "INTC": "chips", "MSFT": "tech", "GOOGL": "tech", "META": "tech",
               "JPM": "banks", "LUMI.TA": "banks", "DSCT.TA": "banks", "MZTF.TA": "banks", "FIBI.TA": "banks",
               "NICE.TA": "tech", "TSEM.TA": "chips"}


def market_of(ticker):
    return "ta" if ticker.endswith(".TA") else "us"


def _days(b):
    return np.array([date.fromisoformat(d).toordinal() for d in b["d"]], dtype=np.int64)


def _ret(c):
    r = np.zeros(len(c))
    r[1:] = (c[1:] / c[:-1] - 1) * 100
    return r


def ewma_vol(r):
    """The stock's typical daily swing as known before each session: v[i] uses returns up to i-1."""
    a = 2.0 / (VOL_SPAN + 1)
    v = np.zeros(len(r))
    acc = float(np.mean(r[1:VOL_SPAN + 1] ** 2)) if len(r) > VOL_SPAN else 1.0
    for i in range(len(r)):
        v[i] = math.sqrt(acc)
        if i >= 1:
            acc = (1 - a) * acc + a * r[i] ** 2
    return np.maximum(v, VOL_FLOOR)


def _since(days, other_days, other_ret):
    """For each session, the other market's total move over its sessions dated from this stock's previous
    session up to the day before this one: what happened there after this market last closed."""
    cum = np.concatenate([[0.0], np.cumsum(np.log1p(other_ret / 100))])
    lo = np.searchsorted(other_days, np.concatenate([[days[0] - 1], days[:-1]]), side="left")
    hi = np.searchsorted(other_days, days, side="left")
    return (np.exp(cum[hi] - cum[lo]) - 1) * 100


def _prev(days, other_days, other_ret):
    """The other series' last session strictly before each day."""
    idx = np.searchsorted(other_days, days, side="left") - 1
    return np.where(idx >= 0, other_ret[np.maximum(idx, 0)], 0.0)


def build(bars, sectors=None):
    """One row per stock and session with everything known before it opens. Returns a dict of arrays:
    X (features), r (the session's move in percent), vol, day (ordinal), market, ticker index, plus names."""
    book = bars.get("t", bars)
    sectors = dict(PEER_SECTOR, **(sectors or {}))
    series = {}
    for t, b in book.items():
        if len(b.get("d", [])) >= MIN_HISTORY:
            c = np.array(b["c"], dtype=float)
            o = np.array(b["o"], dtype=float)
            r = _ret(c)
            bad = np.abs(r) > BAD_MOVE          # e.g. a feed that switched between agorot and shekels
            series[t] = {"days": _days(b), "r": np.where(bad, 0.0, r), "c": c, "o": o, "bad": bad}
    rows = {k: [] for k in ("X", "r", "vol", "day", "mkt", "tk", "gap", "rest")}
    names = []
    for t, s in series.items():
        if b_role(book[t]) == "bench" or t.startswith("^") or "=" in t:
            continue
        m = market_of(t)
        idx = series.get(INDEX[m])
        if idx is None:
            continue
        days, r = s["days"], s["r"]
        n = len(r)
        vol = ewma_vol(r)
        z = r / vol
        ivol_prev = _prev(days, idx["days"], ewma_vol(idx["r"]))
        f = {k: np.zeros(n) for k in FEATURES}
        f["const"][:] = 1.0
        f["r1"][1:] = z[:-1]
        logc = np.concatenate([[0.0], np.cumsum(np.log1p(r[1:] / 100))])        # built from the cleaned moves
        c5 = np.concatenate([np.zeros(5), (np.exp(logc[5:] - logc[:-5]) - 1) * 100])
        c20 = np.concatenate([np.zeros(20), (np.exp(logc[20:] - logc[:-20]) - 1) * 100])
        f["r5"][1:] = (c5 / (vol * math.sqrt(5)))[:-1]
        f["r20"][1:] = (c20 / (vol * math.sqrt(20)))[:-1]
        f["big1"][1:] = np.where(np.abs(z[:-1]) > 2, np.sign(z[:-1]), 0.0)
        f["mkt1"] = _prev(days, idx["days"], idx["r"]) / np.maximum(ivol_prev, VOL_FLOOR)
        if m == "ta":                           # New York trades on after Tel Aviv closes
            us = series.get(INDEX["us"])
            if us is not None:
                f["lead"] = _since(days, us["days"], us["r"]) / np.maximum(_prev(days, us["days"], ewma_vol(us["r"])), VOL_FLOOR)
        sec = series.get(SECTOR.get(sectors.get(t, ""), ""))
        if sec is not None:
            move = _since(days, sec["days"], sec["r"]) if m == "ta" else _prev(days, sec["days"], sec["r"])
            f["sector"] = move / np.maximum(_prev(days, sec["days"], ewma_vol(sec["r"])), VOL_FLOOR)
        gap = np.zeros(n)
        gap[1:] = (s["o"][1:] / s["c"][:-1] - 1) * 100
        gap = np.where(s["bad"] | (np.abs(gap) > BAD_MOVE), 0.0, gap)
        f["gap"] = gap / vol
        twin = series.get(DUAL.get(t, ""))
        if twin is not None:                    # what its New York listing did since Tel Aviv closed, in its own swing
            f["dual"] = _since(days, twin["days"], twin["r"]) / vol
        X = np.clip(np.column_stack([f[k] for k in FEATURES]), -5, 5)
        keep = (np.arange(n) >= max(VOL_SPAN + 2, 22)) & ~s["bad"]
        # the feed has no Sunday sessions from the years Tel Aviv traded Sunday to Thursday, so a row that
        # follows a skipped session is a two-session move with a "gap" that contains a whole day: not a day
        step = np.concatenate([[1], np.diff(days)])
        if m == "ta":
            keep &= ~((step >= 3) & (np.array([date.fromordinal(int(d)).weekday() for d in days]) == 0)
                      & (days < date(2026, 1, 1).toordinal()))
        rows["X"].append(X[keep])
        rows["r"].append(r[keep])
        rows["vol"].append(vol[keep])
        rows["gap"].append(gap[keep])
        rows["rest"].append(((s["c"] / s["o"] - 1) * 100)[keep])      # open to close: the part still ahead at the open
        rows["day"].append(days[keep])
        rows["mkt"].append(np.full(keep.sum(), 0 if m == "ta" else 1))
        rows["tk"].append(np.full(keep.sum(), len(names)))
        names.append(t)
    if not names:
        return None
    out = {k: np.concatenate(v) for k, v in rows.items()}
    out["names"] = names
    out["role"] = [b_role(book[t]) for t in names]
    return out


def b_role(b):
    return b.get("role", "watch")


def fit(X, z, cols):
    """Ridge regression of the scaled return on the chosen features, and the spread of what it leaves over."""
    A = X[:, cols]
    pen = RIDGE * np.eye(len(cols))
    pen[0, 0] = 0.0                                      # the constant is not shrunk
    beta = np.linalg.solve(A.T @ A + pen, A.T @ z)
    resid = z - A @ beta
    return beta, np.quantile(resid, np.linspace(0, 1, QUANTILES))


def _cdf(q, x):
    """P(residual <= x) from stored quantiles."""
    return np.interp(x, q, np.linspace(0, 1, len(q)), left=0.0, right=1.0)


def probs(mu, vol, q):
    """P(up), P(down), P(in range) for scaled estimate mu and daily swing vol."""
    a, f = UP / vol, FLAT / vol
    return 1 - _cdf(q, a - mu), _cdf(q, -a - mu), _cdf(q, f - mu) - _cdf(q, -f - mu)


def call(p_up, p_dn, p_flat):
    """The call with the best chance of being judged right: 0 up, 1 down, 2 no direction."""
    return np.argmax(np.column_stack([p_up, p_dn, p_flat]), axis=1)


def judged(calls, r):
    return np.where(calls == 0, r > UP, np.where(calls == 1, r < -UP, np.abs(r) <= FLAT))


FAST_DECAY = 0.85                # the live habit's recent-swing part (scan.base_rates): how fast it forgets
FAST_SHARE = 0.5                 # and its share of the call


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def habit_rate(w):
    """The live habit call from a stock's past daily moves (percent, oldest first, at least 40): half what
    it did most often, half what a stock swinging as it has in the last few sessions usually does.
    (0 up, 1 down, 2 within range; the rate it is called at)."""
    w = np.asarray(w, dtype=float)[-HABIT_DAYS:]
    n = len(w)
    u, d, f = np.mean(w > UP), np.mean(w < -UP), np.mean(np.abs(w) <= FLAT)
    sq = w * w
    var = FAST_DECAY ** n * sq.mean() + float(((1 - FAST_DECAY) * FAST_DECAY ** np.arange(n - 1, -1, -1)) @ sq)
    s = max(math.sqrt(var), 0.25)
    move, still = 1 - _phi(0.5 / s), 2 * _phi(1.5 / s) - 1
    u, d, f = ((1 - FAST_SHARE) * a + FAST_SHARE * b for a, b in ((u, move), (d, move), (f, still)))
    lean, rate = (0, u) if u >= d else (1, d)
    return (lean, rate) if rate >= f + 0.05 else (2, f)


def habit_one(w):
    return habit_rate(w)[0]


WEEK = 5                         # sessions a weekly call is about, and the bands it is judged with (scan._outcome)
WEEK_UP, WEEK_FLAT = 1.0, 1.5 * WEEK ** 0.5
RATE_BINS = {"move": (40, 50), "flat": (35, 95)}     # the first and the last 5-point bin of each kind of call
RATE_RECENT, RATE_PRIOR = 250, 1000    # the latest sessions, and how many calls the whole past counts for beside them
RATE_MIN = 100                         # a bin with fewer calls than this is left to the fixed table


def rate_study(bars):
    """How often the habit's calls came true, by the rate they were called at: after one session, and after five.

    Until Dec 27 2026 the percentages came from a table measured once, and the weekly call simply wore the daily one's.
    Judged each month from 2023 on by a table made only from what was known before it (31,360 daily calls, 31,212 weekly),
    a year's sessions leaning on the whole past came closer to what happened than the whole past alone: squared error
    1.3 ten-thousandths less a day ahead (90% interval 0.3 to 2.2) and 2.9 a week ahead (0.7 to 4.9)."""
    rows = {1: [], WEEK: []}
    for b in bars.get("t", bars).values():
        if b.get("role") not in ("watch", "peer") or len(b.get("d") or []) < HABIT_DAYS + 10:
            continue
        r, day = _ret(np.array(b["c"], dtype=float)), _days(b)
        grown = np.concatenate([[0.0], np.cumsum(np.log1p(np.maximum(r, -99) / 100))])
        for i in range(HABIT_DAYS + 1, len(r)):
            if np.abs(r[i]) > BAD_MOVE:
                continue
            k, q = habit_rate(r[i - HABIT_DAYS:i])
            kind = "flat" if k == 2 else "move"
            lo, hi = RATE_BINS[kind]
            key = (kind, min(max(int(100 * q + 1e-9) // 5 * 5, lo), hi))
            for h, up, flat in ((1, UP, FLAT), (WEEK, WEEK_UP, WEEK_FLAT)):
                if i + h <= len(r) and np.abs(r[i:i + h]).max() <= BAD_MOVE:
                    x = (math.exp(grown[i + h] - grown[i]) - 1) * 100
                    rows[h].append((day[i], key, x > up if k == 0 else x < -up if k == 1 else abs(x) <= flat))
    out = {}
    for h, got in rows.items():
        if len(got) < 5000:
            return None                               # too little to measure by: the fixed tables stay
        days = np.unique([g[0] for g in got])
        since, tally = days[-min(RATE_RECENT, len(days))], {}
        for d, key, ok in got:
            t = tally.setdefault(key, [0, 0, 0, 0])
            t[0] += 1
            t[1] += bool(ok)
            if d >= since:
                t[2] += 1
                t[3] += bool(ok)
        out[str(h)] = {kind: {str(b): round(100 * (rk + RATE_PRIOR * k / n) / (rn + RATE_PRIOR))
                              for (kd, b), (n, k, rn, rk) in sorted(tally.items()) if kd == kind and n >= RATE_MIN}
                       for kind in RATE_BINS}
        out[str(h)]["n"] = len(got)
    return out


def habit_calls(data):
    """The live rule the model has to beat: each stock's habit call from its last 60 sessions (habit_one)."""
    out = np.full(len(data["r"]), 2)
    for k in range(len(data["names"])):
        idx = np.where(data["tk"] == k)[0]
        r = data["r"][idx]
        for j in range(40, len(idx)):
            out[idx[j]] = habit_one(r[max(0, j - HABIT_DAYS):j])
    return out


def _boot(day, a, b, rng):
    """90% interval of mean(a) - mean(b) in points, resampling whole days (stocks move together)."""
    days = np.unique(day)
    pos = np.searchsorted(days, day)
    sa, sb, n = (np.bincount(pos, w, len(days)) for w in (a.astype(float), b.astype(float), np.ones(len(day))))
    diffs = []
    for _ in range(BOOT):
        pick = rng.integers(0, len(days), len(days))
        tot = n[pick].sum()
        diffs.append(100 * (sa[pick].sum() - sb[pick].sum()) / tot)
    return float(np.percentile(diffs, 5)), float(np.percentile(diffs, 95))


def walk_forward(data, market, variant, watch_only=True, seed=7):
    """Predict each month with a model that saw only earlier months. Returns the grades on those unseen
    months, or None when there is not enough history."""
    cols = [FEATURES.index(f) for f in VARIANTS[variant]]
    m = data["mkt"] == (0 if market == "ta" else 1)
    if m.sum() < MIN_TRAIN + 500:
        return None
    X, r, vol, day, tk, gap, rest = (data[k][m] for k in ("X", "r", "vol", "day", "tk", "gap", "rest"))
    z = r / vol
    habit = habit_calls(data)[m]
    months = np.array([date.fromordinal(int(d)).year * 12 + date.fromordinal(int(d)).month for d in day])
    order = np.sort(np.unique(months))
    p_up, p_dn, p_fl = (np.full(len(r), np.nan) for _ in range(3))
    for mo in order:
        train = months < mo
        if train.sum() < MIN_TRAIN:
            continue
        test = months == mo
        beta, q = fit(X[train], z[train], cols)
        p_up[test], p_dn[test], p_fl[test] = probs(X[test][:, cols] @ beta, vol[test], q)
    done = ~np.isnan(p_up)
    role = np.array(data["role"])[tk]
    if watch_only:
        done &= role == "watch"
    if done.sum() < 300:
        return None
    r, day, habit, gap, rest = r[done], day[done], habit[done], gap[done], rest[done]
    # the naive rule with the same information as the "open" variant: just follow the opening gap
    naive = np.where(gap > GAP_RULE, 0, np.where(gap < -GAP_RULE, 1, habit)) if variant == "open" else habit
    hit_naive = judged(naive, r)
    nlo, nhi = _boot(day, judged(call(p_up[done], p_dn[done], p_fl[done]), r), hit_naive, np.random.default_rng(seed + 1))
    p_up, p_dn, p_fl = p_up[done], p_dn[done], p_fl[done]
    hit_model = judged(call(p_up, p_dn, p_fl), r)
    hit_habit = judged(habit, r)
    rng = np.random.default_rng(seed)
    lo, hi = _boot(day, hit_model, hit_habit, rng)
    y_up, y_dn = (r > UP).astype(float), (r < -UP).astype(float)
    # how good the probabilities are: squared error against saying each stock's long-run rate every day
    brier = float(np.mean((p_up - y_up) ** 2 + (p_dn - y_dn) ** 2))
    brier_base = float(np.mean((y_up.mean() - y_up) ** 2 + (y_dn.mean() - y_dn) ** 2))
    calls = call(p_up, p_dn, p_fl)
    conf = np.max(np.column_stack([p_up, p_dn, p_fl]), axis=1)
    bands = []
    for a, b in ((0, .45), (.45, .55), (.55, .65), (.65, 1.01)):
        k = (conf >= a) & (conf < b)
        if k.sum() >= 30:
            bands.append({"from": round(a * 100), "to": round(min(b, 1) * 100), "n": int(k.sum()),
                          "said": round(100 * float(conf[k].mean())), "hit": round(100 * float(hit_model[k].mean()))})
    pct = lambda v: round(100 * float(np.mean(v)), 1)
    edge = pct(hit_model) - pct(hit_habit)
    days_sorted = np.unique(day)
    hold = day >= days_sorted[-min(HOLDOUT_SESSIONS, len(days_sorted) // 4)]
    dev_edge = pct(hit_model[~hold]) - pct(hit_habit[~hold])
    dlo, dhi = _boot(day[~hold], hit_model[~hold], hit_habit[~hold], np.random.default_rng(seed + 2))
    hold_edge = pct(hit_model[hold]) - pct(hit_habit[hold])
    out = {"market": market, "variant": variant, "n": int(len(r)), "sessions": int(len(days_sorted)),
           "from": date.fromordinal(int(day.min())).isoformat(), "to": date.fromordinal(int(day.max())).isoformat(),
           "hit": pct(hit_model), "habit": pct(hit_habit), "alwaysUp": pct(r > UP), "alwaysFlat": pct(np.abs(r) <= FLAT),
           "edge": round(edge, 1), "edgeLow": round(lo, 1), "edgeHigh": round(hi, 1),
           "naive": pct(hit_naive), "naiveEdge": round(pct(hit_model) - pct(hit_naive), 1),
           "naiveLow": round(nlo, 1), "naiveHigh": round(nhi, 1),
           "devEdge": round(dev_edge, 1), "devLow": round(dlo, 1), "devHigh": round(dhi, 1),
           "holdEdge": round(hold_edge, 1), "holdN": int(hold.sum()), "holdSessions": int(len(np.unique(day[hold]))),
           "brier": round(brier, 4), "brierBase": round(brier_base, 4),
           "skill": round(100 * (1 - brier / brier_base), 1) if brier_base else 0.0,
           "mix": {"up": pct(calls == 0), "down": pct(calls == 1), "flat": pct(calls == 2)}, "bands": bands,
           "promote": bool(variant in PROMOTABLE and dev_edge >= PROMOTE_EDGE and dlo > PROMOTE_LOW and hold_edge > 0)}
    if variant == "open":
        # after the open only the rest of the session can still be caught: does it go the gap's way?
        g = np.abs(gap) > GAP_RULE
        same = (np.sign(rest[g]) == np.sign(gap[g])) & (rest[g] != 0)
        out["rest"] = {"n": int(g.sum()), "same": pct(same), "avg": round(float(np.mean(rest[g] * np.sign(gap[g]))), 3)}
    return out


def train(bars, sectors=None, today=None):
    """Grade every variant walk-forward, then fit each on everything for live use. Returns the model file."""
    data = build(bars, sectors)
    if data is None:
        return None
    out = {"v": 1, "trainedOn": today, "features": FEATURES, "stockDays": int(len(data["r"])),
           "stocks": len(data["names"]), "fits": {}, "grades": []}
    for market in ("ta", "us"):
        m = data["mkt"] == (0 if market == "ta" else 1)
        if m.sum() < MIN_TRAIN:
            continue
        for variant, feats in VARIANTS.items():
            grade = walk_forward(data, market, variant)
            if grade:
                grade["all"] = {k: v for k, v in (walk_forward(data, market, variant, watch_only=False) or {}).items()
                                if k in ("n", "sessions", "hit", "habit", "edge", "edgeLow", "edgeHigh", "skill", "naive",
                                         "naiveEdge", "naiveLow", "naiveHigh", "rest")}
                out["grades"].append(grade)
            cols = [FEATURES.index(f) for f in feats]
            beta, q = fit(data["X"][m], (data["r"] / data["vol"])[m], cols)
            out["fits"][f"{market}:{variant}"] = {"features": feats, "beta": [round(float(b), 5) for b in beta],
                                                  "q": [round(float(x), 4) for x in q], "n": int(m.sum()),
                                                  "promote": bool(grade and grade["promote"])}
    return out


def predict(model, market, variant, feats, vol):
    """Live use: probabilities for one stock from its features (a dict by name). Returns
    {up, down, flat, mu} or None when there is no fit for that market and variant."""
    fit_ = (model or {}).get("fits", {}).get(f"{market}:{variant}")
    if not fit_:
        return None
    x = np.clip(np.array([1.0 if f == "const" else float(feats.get(f, 0.0)) for f in fit_["features"]]), -5, 5)
    mu = float(x @ np.array(fit_["beta"]))
    v = max(float(vol), VOL_FLOOR)
    up, dn, fl = probs(np.array([mu]), np.array([v]), np.array(fit_["q"]))
    return {"up": float(up[0]), "down": float(dn[0]), "flat": float(fl[0]), "mu": round(mu * v, 3), "vol": round(v, 3)}


# ---- the same company in New York, after Tel Aviv closes --------------------------------------------------
# Elbit trades in both. New York goes on for hours after Tel Aviv closes, so in the morning its last price there,
# in shekels, says where Tel Aviv is about to open. The call made in the morning is judged from yesterday's close
# here, so it can use that; most of the move is in the opening price, so it is a better forecast, not a trade.
DUAL_BASE, DUAL_BASE_MIN = 60, 20       # sessions the usual ratio between the two prices is read from
# Percent. Until the afternoon of Dec 22 the line was 0.5. On the 140 sessions with a gap between that and 1% the
# rule was no better than the habit, in the earlier sessions (73.1 against 75.0) and in the latest (37.5 against
# 50.0) alike; from 1% up it was right on 66.0 against 44.7 (197 sessions). The line was picked with all of them in
# view, so the live record kept beside each call (scan.py, "without") is the test that counts.
DUAL_MIN_GAP = 1.0
DUAL_START = 250                        # sessions with a price from New York needed before the first graded month
DUAL_BAD = 15.0                         # a "gap" this large is a break in one of the feeds
DUAL_QUANTILES = 101


def dual_gaps(home, away, fx, div=100.0):
    """How far the last New York price, in shekels, stood from the last Tel Aviv close before each session, in
    percent of what the two usually differ by. home, away, fx: {"d": [ISO dates], "c": [closes]}; home is quoted
    in 1/div of a shekel. Returns a list one longer than home: the last entry is for the session still ahead.
    None where New York had no session dated from the last Tel Aviv one on (its price is older than the one here),
    or the history is too short. The nightly grading and the live call both use this function."""
    hd, ad, fd = home["d"], away["d"], fx["d"]
    raw = [None] * (len(hd) + 1)
    for i in range(1, len(hd) + 1):
        j = (bisect.bisect_left(ad, hd[i]) if i < len(hd) else len(ad)) - 1
        f = (bisect.bisect_left(fd, hd[i]) if i < len(hd) else len(fd)) - 1
        if j < 0 or f < 0 or ad[j] < hd[i - 1] or min(away["c"][j], fx["c"][f], home["c"][i - 1]) <= 0:
            continue
        raw[i] = 100 * math.log(away["c"][j] * fx["c"][f] * div / home["c"][i - 1])
    out = [None] * len(raw)
    for i, x in enumerate(raw):
        past = [y for y in raw[max(0, i - DUAL_BASE):i] if y is not None]
        if x is not None and len(past) >= DUAL_BASE_MIN:
            g = x - float(np.median(past))
            out[i] = g if abs(g) < DUAL_BAD else None
    return out


def dual_fit(x, z):
    """How much of the gap Tel Aviv closes, and the spread of what is left, both in units of the stock's swing."""
    x, z = np.asarray(x, dtype=float), np.asarray(z, dtype=float)
    beta = float(x @ z / (x @ x + RIDGE))
    return {"beta": round(beta, 4), "q": [round(float(v), 4) for v in np.quantile(z - beta * x, np.linspace(0, 1, DUAL_QUANTILES))]}


def dual_call(gap, vol, fit_):
    """Probabilities for the coming session from the gap, or None when the gap is too small to say anything.
    {"up", "down", "flat", "call", "rate"}"""
    if gap is None or abs(gap) < DUAL_MIN_GAP or not fit_:
        return None
    v = max(float(vol), VOL_FLOOR)
    u, d, f = (float(p[0]) for p in probs(np.array([fit_["beta"] * gap / v]), np.array([v]), np.array(fit_["q"])))
    k = ("up", "down", "flat")[int(np.argmax([u, d, f]))]
    return {"up": u, "down": d, "flat": f, "call": k, "rate": max(u, d, f)}


def dual_now(home, away, fx, fit_=None, div=1.0):
    """Live: what New York says about the coming Tel Aviv session, or None when its last price is older than the
    last one here. {"gap" (percent), "price" (there), "local" (in shekels), "day", "homeDay"} and, given a fit and a
    gap worth using, the call: {"call", "rate", "up", "down", "flat"}."""
    if not home["d"] or not away["d"] or not fx["d"]:
        return None
    gap = dual_gaps(home, away, fx, div)[-1]
    if gap is None:
        return None
    out = {"gap": round((math.exp(gap / 100) - 1) * 100, 2), "price": round(away["c"][-1], 2), "local": round(away["c"][-1] * fx["c"][-1], 2),
           "home": round(home["c"][-1] / div, 2), "day": away["d"][-1], "homeDay": home["d"][-1]}
    got = dual_call(gap, ewma_vol(np.append(_ret(np.array(home["c"], dtype=float)), 0.0))[-1], fit_)
    if got:
        out.update(call=got["call"], rate=round(100 * got["rate"]), **{k: round(100 * got[k]) for k in ("up", "down", "flat")})
    return out


def dual_study(bars, seed=13):
    """The rule above on every pair in DUAL, month by month, each month fitted on the ones before it and graded
    against the live habit on the same sessions. "on": it beat the habit on the earlier sessions with the whole
    90% interval above zero, and still beat it on the latest ones, kept apart. Measured again every night, so the
    rule leaves the live forecast by itself if it stops working."""
    book, out = bars.get("t", bars), {}
    fx = book.get("ILS=X") or {}
    for t, u in DUAL.items():
        h, a = book.get(t) or {}, book.get(u) or {}
        if len(h.get("d") or []) < DUAL_START + 100 or not a.get("d") or not fx.get("d"):
            continue
        gaps = dual_gaps(h, a, fx)
        c, o = np.array(h["c"], dtype=float), np.array(h["o"], dtype=float)
        r = _ret(c)
        vol, days = ewma_vol(r), _days(h)
        step = np.concatenate([[1], np.diff(days)])
        # as in build(): the feed has no Sunday sessions from the years Tel Aviv traded Sunday to Thursday
        skip = lambda i: step[i] >= 3 and date.fromordinal(int(days[i])).weekday() == 0 and days[i] < date(2026, 1, 1).toordinal()
        idx = np.array([i for i in range(41, len(r)) if gaps[i] is not None and abs(r[i]) <= BAD_MOVE and not skip(i)])
        if len(idx) < DUAL_START + 60:
            continue
        g = np.array([gaps[i] for i in idx])
        x, z = g / vol[idx], r[idx] / vol[idx]
        months = np.array([date.fromordinal(int(days[i])).year * 12 + date.fromordinal(int(days[i])).month for i in idx])
        habit = np.array([habit_one(r[max(1, i - HABIT_DAYS):i]) for i in idx])
        calls, used, said, done = habit.copy(), np.zeros(len(idx), bool), np.zeros(len(idx)), np.zeros(len(idx), bool)
        for m in np.unique(months):
            past = months < m
            if past.sum() < DUAL_START:
                continue
            f = dual_fit(x[past], z[past])
            for k in np.where(months == m)[0]:
                done[k] = True
                got = dual_call(g[k], vol[idx[k]], f)
                if got:
                    calls[k], used[k], said[k] = ("up", "down", "flat").index(got["call"]), True, got["rate"]
        if done.sum() < 100:
            continue
        calls, habit, used, said, day, gd, ii = calls[done], habit[done], used[done], said[done], days[idx][done], g[done], idx[done]
        rr, year = r[ii], np.array([date.fromordinal(int(q)).year for q in days[ii]])
        ok, hok = judged(calls, rr), judged(habit, rr)
        hold = day >= np.unique(day)[-min(HOLDOUT_SESSIONS, len(day) // 3)]
        lo, hi = _boot(day, ok, hok, np.random.default_rng(seed))
        dlo, dhi = _boot(day[~hold], ok[~hold], hok[~hold], np.random.default_rng(seed + 1))
        pct = lambda v: round(100 * float(np.mean(v)), 1) if len(v) else None
        turn = used & (calls != 2)
        side = np.sign(gd[used])
        opening = (o[ii] / c[ii - 1] - 1) * 100
        rest = (c[ii] / o[ii] - 1) * 100
        dev_gain = pct(ok[~hold]) - pct(hok[~hold])
        hold_gain = pct(ok[hold]) - pct(hok[hold])
        out[t] = {"away": u, "n": int(done.sum()), "from": date.fromordinal(int(day.min())).isoformat(),
                  "to": date.fromordinal(int(day.max())).isoformat(), "hit": pct(ok), "habit": pct(hok),
                  "gain": round(pct(ok) - pct(hok), 1), "gainLow": round(lo, 1), "gainHigh": round(hi, 1),
                  "devGain": round(dev_gain, 1), "devLow": round(dlo, 1), "devHigh": round(dhi, 1),
                  "holdHit": pct(ok[hold]), "holdHabit": pct(hok[hold]), "holdN": int(hold.sum()),
                  "used": int(used.sum()), "usedHit": pct(ok[used]), "usedHabit": pct(hok[used]), "said": pct(said[used]),
                  "turns": int(turn.sum()), "turnHit": pct(ok[turn]), "turnHabit": pct(hok[turn]),
                  "toOpen": round(float(np.mean(opening[used] * side)), 2), "afterOpen": round(float(np.mean(rest[used] * side)), 2),
                  "years": [{"y": int(y), "n": int((year == y).sum()), "hit": pct(ok[year == y]), "habit": pct(hok[year == y])}
                            for y in np.unique(year)],
                  "on": bool(dlo > 0 and hold_gain > 0), "fit": dual_fit(x, z)}
    return out


# ---- New York outside regular hours, for the American stocks ----------------------------------------------
# The daily calls are made at 09:00 in Israel, 02:00 in New York. By then the evening's trading there (16:00 to 20:00)
# has answered the results and the news that came after the close, and the index futures have traded on. Later in the
# morning the prices before the open say more still. What each of those moments is worth is measured here, every
# night, on two years of hourly prices (research.refresh_hours), and a moment is used only while it helps.
OUT_MOMENTS = ("night", "5", "6", "7", "8", "9")   # known by 02:00 there; by the end of that hour before the open
OUT_FUTURE = "NQ=F"
# The expected move, in usual days of the stock, from which the rule speaks. Between 0.10 and 0.20 it was no better than
# the habit in the latest 120 sessions, and hardly in the earlier ones; from 0.20 up it was better in both (Dec 22: 55.7
# against 38.8 on 345 days of the watched stocks). The line was drawn with all of them in view, so the live record
# (scan.py, "without") is the test that counts.
OUT_MIN = 0.20
OUT_SEEN = 0.5                          # share of the days with a price of the stock's own by that hour, for the hour to be used
OUT_START = 120                         # sessions before the first graded month
OUT_CLIP = 4.0                          # a move of more usual days than this counts as this
OUT_BAD = 40.0                          # percent: a bad print
OUT_BINS = (0.20, 0.35, 0.60)           # sizes of the expected move, each with a record of its own
OUT_BIN_MIN = 40                        # graded calls a size needs before its record is quoted
# A stock listed a few weeks ago (Anthropic, on Nov 19 2026) was left out: it has no long record to grade. But the rule needs of
# a stock only its usual day, and on the six old ones it was as good when only their last 22 to 29 sessions were known (Jan 2
# 2027: right on 66 to 67 of 100 before the open, against 67). So a young one follows it from OUT_YOUNG sessions on, as long as
# its own calls, once there are OUT_YOUNG_JUDGE days of them, are no worse than its habit. The morning of New York is judged as
# one, all its hours together: hour by hour the same few days would let a stock in at one hour and out at the next (XTEND on
# Jan 2: 15 against 14 by eight o'clock, 11 against 13 by nine, 61 against 67 of 130 in all: out). The night is judged alone.
OUT_YOUNG, OUT_YOUNG_JUDGE = 20, 5


# What is left open once the price outside hours is known: between which ends the close fell, in usual days from the expected
# move, for moves of each size. After a big one more is open than after a small one (see ranges.py).
RANGE_IN = 80                           # closes of 100 that are to fall inside
RANGE_SIZES = (0.0, 0.2, 0.5, 1.0)      # the expected move in usual days, from which on a size has ends of its own
RANGE_MIN = 40                          # days a kind needs for that


def ends(e):
    """The two ends between which RANGE_IN percent of these fell, and how many they are."""
    a, b = np.quantile(e, [(100 - RANGE_IN) / 200, (100 + RANGE_IN) / 200])
    return [round(float(a), 3), round(float(b), 3), len(e)]


def results_sessions(bars, sec):
    """{ticker: the days, as ordinals, of the sessions that reacted to the company's results}, from its filings (8-K, item 2.02)."""
    book, out = bars.get("t", bars), {}
    for t, v in (sec or {}).items():
        days = [date.fromisoformat(d).toordinal() for d in (book.get(t) or {}).get("d") or []]
        hits = {reacting_session(days, at) for at, form, items in v.get("f", []) if form == "8-K" and "2.02" in items}
        out[t] = {days[i] for i in hits if 0 < i < len(days)}
    return out


def _last(prices):
    return next((p for p in reversed(prices or []) if p), None)


def outside_path(x, days, d0, d1):
    """What a stock's price was between the close of session d0 and the open of session d1: (the last regular price,
    {moment: the last price known by then}). x: its rows as research.outside_rows keeps them; days: their sorted dates."""
    a = x.get(d0)
    if not a or not a[0]:
        return None, {}
    p = _last(a[1])
    for d in days[bisect.bisect_left(days, d0):bisect.bisect_right(days, d1)]:
        o = x[d][3] if len(x[d]) > 3 else None
        if o:                            # the overnight session, up to 02:00 of the day itself
            small = o[:2] if d == d1 else o[:4] if d > d0 else []
            p = _last(small + (o[4:] if d < d1 else [])) or p
    out = {"night": p} if p else {}
    cur = x.get(d1)
    for h in range(4, 10):
        p = (cur[2][h - 4] if cur else None) or p
        if p and str(h) in OUT_MOMENTS:
            out[str(h)] = p
    return a[0], out


def future_at(fut, day, hour):
    """An index future's price at an hour of a New York day: the close of the hour that ended then, or of the last
    one before it. fut: {hours since 1970: close of the hour beginning then}."""
    h = int(datetime(day.year, day.month, day.day, hour, tzinfo=NY).timestamp()) // 3600 - 1
    return next((fut[h - j] for j in range(72) if h - j in fut), None)


def moment_hour(moment):
    """The hour in New York by which a moment's prices are known. The hour of the open is cut at 09:00 for the futures."""
    return 2 if moment == "night" else min(9, int(moment) + 1)


def outside_mu(own, future, vol, beta):
    """The expected move of the coming session in usual days, from the two moves (percent) since the last close."""
    v = max(float(vol), VOL_FLOOR)
    x = max(-OUT_CLIP, min(OUT_CLIP, 100 * math.log1p(own / 100) / v))
    return beta[0] * x + beta[1] * 100 * math.log1p(future / 100) / v


def outside_call(own, future, vol, rec):
    """The call for the coming session, or None when the moves are too small to say anything. rec: one moment of
    outside_study. "rate" is how often calls on moves of this size really came true ("bin": that record), and before
    there are enough of them the stated chance, less what such chances were overstated by."""
    fit_ = (rec or {}).get("fit")
    if not fit_:
        return None
    mu, v = outside_mu(own, future, vol, fit_["beta"]), max(float(vol), VOL_FLOOR)
    if abs(mu) < OUT_MIN:
        return None
    u, d, f = (float(p[0]) for p in probs(np.array([mu]), np.array([v]), np.array(fit_["q"])))
    k = ("up", "down", "flat")[int(np.argmax([u, d, f]))]
    size = next((b for b in reversed(rec.get("bins") or []) if abs(mu) >= b["from"] and b["n"] >= OUT_BIN_MIN), None)
    rate = size["hit"] if size else 100 * max(u, d, f) - max(0.0, rec.get("over") or 0.0)
    return {"call": k, "rate": round(rate), "up": round(100 * u), "down": round(100 * d), "flat": round(100 * f), "mu": round(mu, 2),
            **({"bin": size} if size else {})}


def outside_study(bars, hours, seed=17, reacts=None):
    """Every moment of OUT_MOMENTS graded month by month on months it was not fitted on, against the live habit on the
    same sessions, pooled over the American stocks. Per moment: "on" when it beat the habit in the earlier sessions
    with the whole 90% interval above zero, still did in the latest ones, and did on the watched stocks alone.
    reacts: results_sessions, whose days have ends of their own."""
    book, hours = bars.get("t", bars), hours or {}
    fut = {int(k): v for k, v in (((hours.get("f") or {}).get(OUT_FUTURE) or {}).get("x") or {}).items()}
    rows, moves, of = {m: [] for m in OUT_MOMENTS}, {}, {m: set() for m in OUT_MOMENTS}
    for t, rec in (hours.get("s") or {}).items():
        b = book.get(t) or {}
        if b.get("role") not in ("watch", "peer") or t in DUAL.values() or len(b.get("d") or []) < 100:
            continue
        x, days, d = rec["x"], sorted(rec["x"]), b["d"]
        r = _ret(np.array(b["c"], dtype=float))
        vol, opens = ewma_vol(r), b.get("o") or []
        for i in range(max(61, bisect.bisect_left(d, days[0]) + 1), len(d)):
            ref, path = outside_path(x, days, d[i - 1], d[i])
            if not path or abs(r[i]) > BAD_MOVE:
                continue
            hab, d1 = habit_one(r[max(1, i - HABIT_DAYS):i]), date.fromisoformat(d[i])
            for m, p in path.items():
                own = (p / ref - 1) * 100
                k = (d[i - 1], d[i], m)
                if k not in moves:
                    p0, p1 = future_at(fut, date.fromisoformat(d[i - 1]), 16), future_at(fut, d1, moment_hour(m))
                    moves[k] = (p1 / p0 - 1) * 100 if p0 and p1 else None
                if abs(own) < OUT_BAD and moves[k] is not None:
                    seen = True if m == "night" else any(x.get(d[i], [0, 0, []])[2][:int(m) - 3])
                    if b["role"] == "watch":
                        of[m].add(t)
                    rest = (b["c"][i] / opens[i] - 1) * 100 if len(opens) == len(d) and opens[i] else 0.0
                    rows[m].append((d1.toordinal(), own, moves[k], vol[i], r[i], hab, b["role"] == "watch", d1.year * 12 + d1.month, seen, rest,
                                    d1.toordinal() in (reacts or {}).get(t, ())))
    out = {}
    for m, got in rows.items():
        if len(got) < 1000:
            continue
        day, own, fmove, vol, r, habit, watch, month, seen, rest, told = (np.array(c) for c in zip(*got))
        X = np.column_stack([np.clip(100 * np.log1p(own / 100) / vol, -OUT_CLIP, OUT_CLIP), 100 * np.log1p(fmove / 100) / vol])
        z = np.clip(r / vol, -6, 6)

        def fit_on(s):
            beta = np.linalg.solve(X[s].T @ X[s] + RIDGE * np.eye(2), X[s].T @ z[s])
            return beta, np.quantile(r[s] / vol[s] - X[s] @ beta, np.linspace(0, 1, DUAL_QUANTILES))
        calls, mu, said, done = habit.copy(), np.zeros(len(day)), np.zeros(len(day)), np.zeros(len(day), bool)
        for q in np.unique(month):
            past, now = month < q, month == q
            if len(np.unique(day[past])) < OUT_START:
                continue
            beta, res = fit_on(past)
            mu[now] = X[now] @ beta
            p = np.column_stack(probs(mu[now], vol[now], res))
            calls[now], said[now], done = np.argmax(p, axis=1), p.max(axis=1), done | now
        used = done & (np.abs(mu) >= OUT_MIN)
        calls = np.where(used, calls, habit)
        if used.sum() < 100 or not (used & watch).any():
            continue
        ok, hok = judged(calls, r), judged(habit, r)
        hold = day >= np.unique(day[done])[-min(HOLDOUT_SESSIONS, len(np.unique(day[done])) // 3)]
        pct = lambda v: round(100 * float(np.mean(v)), 1) if len(v) else None
        rng = np.random.default_rng(seed)
        dlo, dhi = _boot(day[used & ~hold], ok[used & ~hold], hok[used & ~hold], rng)
        w, late = used & watch, used & hold
        lo, hi = _boot(day[w], ok[w], hok[w], rng)
        turn = w & (calls != 2)
        beta, res = fit_on(np.ones(len(day), bool))
        # of the way the calls with a direction pointed, what was still ahead at the open: measured, so that a call that is
        # right from close to close is not taken for a trade
        way = turn & (rest != 0)
        on_side = rest[way] * np.where(calls[way] == 0, 1, -1)
        left = {"n": int(way.sum()), "share": pct(on_side > 0), "avg": round(float(np.mean(on_side)), 2)} if way.sum() >= 100 else None
        # where the close fell around the expected move: graded month by month like the calls, then taken from all the days
        off, size = r / vol - mu, np.digitize(np.abs(mu), RANGE_SIZES)
        inside = np.full(len(r), np.nan)
        for q in np.unique(month[done]):
            for k in np.unique(size):
                past, now = done & ~told & (month < q) & (size == k), done & ~told & (month == q) & (size == k)
                if past.sum() >= RANGE_MIN and now.any():
                    a, b, _ = ends(off[past])
                    inside[now] = (off[now] >= a) & (off[now] <= b)
        graded = watch & np.isfinite(inside)
        span = {"ends": [[RANGE_SIZES[k - 1], *ends(off[s])] for k in np.unique(size) if (s := done & ~told & (size == k)).sum() >= RANGE_MIN],
                "endsIn": pct(inside[graded]), "endsN": int(graded.sum()),
                "endsResults": ends((r / vol - X @ beta)[told]) if told.sum() >= RANGE_MIN else None}      # few: all of them, by the last fit
        bins = []
        for a, b in zip(OUT_BINS, OUT_BINS[1:] + (99.0,)):
            s = w & (np.abs(mu) >= a) & (np.abs(mu) < b)
            if s.any():
                bins.append({"from": a, "n": int(s.sum()), "hit": pct(ok[s]), "habit": pct(hok[s])})
        out[m] = {"of": sorted(of[m]), "bins": bins, "n": int((done & watch).sum()), "from": date.fromordinal(int(day[done].min())).isoformat(),
                  "to": date.fromordinal(int(day.max())).isoformat(), "hitAll": pct(ok[done & watch]), "habitAll": pct(hok[done & watch]),
                  "used": int(w.sum()), "usedHit": pct(ok[w]), "usedHabit": pct(hok[w]), "gainLow": round(lo, 1), "gainHigh": round(hi, 1),
                  "devLow": round(dlo, 1), "devHigh": round(dhi, 1), "lateN": int(late.sum()), "lateHit": pct(ok[late]), "lateHabit": pct(hok[late]),
                  "turns": int(turn.sum()), "turnHit": pct(ok[turn]), "said": pct(said[w]), "over": round(pct(said[w]) - pct(ok[w]), 1),
                  "seen": round(float(np.mean(seen)), 2), "left": left, **span,
                  "on": bool(dlo > 0 and pct(ok[late]) > pct(hok[late]) and pct(ok[w]) > pct(hok[w]) and np.mean(seen) >= OUT_SEEN),
                  "fit": {"beta": [round(float(v), 4) for v in beta], "q": [round(float(v), 4) for v in res]}}
        out[m]["young"] = young_calls(book, hours, fut, m, out[m])
    judge_young(out)
    return out


def young_calls(book, hours, fut, m, rec):
    """The rule of one moment on the days of the watched stocks that are too young to be in the study: {ticker: {"n": calls it
    would have made, "ok" of them right, "hok" right for its habit}}, and in percent. The fit is the old stocks' own; only the
    usual day is read from the young one. judge_young says from it whether the stock follows the rule."""
    out = {}
    for t, x in (hours.get("s") or {}).items():
        b = book.get(t) or {}
        if b.get("role") != "watch" or not OUT_YOUNG <= len(b.get("d") or []) < 100:
            continue
        x, days, d, r = x["x"], sorted(x["x"]), b["d"], _ret(np.array(b["c"], dtype=float))
        ok, hok = [], []
        for i in range(12, len(d)):
            ref, path = outside_path(x, days, d[i - 1], d[i])
            p0, p1 = future_at(fut, date.fromisoformat(d[i - 1]), 16), future_at(fut, date.fromisoformat(d[i]), moment_hour(m))
            if m not in path or not p0 or not p1:
                continue
            got = outside_call((path[m] / ref - 1) * 100, (p1 / p0 - 1) * 100, ewma_vol(np.append(r[:i], 0.0))[-1], rec)
            if got:
                ok.append(judged(np.array([("up", "down", "flat").index(got["call"])]), r[i:i + 1])[0])
                hok.append(judged(np.array([habit_one(r[1:i][-HABIT_DAYS:])]), r[i:i + 1])[0])
        n, a, h = len(ok), int(sum(ok)), int(sum(hok))
        out[t] = {"n": n, "ok": a, "hok": h, "hit": round(100 * a / n, 1) if n else None, "habit": round(100 * h / n, 1) if n else None}
    return out


def judge_young(study):
    """Sets "on" in every moment's record of every young stock: one answer for the whole morning of New York, and one for the
    night. Off when the rule was right on fewer of the stock's own days than its habit."""
    for group in (("night",), tuple(m for m in OUT_MOMENTS if m != "night")):
        rows = [study[m].get("young") or {} for m in group if m in study]
        for t in {t for r in rows for t in r}:
            mine = [r[t] for r in rows if t in r]
            on = bool(max(x["n"] for x in mine) < OUT_YOUNG_JUDGE or sum(x["ok"] for x in mine) >= sum(x["hok"] for x in mine))
            for x in mine:
                x["on"] = on


# ---- official filings: what prices did in the session that reacted to each kind -------------------------
NY = ZoneInfo("America/New_York")
FILING_PRIORITY = ["earnings", "offering", "agreement", "management", "other8k", "report"]


def filing_kind(form, items):
    its = {x.strip() for x in items.split(",") if x.strip()}
    if form == "8-K":
        return ("earnings" if "2.02" in its else "agreement" if "1.01" in its else "management" if "5.02" in its
                else "other8k")
    if form in ("424B5", "424B4", "S-1", "S-3", "S-3ASR"):
        return "offering"
    return "report" if form in ("10-Q", "10-K") else None


def reacting_session(days, at_iso):
    """Index of the session that reacts to a filing: the same day when it was filed before the New York
    close, otherwise the next session. days: ordinals of the stock's sessions."""
    at = datetime.fromisoformat(at_iso.replace("Z", "+00:00")).astimezone(NY)
    return bisect.bisect_left(days, at.date().toordinal() + (1 if at.hour >= outside.close_hour(at.date()) else 0))


def filing_study(bars, sec, seed=11):
    """For every dated filing of the US companies: how far the stock moved in the session that reacted to
    it, against ordinary days of the same stocks, and whether the next session kept going. Returns
    {ordinary: {...}, kinds: {kind: {...}}} in percent, with 90% intervals from resampling the cases."""
    book = bars.get("t", bars)
    idx = book.get(INDEX["us"]) or {}
    imap = dict(zip(idx.get("d", []), idx.get("c", [])))
    rows, ordinary = {k: [] for k in FILING_PRIORITY}, []
    for t, v in (sec or {}).items():
        b = book.get(t)
        if not b or len(b.get("d", [])) < 300:
            continue
        days = [date.fromisoformat(d).toordinal() for d in b["d"]]
        r = _ret(np.array(b["c"], dtype=float))
        mk = np.array([(imap[b["d"][i]] / imap[b["d"][i - 1]] - 1) * 100 if i and imap.get(b["d"][i]) and imap.get(b["d"][i - 1])
                       else 0.0 for i in range(len(days))])
        adj = r - mk
        ev = {}
        for at, form, items in v.get("f", []):
            kind = filing_kind(form, items)
            i = reacting_session(days, at)
            if kind and VOL_SPAN + 2 <= i < len(days) - 1 and abs(r[i]) <= BAD_MOVE:
                if i not in ev or FILING_PRIORITY.index(kind) < FILING_PRIORITY.index(ev[i]):
                    ev[i] = kind
        for i, kind in ev.items():
            hc = habit_one(r[max(1, i - HABIT_DAYS):i]) if i >= 41 else None
            rows[kind].append((t, r[i], adj[i], adj[i + 1], hc))
        ordinary += [r[i] for i in range(VOL_SPAN + 2, len(days) - 1) if i not in ev and i - 1 not in ev and abs(r[i]) <= BAD_MOVE]
    if len(ordinary) < 500:
        return None
    o = np.array(ordinary)
    pct = lambda v: round(100 * float(np.mean(v)), 1)
    rng = np.random.default_rng(seed)

    def span(x, f):
        x = np.asarray(x, dtype=float)
        b = [f(x[rng.integers(0, len(x), len(x))]) for _ in range(BOOT)]
        return round(float(np.percentile(b, 5)), 1), round(float(np.percentile(b, 95)), 1)

    out = {"ordinary": {"n": int(len(o)), "flat": pct(np.abs(o) <= FLAT), "up": pct(o > UP), "down": pct(o < -UP),
                        "medianAbs": round(float(np.median(np.abs(o))), 2)}, "kinds": {}}
    for kind, got in rows.items():
        if len(got) < 15:
            continue
        r, a, nxt = (np.array([g[k] for g in got]) for k in (1, 2, 3))
        flo, fhi = span(np.abs(r) <= FLAT, lambda v: 100 * np.mean(v))
        alo, ahi = span(a, np.mean)
        cont = nxt * np.sign(a)
        out["kinds"][kind] = {"n": len(got), "stocks": len({g[0] for g in got}), "flat": pct(np.abs(r) <= FLAT),
                              "flatLow": flo, "flatHigh": fhi, "up": pct(r > UP), "down": pct(r < -UP),
                              "medianAbs": round(float(np.median(np.abs(r))), 2), "adj": round(float(a.mean()), 2),
                              "adjLow": alo, "adjHigh": ahi, "nextSame": pct(cont > 0)}
        # The fast lesson of a kind of filing: calling its more common direction on the session that reacts,
        # against the live habit on the very same sessions. Kept with its interval, and with the worst result
        # left when any one company is taken out, so that one stock cannot make a rule for all.
        hab = [g for g in got if g[4] is not None]
        if len(hab) >= 15:
            hr = np.array([g[1] for g in hab])
            lean = "up" if np.mean(hr > UP) >= np.mean(hr < -UP) else "down"
            ok = (hr > UP) if lean == "up" else (hr < -UP)
            hok = judged(np.array([g[4] for g in hab]), hr)
            gain = ok.astype(float) - hok.astype(float)
            glo, ghi = span(gain, lambda v: 100 * np.mean(v))
            names = sorted({g[0] for g in hab})
            drop = [100 * float(np.mean([x for g, x in zip(hab, gain) if g[0] != nm])) for nm in names
                    if any(g[0] != nm for g in hab)] if len(names) > 1 else []
            out["kinds"][kind].update(lean=lean, leanHit=pct(ok), habitHit=pct(hok), gain=round(100 * float(gain.mean()), 1),
                                      gainLow=glo, gainHigh=ghi, gainDropOne=round(min(drop), 1) if drop else None,
                                      judged=len(hab))
    return out
