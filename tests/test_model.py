"""Checks for the forecasting model and its grading. Run: python tests/test_model.py"""
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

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
    json.dumps(m)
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


def test_rates():
    """The measured percentages: right for a stock whose odds are known, and only from sessions that are over."""
    rng = np.random.default_rng(9)
    days = []
    d = date(2022, 1, 3)
    while len(days) < 900:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    vols = [0.6, 0.9, 1.2, 1.6, 2.2, 3.0, 4.0, 1.0, 1.4, 1.9]
    book = {f"T{i}": {"d": days, "c": [float(x) for x in 100 * np.cumprod(1 + rng.normal(0, v, 900) / 100)], "role": "watch" if i < 5 else "peer"}
            for i, v in enumerate(vols)}
    got = model.rate_study({"t": book})
    json.dumps(got)
    assert got["1"]["n"] == 10 * (900 - 61) and got["5"]["n"] == 10 * (900 - 65), got
    for b, hit in got["1"]["flat"].items():       # a steady stock stays within 1.5% about as often as its rate says
        assert abs(hit - (int(b) + 2.5)) < 9, (b, hit)
    assert all(38 <= v <= 52 for v in got["1"]["move"].values()) and set(got["1"]["move"]) <= {"40", "45", "50"}, got["1"]["move"]
    # what the site calls a rate is what the study measured by
    import scan
    closes = list(zip(days, book["T3"]["c"]))
    for i in (100, 400, 777):
        r = model._ret(np.array([c for _, c in closes[:i]]))
        k, q = model.habit_rate(r[-60:])
        rt = scan.call_rates(scan.base_rates(closes[:i]))
        lean = max(("up", "down"), key=lambda x: rt[x])
        want = lean if rt[lean] >= rt["flat"] + scan.BASE_MARGIN else "flat"
        assert ("up", "down", "flat")[k] == want and abs(rt[want] - q) < 1e-9, (i, k, q, rt)
    # a break in the feed is no session, benches are not counted, and too little is no table
    broken = json.loads(json.dumps(book))
    broken["T0"]["c"][500:] = [c * 100 for c in broken["T0"]["c"][500:]]
    broken["^X"] = dict(book["T1"], role="bench")
    less = model.rate_study({"t": broken})
    assert less["1"]["n"] == got["1"]["n"] - 1 and less["5"]["n"] == got["5"]["n"] - 5, (less["1"]["n"], less["5"]["n"])
    assert model.rate_study({"t": {"T0": book["T0"]}}) is None
    print("model: measured percentages checks passed")


if __name__ == "__main__":
    test_rates()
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
    json.dumps(f)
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
    json.dumps(st)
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


