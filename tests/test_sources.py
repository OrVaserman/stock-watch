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
MARKER = rss([
    ("בנק הפועלים ימכור את חברת כרטיסי האשראי שלו לקרן זרה", "העסקה משקפת לחברה שווי של 3 מיליארד שקל ותושלם בתוך חצי שנה.", NOW - timedelta(hours=1), ""),
    ("מחירי הדירות המשיכו לרדת בנובמבר", "הלשכה המרכזית לסטטיסטיקה פרסמה את המדד.", NOW - timedelta(hours=2), ""),
])
calls = []


def get(url, headers=None, params=None, **kw):
    calls.append((url, headers or {}, params or {}))
    if "prnewswire" in url:
        return R(content=GNW)
    if "globes" in url:
        return R(content=GLOBES)
    if "themarker" in url:
        return R(content=MARKER)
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


scan.CAPS.clear()
scan.SEARCH.update(engines={}, queries={})
known = set()
out, skip, book, status = scan.extra_sources(STOCKS, known, NOW, None, "2026-12-11", 23, get)
by = {(e["stockId"], e["via"]): e for e in out}
# no keys: the two feeds only, and the keyed sources say so
assert status["finnhub"] == {"s": "no-key"} and status["x"] == {"s": "no-key"}
assert status["prnewswire"]["s"] == "ok" and status["globes"]["s"] == "ok"
assert [f["id"] for f in sources.FEEDS] == ["globes", "themarker", "prnewswire"] and "themarker" in scan.SOURCE_NAMES
assert set(by) == {("ktos", "prnewswire"), ("poli", "globes"), ("poli", "themarker")}, set(by)
assert by[("poli", "themarker")]["source"] == "TheMarker" and by[("poli", "themarker")]["quality"] == 1.0
k = by[("ktos", "prnewswire")]
assert k["rule"] == "contract" and k["dir"] == 1 and k["q"] == "" and k["source"] == "PR Newswire" and k["quality"] == 0.9
assert "production award" in k["snippet"] and k["classifiedBy"] == "rules" and k["url"].startswith("https://")
assert k["id"] == scan.event_id("ktos", k["title"])          # the same id a searched copy of the story would get
# first reading of a source: a 30-hour-old item is remembered, not reported; a 5-day-old one is ignored
assert len(skip) == 1 and book["started"] == {"prnewswire": "2026-12-11", "globes": "2026-12-11", "themarker": "2026-12-11"}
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
    if "globes" in url:
        raise ConnectionError("HTTPSConnectionPool(host='x', url=/secret?token=abc)")
    return R(503)
_, _, _, status = scan.extra_sources(STOCKS, set(), NOW, None, "2026-12-11", 23, refusing)
assert status["globes"] == {"s": "error", "why": "ConnectionError"} and status["prnewswire"] == {"s": "error", "why": "HTTP 503"}

# law firms advertising for clients name tickers every day: not company news
ads = rss([("INVESTOR ALERT: Law Firm Reminds Kratos Investors of Class Action Deadline", "Kratos (Nasdaq: KTOS)", NOW, ""),
           ("Kratos Awarded Navy Contract for Target Drones", "Kratos (Nasdaq: KTOS) said today.", NOW, "")])
got = sources.fetch_feed(sources.FEEDS[1], lambda url, **kw: R(content=ads))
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
