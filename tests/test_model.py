"""Checks for the forecasting model and its grading. Run: python tests/test_model.py"""
import os
import sys
from datetime import date, timedelta

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
import model  # noqa: E402


def make(n_stocks=14, n_days=900, signal=0.0, seed=1, market="us"):
    """Synthetic bars: every stock is noise around its market, plus `signal` times yesterday's move of the
    sector fund (a planted, learnable effect)."""
    rng = np.random.default_rng(seed)
    days, d = [], date(2022, 1, 3)
    while len(days) < n_days:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    def series(r, role, gap=None):
        c = 100 * np.cumprod(1 + r / 100)
        o = np.concatenate([[c[0]], c[:-1]]) * (1 + (gap if gap is not None else np.zeros(len(c))) / 100)
        return {"d": days, "o": [float(x) for x in o], "h": [float(x) for x in c], "l": [float(x) for x in c],
                "c": [float(x) for x in c], "v": [1] * len(c), "role": role}
    idx = rng.normal(0, 1.0, n_days)
    fund = rng.normal(0, 1.2, n_days)
    book = {model.INDEX["us"]: series(idx, "bench"), model.INDEX["ta"]: series(rng.normal(0, 1, n_days), "bench"),
            "ITA": series(fund, "bench")}
    sectors = {}
    for k in range(n_stocks):
        vol = 1.0 + 0.25 * k
        lead = np.concatenate([[0.0], fund[:-1]])
        gap = rng.normal(0, 0.4 * vol, n_days)                       # the day opens somewhere, then goes its own way
        r = gap + rng.normal(0, vol, n_days) + signal * vol * lead / 1.2
        name = f"S{k}" + (".TA" if market == "ta" else "")
        book[name] = series(r, "watch", gap)
        sectors[name] = "defense"
    return {"t": book}, sectors


def main():
    bars, sectors = make()
    data = model.build(bars, sectors)
    assert data["X"].shape[1] == len(model.FEATURES) and len(data["names"]) == 14

    # nothing in a row may come from that day or later: cutting the future off leaves earlier rows unchanged
    cut = {"t": {t: {k: (v[:700] if isinstance(v, list) else v) for k, v in b.items()} for t, b in bars["t"].items()}}
    short = model.build(cut, sectors)
    k = short["day"].max()
    for name in short["names"]:
        a = data["X"][(data["tk"] == data["names"].index(name)) & (data["day"] <= k)]
        b = short["X"][short["tk"] == short["names"].index(name)]
        morning = [model.FEATURES.index(f) for f in model.VARIANTS["morning"]]
        assert a.shape == b.shape and np.allclose(a[:, morning], b[:, morning]), name
    # and the features of a day do not move when that day's own close changes
    bumped = {"t": {t: dict(b, c=b["c"][:-1] + [b["c"][-1] * 1.3]) for t, b in bars["t"].items()}}
    last = model.build(bumped, sectors)
    assert np.allclose(last["X"][:, morning], data["X"][:, morning])

    # pure noise: no variant is ever promoted, whatever the seed
    for seed in (1, 2, 3):
        m = model.train(make(seed=seed)[0], sectors, "2026-12-12")
        assert m["grades"] and not any(g["promote"] for g in m["grades"]), [(g["variant"], g["devEdge"]) for g in m["grades"]]
        assert not any(f["promote"] for f in m["fits"].values())
        g = [g for g in m["grades"] if g["variant"] == "morning"][0]
        assert abs(g["edge"]) < 3 and abs(g["skill"]) < 3, g

    # a real, learnable effect is found, graded as better than habit out of sample, and promoted
    bars2, _ = make(signal=0.5, seed=5)
    m = model.train(bars2, sectors, "2026-12-12")
    g = [g for g in m["grades"] if g["variant"] == "morning"][0]
    beta = dict(zip(m["fits"]["us:morning"]["features"], m["fits"]["us:morning"]["beta"]))
    assert beta["sector"] > 0.3 and g["devEdge"] >= model.PROMOTE_EDGE and g["devLow"] > 0 and g["holdEdge"] > 0 and g["promote"], (beta, g)
    assert m["fits"]["us:morning"]["promote"] and not m["fits"]["us:open"]["promote"], "the open variant is a study only"
    op = [g for g in m["grades"] if g["variant"] == "open"][0]
    assert 40 < op["rest"]["same"] < 60, "with random gaps the rest of the session is a coin flip"

    # live use: probabilities add up sensibly and lean the way the features point
    calm = model.predict(m, "us", "morning", {"sector": 0.0}, 0.6)
    jumpy = model.predict(m, "us", "morning", {"sector": 0.0}, 3.0)
    pushed = model.predict(m, "us", "morning", {"sector": 2.0}, 3.0)
    assert calm["flat"] > 0.9 > jumpy["flat"] and pushed["up"] > jumpy["up"] + 0.1 and pushed["down"] < jumpy["down"]
    assert model.predict(m, "ta", "morning", {}, 1.0) is None and model.predict(None, "us", "morning", {}, 1.0) is None

    # a break in the feed (prices jumping a hundredfold) is dropped, not learned from
    broken = {"t": dict(bars["t"])}
    b = dict(broken["t"]["S0"])
    b["c"] = b["c"][:400] + [x * 100 for x in b["c"][400:]]
    b["o"] = b["o"][:400] + [x * 100 for x in b["o"][400:]]
    broken["t"]["S0"] = b
    d2 = model.build(broken, sectors)
    assert np.abs(d2["r"]).max() < model.BAD_MOVE and np.abs(d2["X"]).max() <= 5
    print("model: all checks passed")