def evenings(linked, n_days=420, n_stocks=14, seed=9):
    """American stocks whose evening trading shows part of the next day (linked), or shows nothing of it, and an index
    future whose night does the same for all of them."""
    from zoneinfo import ZoneInfo
    rng, ny = np.random.default_rng(seed), ZoneInfo("America/New_York")
    days, d = [], date(2025, 1, 6)
    while len(days) < n_days:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    names = [f"S{i}" for i in range(n_stocks)]
    price, bars_, hours = {t: 100.0 for t in names}, {t: [] for t in names}, {t: {} for t in names}
    night = rng.normal(0, 0.006, n_days + 1) * (rng.random(n_days + 1) < 0.5)      # the market's own news of each night
    fut, level = {}, 20000.0
    ev = {t: 0.0 for t in names}
    for i, day in enumerate(days):
        for t in names:
            told = ev[t] + (night[i] if linked else 0.0)
            price[t] *= np.exp(told + rng.normal(0, 0.012))
            ev[t] = float(rng.normal(0, 0.03)) if rng.random() < 0.15 else float(rng.normal(0, 0.001))      # results, on some evenings
            seen = ev[t] if linked else float(rng.normal(0, 0.01))
            bars_[t].append((day.isoformat(), price[t]))
            hours[t][day.isoformat()] = [round(price[t], 4), [None, None, None, round(price[t] * np.exp(seen), 4)], [None] * 6]
        h16 = int(datetime(day.year, day.month, day.day, 16, tzinfo=ny).timestamp()) // 3600
        fut[str(h16 - 1)] = level
        level *= np.exp(night[i + 1])
        nxt = days[i + 1] if i + 1 < n_days else day + timedelta(days=1)
        fut[str(int(datetime(nxt.year, nxt.month, nxt.day, 2, tzinfo=ny).timestamp()) // 3600 - 1)] = level
    book = {t: {"d": [x for x, _ in v], "c": [c for _, c in v], "o": [c for _, c in v], "role": "watch" if t in names[:5] else "peer"} for t, v in bars_.items()}
    return {"t": book}, {"s": {t: {"x": x} for t, x in hours.items()}, "f": {"NQ=F": {"x": fut}}}


def test_outside():
    x = {"2026-12-18": [100.0, [101.0, None, 102.0, None], [None] * 6], "2026-12-20": [None, [None] * 4, [None] * 6, [None] * 5 + [None, 103.0, None]],
         "2026-12-21": [None, [None] * 4, [None, 104.0, None, 105.0, None, 106.0], [None, 103.5, 109.0] + [None] * 5]}
    ref, path = model.outside_path(x, sorted(x), "2026-12-18", "2026-12-21")
    assert ref == 100.0 and path == {"night": 103.5, "5": 104.0, "6": 104.0, "7": 105.0, "8": 105.0, "9": 106.0}, path     # 02:00 on Monday, not 03:00
    ref, path = model.outside_path(dict(x, **{"2026-12-20": [None, [None] * 4, [None] * 6]}), sorted(x), "2026-12-18", "2026-12-18")
    assert path["night"] == 102.0
    h = int(datetime(2026, 12, 21, 7, tzinfo=timezone.utc).timestamp()) // 3600          # 02:00 in New York, in winter
    assert model.future_at({h - 1: 5.0, h: 6.0}, date(2026, 12, 21), 2) == 5.0 and model.future_at({h - 3: 4.0}, date(2026, 12, 21), 2) == 4.0
    assert model.future_at({h: 6.0}, date(2026, 12, 21), 2) is None
    st = model.outside_study(*evenings(True))["night"]
    grades = {k: v for k, v in st.items() if k != "fit"}
    assert st["on"] and st["usedHit"] > st["usedHabit"] + 5 and st["devLow"] > 0 and st["hitAll"] > st["habitAll"], grades
    assert 0.6 < st["fit"]["beta"][0] < 1.1 and st["fit"]["beta"][1] > 0.4, st["fit"]["beta"]
    assert abs(st["over"]) < 8 and set(model.outside_study(*evenings(True))) <= set(model.OUT_MOMENTS)
    assert st["left"] is None, "these days open at their close"
    bars_, hours_ = evenings(True)
    for b in bars_["t"].values():                    # half of every day's way is made before the open, and half after it
        b["o"] = [b["c"][0]] + [round((a * c) ** 0.5, 6) for a, c in zip(b["c"], b["c"][1:])]
    half = model.outside_study(bars_, hours_)["night"]["left"]
    assert half["n"] >= 100 and half["share"] > 55 and half["avg"] > 0, half
    up, dn = model.outside_call(6.0, 0.5, 1.8, st), model.outside_call(-6.0, -0.5, 1.8, st)
    assert up["call"] == "up" and dn["call"] == "down" and up["rate"] > 60 and model.outside_call(0.05, 0.0, 1.8, st) is None, (up, dn)
    assert model.outside_call(60.0, 0.0, 1.8, st)["mu"] == round(4 * st["fit"]["beta"][0], 2) and model.outside_call(6.0, 0.0, 1.8, {}) is None
    # a stock with a month of sessions: graded with the old ones' fit, and out as soon as a dozen of its calls fall behind its habit
    bars_, hours_ = evenings(True)
    last = sorted(hours_["s"][next(iter(hours_["s"]))]["x"])[-60:]
    old_ = next(t for t, b in bars_["t"].items() if b["role"] == "watch")
    cut = lambda t, turn=1: {"role": "watch", "d": [d for d in bars_["t"][t]["d"] if d in last], "c": [c for d, c in zip(bars_["t"][t]["d"], bars_["t"][t]["c"]) if d in last], "o": []}
    bars_["t"]["NEW"], hours_["s"]["NEW"] = cut(old_), {"x": {d: v for d, v in hours_["s"][old_]["x"].items() if d in last}}
    wrong = {d: [v[0], [None, None, None, round(v[0] * 2 - v[1][3], 4)], v[2]] for d, v in hours_["s"][old_]["x"].items() if d in last}       # its evenings point the other way
    bars_["t"]["BAD"], hours_["s"]["BAD"] = cut(old_), {"x": wrong}
    bars_["t"]["TINY"], hours_["s"]["TINY"] = {k: (v[-15:] if isinstance(v, list) else v) for k, v in cut(old_).items()}, hours_["s"]["NEW"]
    whole = model.outside_study(bars_, hours_)
    json.dumps(whole)                                # the state is saved with it: a yes or no of numpy's would keep it from being saved
    with_young = whole["night"]
    y = with_young["young"]
    assert set(y) == {"NEW", "BAD"} and y["NEW"]["on"] and y["NEW"]["n"] >= 5, y
    assert y["BAD"]["hit"] < y["NEW"]["hit"] and (not y["BAD"]["on"] or y["BAD"]["n"] < model.OUT_YOUNG_JUDGE), y
    row = lambda n, ok, hok: {"n": n, "ok": ok, "hok": hok}
    st_ = {"night": {"young": {"A": row(6, 3, 6), "B": row(4, 0, 4)}}, "7": {"young": {"A": row(12, 9, 8), "X": row(28, 15, 14)}}, "8": {"young": {"A": row(12, 10, 8), "X": row(24, 11, 13)}}, "9": {}}
    model.judge_young(st_)
    assert [st_[m]["young"]["X"]["on"] for m in "78"] == [False, False], "one answer for the whole morning"
    assert [st_[m]["young"]["A"]["on"] for m in ("night", "7", "8")] == [False, True, True] and st_["night"]["young"]["B"]["on"] is True, st_
    assert with_young["fit"] == st["fit"] and with_young["of"] == st["of"], "they are graded, and teach the rule nothing"
    off = model.outside_study(*evenings(False)).get("night") or {"on": False}
    assert not off["on"], {k: v for k, v in off.items() if k != "fit"}
    assert model.outside_study({"t": {}}, None) == {}
    print("model: outside-hours checks passed")


if __name__ == "__main__":
    test_filings()
    test_dual()
    test_outside()
