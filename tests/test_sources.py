"""The extra news sources: feeds read whole, Finnhub and X. Nothing here touches the network."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scanner"))
for k in ("FINNHUB_API_KEY", "X_BEARER_TOKEN", "GEMINI_API_KEY", "GROQ_API_KEY"):
    os.environ.pop(k, None)
import scan       # noqa: E402
import sources    # noqa: E402

NOW = datetime(2026, 12, 11, 21, 0, tzinfo=timezone.utc)


def rfc(dt):
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


class R:
    def __init__(self, status=200, content=b"", data=None):
        self.status_code, self.content, self._d = status, content, data

    def json(self):
        return self._d


def rss(items):
    body = "".join(
        f"<item><title>{t}</title><link>https://example.com/{i}</link><pubDate>{rfc(at)}</pubDate>"
        f"<description><![CDATA[{d}]]></description>{extra}</item>" for i, (t, d, at, extra) in enumerate(items))
    return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>f</title>{body}</channel></rss>'.encode()


STOCKS = [
    {"id": "amd", "name": "AMD", "nameEn": "AMD", "ticker": "AMD", "status": "traded", "category": "chips",
     "match": ["amd", "advanced micro devices"], "leaders": ["Lisa Su"], "x": ["AMD", "NoSuchOne"]},
    {"id": "ktos", "name": "קרטוס", "nameEn": "Kratos", "ticker": "KTOS", "status": "traded", "category": "defense",
     "match": ["kratos"], "leaders": []},
    {"id": "poli", "name": "בנק הפועלים", "nameEn": "Bank Hapoalim", "ticker": "POLI.TA", "status": "traded",
     "category": "banks", "match": ["הפועלים", "hapoalim"], "leaders": []},
]

# ---- word matching ----------------------------------------------------------
assert not sources.mentions("Amdocs wins a billing deal", ["amd"])
assert sources.mentions("AMD unveils a new chip", ["amd"])
assert sources.mentions("Why AMD's stock fell", ["amd"])
assert sources.mentions("רווחי שיא לפועלים ברבעון", ["פועלים"]) and sources.mentions("בנק הפועלים", ["הפועלים"])
assert not sources.mentions("ההפועליםיות", ["פועלים"])
assert not sources.mentions("Amazon CEO says the Mamdani-backed delivery bill makes business untenable", ["amd"]) and sources.mentions("Will that reveal more Nvidias?", ["nvidia"])
assert sources.mentions("אל-על מגדילה את צי המטוסים", ["אל על"]) and sources.mentions("מטוס של אל־על", ["אל על"]) and sources.mentions("El-Al adds flights", ["el al"])
assert sources.mentions("״נקסט ויז׳ן לא על המדף״", ["נקסט ויז'ן"]) and sources.mentions("תע״א חתמה על חוזה", ['תע"א']) and not sources.mentions("אריתריאה", ["ארית"])
assert sources.tickers_in("Kratos (Nasdaq: KTOS) said") == {"KTOS"}

# ---- feeds ------------------------------------------------------------------
GNW = rss([
    ("Kratos Awarded $50 Million Drone Production Contract", "Kratos Defense (Nasdaq: KTOS) announced today that it received a $50 million production award for target drones.",
     NOW - timedelta(minutes=30), '<category domain="https://www.globenewswire.com/rss/stock">Nasdaq:KTOS</category>'),
    ("Quarterly Update From A Small Company", "Something Corp (NASDAQ: KTOS) wrongly unrelated text", NOW - timedelta(hours=30), ""),
    ("Amdocs Announces Billing Contract", "Amdocs Limited (NASDAQ: DOX) today announced.", NOW - timedelta(minutes=10), ""),
    ("Old Kratos Story", "Kratos (Nasdaq: KTOS)", NOW - timedelta(days=5), ""),
])
GLOBES = rss([
    ("בנק הפועלים מדווח על רווח שיא ומחלק דיבידנד", "הבנק סיכם רבעון חזק עם תשואה להון של 16% והכריז על חלוקת דיבידנד.", NOW - timedelta(hours=1), ""),
    ("הבורסה ננעלה בעליות", "מדדי המניות עלו.", NOW - timedelta(hours=2), ""),
])
calls = []


def get(url, headers=None, params=None, **kw):
    calls.append((url, headers or {}, params or {}))
    if "prnewswire" in url:
        return R(content=GNW)
    if url.endswith("iID=585"):
        return R(content=GLOBES)
    if any(f["url"] == url for f in sources.FEEDS):        # the other feeds have tests of their own below
        return R(content=rss([]))
    if "finnhub" in url:
        assert (headers or {}).get("X-Finnhub-Token") == "fh-secret" and "token" not in (params or {})
        if params["symbol"] == "AMD":
            return R(data=[{"headline": "AMD lands a large AI chip order from a cloud provider", "summary": "Advanced Micro Devices said the order is worth $2 billion over two years.",
                            "source": "Reuters", "url": "https://example.com/a", "datetime": int((NOW - timedelta(minutes=20)).timestamp())},
                           {"headline": "Chip stocks today", "summary": "Sector wrap, AMD not the subject here", "source": "X", "url": "", "datetime": int(NOW.timestamp())},
                           {"headline": "Amdocs and others", "summary": "nothing", "source": "X", "url": "", "datetime": int(NOW.timestamp())}])
        return R(data=[])
    if url.endswith("/users/by/username/AMD"):
        assert headers["Authorization"] == "Bearer x-secret"
        return R(data={"data": {"id": "111", "name": "AMD"}})
    if url.endswith("/users/by/username/NoSuchOne"):
        return R(404)
    if url.endswith("/users/111/tweets"):
        if params.get("since_id"):
            return R(data={"meta": {"result_count": 0}})
        return R(data={"data": [{"id": "900", "text": "We are proud to announce a multi-year agreement to supply AI accelerators to a major partner.",
                                 "created_at": (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")},
                                {"id": "899", "text": "gm", "created_at": (NOW - timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M:%S.000Z")},
                                {"id": "880", "text": "Join us at the conference next week where our CEO will give the keynote address.",
                                 "created_at": (NOW - timedelta(hours=40)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}]})
    raise AssertionError("unexpected request " + url)


ASKED, real_news = [], scan.fetch_news
scan.fetch_news = lambda q, lang, window=None, fresh=False: ASKED.append((q, lang, fresh)) or []
scan.CAPS.clear()
scan.SEARCH.update(engines={}, queries={})
known = set()
out, skip, book, status = scan.extra_sources(STOCKS, known, NOW, None, "2026-12-11", 23, get)
by = {(e["stockId"], e["via"]): e for e in out}
# no keys: the two feeds only, and the keyed sources say so
assert status["finnhub"] == {"s": "no-key"} and status["x"] == {"s": "no-key"}
assert status["prnewswire"]["s"] == "ok" and status["globes"]["s"] == "ok"
assert {"globes", "prnewswire", "cnbc", "orangeslices"} <= {f["id"] for f in sources.FEEDS} <= set(scan.SOURCE_NAMES) and len({f["id"] for f in sources.FEEDS}) == len(sources.FEEDS)
assert all(f["url"].startswith("https://") and f["name"] and f["source"] for f in sources.FEEDS)
assert set(by) == {("ktos", "prnewswire"), ("poli", "globes")}, set(by)
k = by[("ktos", "prnewswire")]
assert k["rule"] == "contract" and k["dir"] == 1 and k["q"] == "" and k["source"] == "PR Newswire" and k["quality"] == 0.9
assert "production award" in k["snippet"] and k["classifiedBy"] == "rules" and k["url"].startswith("https://")
assert k["id"] == scan.event_id("ktos", k["title"])          # the same id a searched copy of the story would get
# first reading of a source: a 30-hour-old item is remembered, not reported; a 5-day-old one is ignored
assert len(skip) == 1 and book["started"] == {f["id"]: "2026-12-11" for f in [*sources.FEEDS, *sources.SITES]}
# the papers that are read whole through the news search: the last day of each, once a scan
assert sorted(ASKED) == sorted((f"site:{f['site']}", "he", True) for f in sources.SITES) and all(status[f["id"]] == {"s": "ok", "items": 0, "new": 0} for f in sources.SITES), (ASKED, status)
paper = [{"title": "הפועלים יחלק דיבידנד של חצי מיליארד שקל - שוק ההון", "source": "TheMarker", "url": "https://t", "at": NOW - timedelta(hours=9)},
         {"title": "המפעל שילם דיבידנד", "source": "TheMarker", "url": "https://t", "at": NOW - timedelta(hours=1)}, {"title": "AMD זינקה ב-9%", "source": "TheMarker", "url": "https://t", "at": NOW - timedelta(hours=2)}]
scan.fetch_news = lambda q, lang, window=None, fresh=False: paper if "themarker" in q else []
got_, _, _, st_ = scan.extra_sources(STOCKS, set(), NOW, {"started": {f["id"]: "2026-12-01" for f in sources.FEEDS}}, "2026-12-11", 23, get)
mine_ = {(e["stockId"], e["source"], e["quality"]) for e in got_ if e["via"] == "s-themarker"}
assert mine_ == {("poli", "TheMarker", 1.0), ("amd", "TheMarker", 1.0)} and st_["s-themarker"]["items"] == 3, (mine_, st_["s-themarker"])
assert {e["id"] for e in got_ if e["via"] == "s-themarker"} == {scan.event_id("poli", paper[0]["title"]), scan.event_id("amd", paper[2]["title"])}, "the same id a search by the company's name gives it"


def down(*a, **k):
    raise scan.net.Late("late")


scan.fetch_news = down
_, _, _, st_ = scan.extra_sources(STOCKS, set(), NOW, None, "2026-12-11", 23, get)
assert all(st_[f["id"]]["s"] == "error" for f in sources.SITES) and st_["globes"]["s"] == "ok"
scan.fetch_news = lambda *a, **k: []
assert not any(e["stockId"] == "amd" for e in out)            # "Amdocs" is not AMD
# a second scan brings nothing twice
out2, skip2, book, status = scan.extra_sources(STOCKS, known, NOW, book, "2026-12-11", 23, get)
assert out2 == [] and skip2 == [] and status["prnewswire"]["new"] == 0

# after the first day a late item from a known source is taken, and one scan takes at most SOURCE_CAP
many = rss([(f"Kratos wins order number {i} for drones", "Kratos (Nasdaq: KTOS) " + "details " * 10, NOW - timedelta(hours=5, minutes=i), "") for i in range(14)])
get_many = lambda url, **kw: R(content=many if "prnewswire" in url else rss([]))
out3, _, book, status = scan.extra_sources(STOCKS, known, NOW, book, "2026-12-12", 23, get_many)
assert len(out3) == scan.SOURCE_CAP and status["prnewswire"] == {"s": "ok", "items": 14, "new": scan.SOURCE_CAP}
out4, _, book, _ = scan.extra_sources(STOCKS, known, NOW, book, "2026-12-12", 23, get_many)
assert len(out4) == 4

# a feed that refuses: reported by code only, the scan goes on
def refusing(url, **kw):
    if url.endswith("iID=585"):
        raise ConnectionError("HTTPSConnectionPool(host='x', url=/secret?token=abc)")
    return R(503)
_, _, _, status = scan.extra_sources(STOCKS, set(), NOW, None, "2026-12-11", 23, refusing)
assert status["globes"] == {"s": "error", "why": "ConnectionError"} and status["prnewswire"] == {"s": "error", "why": "HTTP 503"}

# ---- clocks -------------------------------------------------------------------
# Bing says GMT and means Pacific time, by way of Finnhub Seeking Alpha is five hours off and Benzinga four; an outlet that mends its clock is believed
utc = lambda *a: datetime(*a, tzinfo=timezone.utc)
assert sources.right_times([utc(2026, 12, 21, 13, 56)], sources.BING_CLOCK, utc(2026, 12, 21, 22, 10)) == [utc(2026, 12, 21, 21, 56)]
assert sources.right_times([utc(2027, 7, 1, 10, 0)], sources.BING_CLOCK, utc(2027, 7, 1, 20, 0)) == [utc(2027, 7, 1, 17, 0)], "summer time"
mended = [utc(2026, 12, 21, 21, 56), utc(2026, 12, 20, 9, 0)]
assert sources.right_times(mended, sources.BING_CLOCK, utc(2026, 12, 21, 22, 10)) == mended and sources.right_times([], sources.BING_CLOCK) == []
stamp = lambda t: int(t.timestamp())
now_ = datetime.now(timezone.utc).replace(microsecond=0)
ago = lambda h: now_ - timedelta(hours=h)
new_york = now_.astimezone(sources.ZoneInfo("America/New_York")).utcoffset()
fh_ = sources.finnhub_news("AMD", "k", "2026-12-10", "2026-12-11", lambda url, **kw: R(data=[
    {"headline": "From Seeking Alpha", "source": "SeekingAlpha", "datetime": stamp(ago(1) + new_york)}, {"headline": "From Benzinga", "source": "Benzinga", "datetime": stamp(ago(5))},
    {"headline": "From Yahoo", "source": "Yahoo", "datetime": stamp(ago(2))}]))
assert {it["title"]: it["at"] for it in fh_} == {"From Seeking Alpha": ago(1), "From Benzinga": ago(1), "From Yahoo": ago(2)}, fh_
real_get, pacific = scan.requests.get, now_.astimezone(sources.BING_CLOCK).utcoffset()
bing = lambda at: (b'<?xml version="1.0"?><rss version="2.0"><channel><title>b</title><item><title>Kratos wins</title><link>https://x/1</link><pubDate>'
                   + rfc(at).encode() + b"</pubDate></item><item><title>No date</title><link>https://x/2</link></item></channel></rss>")
scan.requests.get = lambda url, **kw: R(content=bing(ago(1) + pacific))
got_b = {it["title"]: it["at"] for it in scan.fetch_bing("Kratos", "en")}
assert got_b["Kratos wins"] == ago(1) and abs(got_b["No date"] - now_) < timedelta(minutes=1), got_b
scan.requests.get = lambda url, **kw: R(content=bing(ago(1)))
assert scan.fetch_bing("Kratos", "en")[0]["at"] == ago(1), "a clock that was mended"
scan.requests.get = real_get
kept = [{"via": "bing", "at": "2026-12-28T20:15:00Z", "foundAt": "2026-12-29T04:30:00Z"}, {"via": "bing", "at": "2026-12-28T03:00:00Z", "foundAt": "2026-12-28T04:30:00Z"},
        {"via": "finnhub", "source": "SeekingAlpha", "at": "2026-12-21T14:02:00Z", "foundAt": "2026-12-21T19:20:00Z"}, {"via": "google", "at": "2026-12-21T04:00:00Z", "foundAt": "2026-12-21T19:20:00Z"}]
book_c = {"lags": [{"via": "bing", "h": 8.4}, {"via": "google", "h": 9.0}]}
kept.append({"via": "bing", "at": "2027-01-02T18:00:00Z", "foundAt": "2027-01-03T04:30:00Z"})              # found since: its clock was right at the door
scan.mend_times(kept, book_c)
assert [e["at"] for e in kept] == ["2026-12-29T04:15:00Z", "2026-12-28T03:00:00Z", "2026-12-21T19:02:00Z", "2026-12-21T04:00:00Z", "2027-01-02T18:00:00Z"] and [x["h"] for x in book_c["lags"]] == [0.4, 9.0]

# a feed that refuses an hour in a row is asked again only after six hours, and its last answer stands until then
book_, asked = None, []
def one_bad(url, **kw):
    asked.append(url)
    return R(403) if "twz.com" in url else R(content=rss([]))
for k_ in range(scan.FEED_TRIES + 2):
    _, _, book_, st_ = scan.extra_sources(STOCKS, set(), NOW + timedelta(minutes=5 * k_), book_, "2026-12-11", 23, one_bad)
assert sum("twz.com" in u for u in asked) == scan.FEED_TRIES and st_["twz"] == {"s": "error", "why": "HTTP 403", "rest": True}, (st_["twz"], book_["rest"])
_, _, book_, st_ = scan.extra_sources(STOCKS, set(), NOW + timedelta(hours=8), book_, "2026-12-12", 5, lambda url, **kw: R(content=rss([])))
assert st_["twz"]["s"] == "ok" and "twz" not in book_["rest"], "it answers again"

# one that refused once is asked on the wide scans alone for a day: reading every paper every five minutes may be more than it likes
book_, asked = None, []
once = lambda url, **kw: asked.append(url) or (R(403) if "maariv" in url and len([u for u in asked if "maariv" in u]) == 1 else R(content=rss([])))
turn_ = lambda minutes, wide: scan.extra_sources(STOCKS, set(), NOW + timedelta(minutes=minutes), book_, "2026-12-11", 23, once, None, wide)
for minutes, wide, count, state_ in ((0, False, 1, "error"), (5, False, 1, "error"), (10, True, 2, "ok"), (15, False, 2, "ok"), (20 + 24 * 60, False, 3, "ok")):
    _, _, book_, st_ = turn_(minutes, wide)
    assert sum("maariv" in u for u in asked) == count and st_["maariv"]["s"] == state_ and "rest" not in st_["maariv"] and st_["ynet"]["s"] == "ok", (minutes, asked, st_["maariv"])

# a feed whose answer drips holds its own thread, and not the scan: the others are read, and and when that happens twice in a row it rests
import threading, time
hold, limit, scan.FEED_SECONDS = threading.Event(), scan.FEED_SECONDS, 0.4
def dripping(url, **kw):
    if "maariv" in url:
        hold.wait(20)
    return R(content=rss([("Kratos wins a big order", "", NOW - timedelta(minutes=5), "")] if "cnbc" in url else []))
t0 = time.monotonic()
got_, _, slow_, st_ = scan.extra_sources(STOCKS, set(), NOW, {"started": {"cnbc": "2026-12-01"}}, "2026-12-11", 23, dripping)
assert time.monotonic() - t0 < 5 and st_["maariv"]["why"] == "slow" and slow_["rest"]["maariv"] == {"n": scan.FEED_TRIES // 2} and [e["via"] for e in got_] == ["cnbc"] and st_["ynet"]["s"] == "ok", st_
_, _, slow_, st_ = scan.extra_sources(STOCKS, set(), NOW, slow_, "2026-12-11", 23, dripping)
assert slow_["rest"]["maariv"]["until"] > scan.iso(NOW + timedelta(hours=5)), "twice in a row: it is left alone for six hours"
hold.set()
scan.FEED_SECONDS = limit
# a page in place of a feed is no empty feed
_, _, _, st_ = scan.extra_sources(STOCKS, set(), NOW, None, "2026-12-11", 23, lambda url, **kw: R(content=b"<html><body>Are you human?</body></html>" if "ynet" in url else rss([])))
assert st_["ynet"] == {"s": "error", "why": "not a feed"} and st_["maariv"] == {"s": "ok", "items": 0, "new": 0}, st_

# the press: a stock named in the headline; a trade paper may name it in its opening; general news by its own rules; a namesake is left out
press = {"cnbc": rss([("Kratos shares jump as drone orders grow", "", NOW - timedelta(minutes=5), ""), ("Fed raises rates by a quarter point", "", NOW - timedelta(minutes=5), ""),
                      ("A day at the market", "Kratos is mentioned here only", NOW - timedelta(minutes=5), "")]),
         "breakingdefense": rss([("Army picks two firms for target drones", "WASHINGTON: The Army has chosen Kratos and another firm to build the next target drone, officials said.", NOW - timedelta(minutes=5), ""),
                                 ("Navy plans a new ship", "WASHINGTON: " + "The Navy said so. " * 30 + "Kratos was not picked.", NOW - timedelta(minutes=5), ""),
                                 ("Fed raises rates and the Pentagon pays", "", NOW - timedelta(minutes=5), "")])}
where = {f["url"]: f["id"] for f in sources.FEEDS}
out_, _, _, st_ = scan.extra_sources([dict(STOCKS[1], notMatch=["kratos wine"])], set(), NOW, {"started": {f["id"]: "2026-12-01" for f in sources.FEEDS}}, "2026-12-11", 23,
                                     lambda url, **kw: R(content=press.get(where.get(url)) or rss([])), {"id": "macro", "queries": []})
assert sorted((e["via"], e["stockId"], e["title"][:12]) for e in out_) == [("breakingdefense", "ktos", "Army picks t"), ("cnbc", "ktos", "Kratos share"), ("cnbc", "macro", "Fed raises r")], out_
fed = next(e for e in out_ if e["stockId"] == "macro")
assert fed["type"] == "macro" and fed["label"] == "העלאת ריבית" and fed["id"] == scan.event_id("macro", fed["title"]) and st_["cnbc"] == {"s": "ok", "items": 3, "new": 2}
wine = rss([("Kratos Wine opens a shop", "", NOW - timedelta(minutes=5), "")])
assert scan.extra_sources([dict(STOCKS[1], notMatch=["kratos wine"])], set(), NOW, {"started": {"cnbc": "2026-12-01"}}, "2026-12-11", 23, lambda url, **kw: R(content=wine if "cnbc" in url else rss([])))[0] == []

# ---- halts of trading ---------------------------------------------------------
def halt(sym, hour, why, back=""):
    return (sym, "", NOW, f"<ndaq:HaltDate>12/11/2026</ndaq:HaltDate><ndaq:HaltTime>{hour}</ndaq:HaltTime><ndaq:IssueSymbol>{sym}</ndaq:IssueSymbol><ndaq:ReasonCode>{why}</ndaq:ReasonCode>"
            + (f"<ndaq:ResumptionDate>12/11/2026</ndaq:ResumptionDate><ndaq:ResumptionTradeTime>{back}</ndaq:ResumptionTradeTime>" if back else "<ndaq:ResumptionDate /><ndaq:ResumptionTradeTime />"))
halted = lambda *rows: rss(rows).replace(b'<rss version="2.0">', b'<rss version="2.0" xmlns:ndaq="http://www.nasdaqtrader.com/">')
read = lambda *rows: sources.halts(lambda url, **kw: R(content=halted(*rows)))
got_h = read(halt("KTOS", "15:41:07.512", "T1"), halt("ZZZ", "10:00:00", "LUDP", "10:05:00"))
assert got_h[0] == {"ticker": "KTOS", "at": datetime(2026, 12, 11, 20, 41, 7, 512000, tzinfo=timezone.utc), "why": "T1", "back": None} and got_h[1]["back"] == datetime(2026, 12, 11, 15, 5, tzinfo=timezone.utc), got_h
said, hb = scan.halt_alerts(got_h, {}, STOCKS, NOW)
assert len(said) == 1 and "קרטוס" in said[0] and "ב-22:41" in said[0] and "עומדת לפרסם הודעה חשובה (T1)" in said[0] and "יתחדש" not in said[0], said
assert scan.halt_alerts(got_h, hb, STOCKS, NOW + timedelta(minutes=5))[0] == [], "told once"
said, hb = scan.halt_alerts(read(halt("KTOS", "15:41:07.512", "T3", "16:30:00")), hb, STOCKS, NOW + timedelta(minutes=10))
assert said == ["▶️ <b>קרטוס</b>: המסחר יתחדש ב-23:30."], said
assert scan.halt_alerts(read(halt("KTOS", "15:41:07.512", "T3", "16:30:00")), hb, STOCKS, NOW + timedelta(minutes=15))[0] == []
said, _ = scan.halt_alerts(read(*[halt("KTOS", f"15:{10 + 10 * i}:00", "LUDP", f"15:{15 + 10 * i}:00") for i in range(5)]), {}, STOCKS, NOW)
assert len(said) == scan.HALTS_A_DAY and "יתחדש ב-22:15" in said[0], said
assert scan.halt_alerts(read(halt("KTOS", "09:31:00", "LUDP")), {}, STOCKS, NOW)[0] == [], "hours old when first seen"
assert scan.halt_alerts(read(halt("KTOS", "15:41:00", "T1")), {}, [dict(STOCKS[1], muted=True)], NOW)[0] == []
assert "קוד Q9" in scan.halt_alerts(read(halt("KTOS", "15:41:00", "Q9")), {}, STOCKS, NOW)[0][0]

# law firms advertising for clients name tickers every day: not company news
ads = rss([("INVESTOR ALERT: Law Firm Reminds Kratos Investors of Class Action Deadline", "Kratos (Nasdaq: KTOS)", NOW, ""),
           ("Kratos Awarded Navy Contract for Target Drones", "Kratos (Nasdaq: KTOS) said today.", NOW, "")])
got = sources.fetch_feed(next(f for f in sources.FEEDS if f["id"] == "prnewswire"), lambda url, **kw: R(content=ads))
assert [it["title"] for it in got] == ["Kratos Awarded Navy Contract for Target Drones"] and got[0]["tickers"] == ["KTOS"]
# Finnhub: the newest forty, whatever order the answer comes in
rows = [{"headline": f"AMD story {i}", "summary": "", "source": "s", "url": "", "datetime": 1_800_000_000 + i} for i in range(60)]
fh = sources.finnhub_news("AMD", "k", "2026-12-10", "2026-12-11", lambda url, **kw: R(data=rows))
assert len(fh) == 40 and fh[0]["title"] == "AMD story 59" and fh[-1]["title"] == "AMD story 20"

# ---- Finnhub and X, with keys -------------------------------------------------
os.environ["FINNHUB_API_KEY"] = "fh-secret"
os.environ["X_BEARER_TOKEN"] = "x-secret"
known = set()
calls.clear()
out, skip, book, status = scan.extra_sources(STOCKS, known, NOW, {"started": {"finnhub": "2026-12-01", "x": "2026-12-01", "globes": "2026-12-01", "prnewswire": "2026-12-01"}},
                                             "2026-12-11", 23, get)
fh = [e for e in out if e["via"] == "finnhub"]
assert len(fh) == 2 and {e["stockId"] for e in fh} == {"amd"}, [e["title"] for e in fh]
big = next(e for e in fh if "order" in e["title"])
assert big["source"] == "Reuters" and "worth $2 billion" in big["snippet"]
assert not any("POLI" in str(c[2].get("symbol", "")) for c in calls)        # Tel Aviv tickers are not asked of Finnhub
xs = [e for e in out if e["via"] == "x"]
assert len(xs) == 2 and all(e["source"] == "X @AMD" and e["quality"] == 1.0 for e in xs), [e["title"] for e in xs]
assert all(e["rule"] != "other" for e in xs)                                # an unclassified post is a statement
sx = status["x"]
assert sx["s"] == "ok" and sx["used"] == 3 and sx["accounts"] == {"amd": "AMD"} and sx["bad"] == {"nosuchone": "HTTP 404"}
assert "fh-secret" not in str(status) + str(book) and "x-secret" not in str(status) + str(book)
# the next scan asks only for posts after the last one seen, and leaves the refused account alone
calls.clear()
out, _, book, status = scan.extra_sources(STOCKS, known, NOW, book, "2026-12-11", 23, get)
xcalls = [c for c in calls if "api.x.com" in c[0]]
assert len(xcalls) == 1 and xcalls[0][2]["since_id"] == "900" and not [e for e in out if e["via"] == "x"]
assert status["x"]["used"] == 3
# a refused token stops X for the scan without marking accounts
def bad_token(url, headers=None, params=None, **kw):
    return R(401) if "api.x.com" in url else get(url, headers=headers, params=params)
_, _, book2, status = scan.extra_sources(STOCKS, set(), NOW, {"started": {"x": "2026-12-01"}}, "2026-12-11", 23, bad_token)
assert status["x"]["s"] == "error" and status["x"]["why"] == "HTTP 401" and not book2["x"].get("bad")
# the daily ceiling on posts read
full_book = {"x": {"day": "2026-12-11", "used": sources.X_DAILY_POSTS, "ids": {"amd": {"id": "111", "name": "AMD"}}}}
assert sources.x_posts("AMD", full_book["x"], "x-secret", get, "2026-12-11") == []
# X is not read through the night; the last reading stands
calls.clear()
_, _, _, status = scan.extra_sources(STOCKS, set(), NOW, book, "2026-12-12", 3, get)
assert not [c for c in calls if "api.x.com" in c[0]] and status["x"]["accounts"] == {"amd": "AMD"}
os.environ.pop("FINNHUB_API_KEY")
os.environ.pop("X_BEARER_TOKEN")
print("source checks passed")

# ---- headline reading: kind and subject ------------------------------------------
stock = STOCKS[0]
base = {"stockId": "amd", "at": scan.iso(NOW - timedelta(hours=1)), "dir": 1, "weight": 3, "quality": 1.0, "rule": "contract",
        "label": "x", "type": "news", "title": "t", "classifiedBy": "model"}
score = lambda **kw: scan.score_stock(stock, [dict(base, **kw)], None, None, None, NOW)[0]
plain = score()
assert plain > 0
assert abs(score(kind="fact", subject=2) - plain) < 1e-9
assert abs(score(kind="move") / plain - 0.2) < 0.02           # a report of a move that already happened says little
assert abs(score(kind="opinion") / plain - 0.5) < 0.02
assert abs(score(kind="fact", subject=1) / plain - 0.6) < 0.02
assert score(kind="recap", subject=0) < 0.06 * plain
# the model's answer is stored, and the snippet and market value reach it
sent = {}
def fake_model(models, system, user, max_tokens=0):
    sent["user"], sent["system"] = user, system
    return {"items": [{"i": 0, "relevant": True, "type": "contract", "dir": 1, "weight": 3, "he": "איי-אם-די זכתה בהזמנה", "why": "הזמנה גדולה.",
                       "effect": "", "size": 2, "horizon": "weeks", "kind": "move", "subject": 1},
                      {"i": 1, "relevant": True, "type": "other", "dir": 0, "weight": 1, "he": "", "why": "", "kind": "nonsense", "subject": 7}]}
scan.ask_model = fake_model
scan.classify_allowance = lambda now=None: 10 ** 6
scan.BUDGET["used"] = 0
scan.CAPS.update(amd=(3.2e11, "$"), poli=(9.0e10, "₪"))
ev = [scan.build_event(stock, {"title": "AMD shares jump after big AI order", "summary": "Advanced Micro Devices rose 6% on Thursday after it said a cloud provider placed a $2 billion order.",
                               "source": "Reuters", "url": "https://example.com/1", "at": NOW}, "e1", "", "finnhub", NOW, scan.COMPANY_RULES, ["amd"]),
      scan.build_event(STOCKS[2], {"title": "בנק הפועלים מדווח", "summary": "", "source": "גלובס", "url": "", "at": NOW}, "e2", "", "globes", NOW, scan.COMPANY_RULES, ["הפועלים"])]
kept = scan.refine_with_model(ev, {s["id"]: s for s in STOCKS})
assert '"snippet"' in sent["user"] and "$320.0 billion" in sent["user"] and "₪90.0 billion" in sent["user"]
assert '"kind"' in sent["system"] and '"subject"' in sent["system"]
assert kept[0]["kind"] == "move" and kept[0]["subject"] == 1 and "kind" not in kept[1] and "subject" not in kept[1]
assert scan.cap_text("ktos") == "" and scan.cap_text("amd") == "$320.0 billion"
print("headline-reading checks passed")