if __name__ == "__main__":
    main()


def filings():
    """Results filed after the close are followed by a big move either way; ordinary days are calm."""
    rng = np.random.default_rng(4)
    days, d = [], date(2022, 1, 3)
    while len(days) < 900:
        if d.weekday() < 5:
            days.append(d)
            d += timedelta(days=1)
        else:
            d += timedelta(days=1)
    book, sec = {"^GSPC": {"d": [x.isoformat() for x in days], "c": [100.0] * 900, "o": [100.0] * 900}}, {}
    for name in ("AAA", "BBB", "CCC"):
        r = rng.normal(0, 1.0, 900)
        rows = []
        for k in range(30, 880, 20):                       # results on day k after the close; day k+1 reacts
            r[k + 1] = rng.choice([-1, 1]) * 7.0
            rows.append([days[k].isoformat() + ("T20:05:00Z" if 3 < days[k].month < 11 else "T21:05:00Z"), "8-K", "2.02,9.01"])
        rows.append([days[100].isoformat() + "T15:00:00Z", "8-K", "5.02"])    # filed in the morning: the same day reacts
        c = 100 * np.cumprod(1 + r / 100)
        book[name] = {"d": [x.isoformat() for x in days], "c": [float(x) for x in c], "o": [float(x) for x in c]}
        sec[name] = {"f": sorted(rows)}
    return {"t": book}, sec, days


def test_filings():
    bars, sec, days = filings()
    # 16:05 in New York is after the close in summer and in winter, whatever the clock in London says
    ords = [x.toordinal() for x in days]
    july = next(i for i, x in enumerate(days) if x.month == 7 and x.year == 2023)
    jan = next(i for i, x in enumerate(days) if x.month == 1 and x.year == 2023)
    assert model.reacting_session(ords, days[july].isoformat() + "T20:05:00Z") == july + 1
    assert model.reacting_session(ords, days[jan].isoformat() + "T21:05:00Z") == jan + 1
    assert model.reacting_session(ords, days[jan].isoformat() + "T20:05:00Z") == jan, "15:05 in New York: the same session"
    f = model.filing_study(bars, sec)
    e, o = f["kinds"]["earnings"], f["ordinary"]
    assert e["n"] == 3 * 43 and e["stocks"] == 3 and e["flat"] == 0.0 and e["medianAbs"] == 7.0 and 40 < e["up"] < 60, e
    assert o["flat"] > 80 and "management" not in f["kinds"], "too few cases of a kind are not reported"
    assert e["judged"] > 100 and e["habitHit"] < 15 and e["gain"] > 25 and e["gainLow"] > 0, e   # the habit says "in range"
    assert model.filing_kind("8-K", "1.01, 9.01") == "agreement" and model.filing_kind("424B5", "") == "offering"
    assert model.filing_kind("4", "") is None and model.filing_study(bars, {}) is None
    print("model: filing checks passed")


def pair(linked, n_days=1000, seed=5):
    """A company listed in Tel Aviv and in New York. Its worth moves while Tel Aviv trades and again after it
    closes; New York's close has both. linked=False: New York's price is Tel Aviv's plus noise that says nothing."""
    rng = np.random.default_rng(seed)
    days, d = [], date(2022, 1, 3)
    while len(days) < n_days:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    worth, home, open_, away = 100.0, [], [], []
    for _ in range(n_days):
        open_.append(worth)
        worth *= np.exp(rng.normal(0, 0.012))
        home.append(worth * 100)                               # in agorot
        after = np.exp(rng.normal(0, 0.012))
        away.append(worth * after * 1.02 / 3.5)                # in dollars, and always 2% dearer there
        if linked:
            worth *= after
    b = lambda c, o=None: {"d": days, "c": c, "o": o or c, "h": c, "l": c, "v": [1] * n_days, "role": "watch"}
    return {"t": {"ESLT.TA": b(home, [x * 100 for x in open_]), "ESLT": b(away), "ILS=X": b([3.5] * n_days)}}


def test_dual():
    bars = pair(True)
    h, a, fx = (bars["t"][k] for k in ("ESLT.TA", "ESLT", "ILS=X"))
    gaps = model.dual_gaps(h, a, fx)
    assert len(gaps) == len(h["d"]) + 1 and gaps[0] is None and gaps[10] is None and gaps[-1] is not None
    r = [None] + [(y / x - 1) * 100 for x, y in zip(h["c"], h["c"][1:])]
    k = [i for i in range(100, len(r)) if gaps[i] is not None]
    assert abs(np.mean([gaps[i] for i in k])) < 0.2, "the usual 2% difference between the two is not a gap"
    assert np.corrcoef([gaps[i] for i in k], [r[i] for i in k])[0, 1] > 0.6
    # New York's price older than the last one here says nothing: a holiday there, or Tel Aviv already trading today
    cut = lambda b, n: dict(b, d=b["d"][:n], c=b["c"][:n], o=b["o"][:n])
    n = len(h["d"])
    assert model.dual_gaps(h, cut(a, n - 1), fx)[-1] is None and model.dual_now(h, cut(a, n - 1), fx, None, 100.0) is None
    st = model.dual_study(bars)["ESLT.TA"]
    assert st["on"] and st["gain"] > 8 and st["devLow"] > 0 and st["usedHit"] > st["usedHabit"] + 10, {k: v for k, v in st.items() if k != "fit"}
    assert st["toOpen"] > 0.7 and abs(st["afterOpen"]) < 0.2 * st["toOpen"], ("in this world all of it is gone at the opening price", st["toOpen"], st["afterOpen"])
    assert abs(st["said"] - st["usedHit"]) < 6, ("the stated chance is the measured one", st["said"], st["usedHit"])
    now = model.dual_now(h, a, fx, st["fit"], 100.0)
    assert abs(now["gap"] - gaps[-1]) < 0.1 and now["day"] == a["d"][-1] and now["home"] == round(h["c"][-1] / 100, 2)
    up = dict(a, c=a["c"][:-1] + [h["c"][-1] / 100 * 1.02 / 3.5 * 1.03])          # New York 3% above
    dn = dict(a, c=a["c"][:-1] + [h["c"][-1] / 100 * 1.02 / 3.5 * 0.97])
    even = dict(a, c=a["c"][:-1] + [h["c"][-1] / 100 * 1.02 / 3.5])
    got = [model.dual_now(h, x, fx, st["fit"], 100.0) for x in (up, dn, even)]
    assert got[0]["call"] == "up" and got[1]["call"] == "down" and "call" not in got[2] and got[0]["rate"] >= 60, got
    assert "call" not in model.dual_now(h, up, fx, None, 100.0)                     # no fit, no call: only the gap
    # shekels instead of agorot, as the live closes come, give the same answer
    assert model.dual_now(dict(h, c=[x / 100 for x in h["c"]]), up, fx, st["fit"])["call"] == "up"
    off = model.dual_study(pair(False))["ESLT.TA"]
    assert not off["on"] and off["gain"] < 3, {k: v for k, v in off.items() if k != "fit"}
    assert model.dual_study({"t": {}}) == {}
    print("model: New York listing checks passed")


if __name__ == "__main__":
    test_filings()
    test_dual()
